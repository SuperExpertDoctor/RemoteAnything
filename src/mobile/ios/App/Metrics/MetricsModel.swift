import Foundation
import Combine

struct BoardOptions {
    var conda = ""
    var executable = ""
    var remotePort = ""
    var localPort = ""

    private func port(_ raw: String) throws -> Int {
        let text = raw.trimmingCharacters(in: .whitespacesAndNewlines)
        if text.isEmpty { return 0 }
        guard let number = Int(text), (0...65535).contains(number) else {
            throw MetricsFailure("端口应在 1 至 65535 之间，留空可自动选择。")
        }
        return number
    }

    func prepare(path: String, remote: RemoteClient) async throws -> (command: String, server: Int, local: Int) {
        let server = try port(remotePort), local = try port(localPort)
        let env = conda.trimmingCharacters(in: .whitespacesAndNewlines)
        let binary = executable.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !env.hasPrefix("-"), !binary.hasPrefix("-"), env.utf8.count <= 512, binary.utf8.count <= 4096,
              !path.isEmpty, ![env, binary, path].contains(where: { $0.contains("\0") }) else {
            throw MetricsFailure("请检查日志目录和 Conda 配置。")
        }
        let preflight = """
        import os, socket, sys
        if not os.path.isdir(os.path.expanduser(sys.argv[1])):
            print('RA_PORT missing')
        else:
            try:
                with socket.socket() as s:
                    s.bind(('127.0.0.1', int(sys.argv[2])))
                    print('RA_PORT', s.getsockname()[1])
            except OSError:
                print('RA_PORT busy')
        """
        var assigned = server == 0 ? 6006 : server
        if !remote.demo {
            let response = try await remote.exec(
                "python3 -I -c \(MonitorScripts.quote(preflight)) \(MonitorScripts.quote(path)) \(server)"
            )
            let text = String(decoding: try MonitorScripts.message(response, prefix: "RA_PORT ", maximum: 16384),
                              as: UTF8.self)
            if text == "missing" { throw MetricsFailure("请选择有效的远端日志目录。") }
            guard let number = Int(text), (1...65535).contains(number) else {
                throw MetricsFailure("远端端口不可用，请换一个端口或留空。")
            }
            assigned = number
        }

        let startup = """
        import os, sys, shutil
        folder, env, binary, port = sys.argv[1:]
        args = ['tensorboard', '--host', '127.0.0.1', '--port', port, '--logdir', os.path.expanduser(folder)]
        if env:
            conda = os.path.expanduser(binary) if binary else shutil.which('conda')
            if not conda:
                choices = ['~/miniconda3/bin/conda', '~/anaconda3/bin/conda', '~/miniforge3/bin/conda', '/opt/conda/bin/conda']
                conda = next((os.path.expanduser(p) for p in choices if os.access(os.path.expanduser(p), os.X_OK)), 'conda')
            args = [conda, 'run', '--no-capture-output', '-n', env] + args
        os.execvp(args[0], args)
        """
        let args = [startup, path, env, binary, String(assigned)].map(MonitorScripts.quote).joined(separator: " ")
        return ("exec python3 -I -c " + args, assigned, local)
    }
}

struct BoardEndpoint {
    let remote: Int
    let local: Int
    var url: URL? { URL(string: "http://127.0.0.1:\(local)/") }
}

// Limit the peak memory of simultaneous remote responses and JSON decoders.
// Foreground polls and manual refreshes share this FIFO, including during
// server/directory switches. A queued request never retains a response body.
@MainActor
final class TrainingPollBudget {
    static let shared = TrainingPollBudget()
    private(set) var active: Set<UUID> = []
    private var waiting: [(id: UUID, continuation: CheckedContinuation<Bool, Never>)] = []
    var queuedCount: Int { waiting.count }

    func acquire(_ id: UUID) async throws {
        try Task.checkCancellation()
        if active.count < 2 {
            active.insert(id)
            return
        }
        guard waiting.count < 8 else {
            throw MetricsFailure("正在同步其他服务器，下一轮将自动重试。")
        }
        let granted = await withTaskCancellationHandler {
            await withCheckedContinuation { (continuation: CheckedContinuation<Bool, Never>) in
                if Task.isCancelled {
                    continuation.resume(returning: false)
                } else {
                    waiting.append((id, continuation))
                }
            }
        } onCancel: {
            Task { @MainActor in self.withdraw(id) }
        }
        if !granted { throw CancellationError() }
    }

    func withdraw(_ id: UUID) {
        if let index = waiting.firstIndex(where: { $0.id == id }) {
            waiting.remove(at: index).continuation.resume(returning: false)
        }
    }

    func release(_ id: UUID) {
        guard active.remove(id) != nil, !waiting.isEmpty else { return }
        let next = waiting.removeFirst()
        active.insert(next.id)
        next.continuation.resume(returning: true)
    }
}

@MainActor
final class MetricsModel: ObservableObject {
    enum Pin: Equatable {
        case gpu(String), metric(SeriesID)
    }

    @Published private(set) var current: ProbeReading?
    private(set) var history: [ResourceSample] = []
    private(set) var delayMS = 0
    @Published var chosenGPU: String = ""
    @Published var minutes = 1
    @Published var idleLoad: Double = 5 { didSet { resetIdle() } }
    @Published var idleMiB: Double = 1024 { didSet { resetIdle() } }
    @Published var notifyIdle = true { didSet { resetIdle() } }
    @Published private(set) var training = TrainingCache()
    @Published private(set) var path = ""
    @Published private(set) var recursive = true
    @Published private(set) var lastSync: Date?
    @Published private(set) var readError: String?
    @Published private(set) var syncing = false
    @Published var selected: [String] = []
    @Published var smooth = 0.65
    @Published var rawOverlay = true
    @Published var options = BoardOptions()
    @Published private(set) var endpoint: BoardEndpoint?
    @Published private(set) var boardBusy = false
    @Published private(set) var boardIssue: String?
    @Published private(set) var pin: Pin?
    var idleChanged: ((String) -> Void)?
    var pinned: ((String, String, String, [Double]) -> Void)?
    var unpinned: (() -> Void)?

    private var previousIdle = Set<String>()
    private var alerted = Set<String>()
    private var gpuSamples = 0
    private var sampling = false
    private var session = UUID()
    private var folder = UUID()
    private var queuedPoll: UUID?

    var gpu: GPUReading? { current?.gpu.first { $0.id == chosenGPU } ?? current?.gpu.first }
    var runs: [String] {
        Set(training.lines.keys.map(\.run)).sorted { $0.localizedStandardCompare($1) == .orderedAscending }
    }

    func isIdle(_ gpu: GPUReading) -> Bool {
        gpu.isIdle(loadLimit: idleLoad, memoryLimit: idleMiB)
    }

    private func resetIdle() {
        previousIdle.removeAll()
        alerted.removeAll()
    }

    private func append(_ reading: ProbeReading, date: Date) {
        let sample = ResourceSample.make(reading, after: current?.counters ?? [], at: date)
        history.append(sample)
        gpuSamples += reading.gpu.count
        let limit = ResourceSample.limit(gpuCount: reading.gpu.count)
        while history.count > limit || gpuSamples > 24_000 {
            gpuSamples -= history.removeFirst().load.count
        }
        current = reading
        if !reading.gpu.contains(where: { $0.id == chosenGPU }) {
            chosenGPU = reading.gpu.first?.id ?? ""
        }
        if notifyIdle {
            let idle = Set(reading.gpu.filter(isIdle).map(\.id))
            let fresh = idle.intersection(previousIdle).subtracting(alerted)
            alerted.formIntersection(idle)
            if !fresh.isEmpty {
                alerted.formUnion(fresh)
                idleChanged?("GPU \(fresh.sorted().joined(separator: "、")) 已空闲")
            }
            previousIdle = idle
        }
        if case .gpu = pin { updatePin() }
    }

    func sample(_ remote: RemoteClient) async throws {
        guard !sampling, !remote.demo else { return }
        let token = session
        sampling = true
        defer { if session == token { sampling = false } }
        let start = Date()
        let output = try await remote.exec(try MonitorScripts.command("probe"))
        let parsed = try await ProbeReading.decode(output)
        try Task.checkCancellation()
        guard session == token else { return }
        let date = Date()
        delayMS = max(0, Int(date.timeIntervalSince(start) * 1000))
        append(parsed, date: date)
    }

    @discardableResult
    func useDirectory(_ path: String, recursive: Bool = true) -> Bool {
        let directory = path.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !directory.isEmpty, directory.utf8.count <= 4096, !directory.contains("\0"),
              !boardBusy, endpoint == nil else { return false }
        self.path = directory
        self.recursive = recursive
        clearTraining()
        return true
    }

    private func clearTraining() {
        if let queuedPoll { TrainingPollBudget.shared.withdraw(queuedPoll) }
        queuedPoll = nil
        folder = UUID()
        training = TrainingCache()
        selected = []
        readError = nil
        lastSync = nil
        syncing = false
        if case .metric = pin { unpin() }
    }

    func syncTraining(_ remote: RemoteClient) async throws {
        guard !syncing, !path.isEmpty else { return }
        let token = folder
        let poll = UUID()
        syncing = true
        defer {
            if token == folder {
                queuedPoll = nil
                syncing = false
            }
        }
        do {
            if remote.demo {
                if training.lines.isEmpty { seedTraining() }
                return
            }
            let budget = TrainingPollBudget.shared
            queuedPoll = poll
            try await budget.acquire(poll)
            defer { budget.release(poll) }
            try Task.checkCancellation()
            guard token == folder else { return }
            queuedPoll = nil
            if endpoint != nil, !boardBusy {
                let active = try await remote.boardActive()
                guard token == folder else { return }
                if !active, !boardBusy, endpoint != nil {
                    endpoint = nil
                    boardIssue = "远端 TensorBoard 进程已结束。"
                    try? await remote.stopBoard()
                }
            }

            // Keep each foreground poll bounded, including the initial catch-up.
            // A changed directory invalidates pending pages before their cursor commits.
            for _ in 0..<2 {
                let cache = training
                let input = try await cache.request(path: path, recursive: recursive)
                try Task.checkCancellation()
                guard token == folder else { return }
                let response = try await remote.exec(try MonitorScripts.command("events"), input: input)
                try Task.checkCancellation()
                guard token == folder else { return }
                let updated = try await cache.applying(response)
                try Task.checkCancellation()
                guard token == folder else { return }
                training = updated
                selected = selected.filter { run in updated.lines.keys.contains { $0.run == run } }
                if selected.isEmpty { selected = Array(runs.prefix(2)) }
                lastSync = Date()
                readError = nil
                if !updated.backlog { break }
            }
            if case .metric = pin { updatePin() }
        } catch {
            guard token == folder, !Task.isCancelled else { return }
            readError = error.localizedDescription
            throw error
        }
    }

    func toggleRun(_ run: String) {
        if let index = selected.firstIndex(of: run) {
            if selected.count > 1 { selected.remove(at: index) }
        } else if selected.count < 5 {
            selected.append(run)
        }
    }

    func choosePin(_ newPin: Pin) {
        pin = newPin
        updatePin()
    }

    func unpin() {
        guard pin != nil else { return }
        pin = nil
        unpinned?()
    }

    private func updatePin() {
        switch pin {
        case let .gpu(id):
            guard let reading = current?.gpu.first(where: { $0.id == id }), reading.load >= 0 else { return }
            let points = history.suffix(24).compactMap { sample -> Double? in
                guard let value = sample.load[id], value >= 0 else { return nil }
                return Double(value)
            }
            let memory = reading.used >= 0 ? "\(reading.used) MiB" : "显存未知"
            pinned?("GPU \(id) 利用率", "\(reading.load)%", memory, points)
        case let .metric(key):
            guard let points = training.lines[key], let last = points.last else { return }
            let name = String(key.displayRun.prefix(22)) + " · " + String(key.tag.prefix(28))
            pinned?(name, Self.format(last.value), "Step \(last.step)", points.suffix(24).map(\.value))
        case nil: break
        }
    }

    nonisolated static func format(_ value: Double) -> String {
        String(format: "%.5g", value)
    }

    func start(_ remote: RemoteClient) async {
        guard !boardBusy, endpoint == nil else { return }
        let token = session
        boardBusy = true
        boardIssue = nil
        defer { if token == session { boardBusy = false } }
        var launched = false
        do {
            let launch = try await options.prepare(path: path, remote: remote)
            guard session == token else { return }
            try Task.checkCancellation()
            let port = try await remote.startBoard(command: launch.command, remote: launch.server, local: launch.local)
            launched = true
            guard session == token else { return }
            if !remote.demo {
                let ready = """
                import socket, sys, time
                for _ in range(40):
                    try:
                        with socket.create_connection(('127.0.0.1', int(sys.argv[1])), timeout=.4):
                            print('RA_READY')
                            break
                    except OSError:
                        time.sleep(.3)
                """
                let check = "python3 -I -c " + MonitorScripts.quote(ready) + " \(launch.server)"
                let reply = try await remote.exec(check)
                guard reply.contains("RA_READY"), try await remote.boardActive() else {
                    throw MetricsFailure("服务尚未就绪，请检查 Conda 环境、端口和 TensorBoard 安装。")
                }
            }
            try Task.checkCancellation()
            guard session == token else { return }
            endpoint = BoardEndpoint(remote: launch.server, local: port)
        } catch {
            guard session == token else { return }
            if launched { try? await remote.stopBoard() }
            if session == token { boardIssue = error.localizedDescription }
        }
    }

    func stop(_ remote: RemoteClient) async {
        guard !boardBusy, endpoint != nil else { return }
        let token = session
        boardBusy = true
        defer { if token == session { boardBusy = false } }
        do {
            try await remote.stopBoard()
            guard session == token else { return }
            endpoint = nil
            boardIssue = nil
        } catch {
            if session == token { boardIssue = error.localizedDescription }
        }
    }

    func reset() {
        session = UUID()
        sampling = false
        history = []
        gpuSamples = 0
        current = nil
        resetIdle()
        delayMS = 0
        chosenGPU = ""
        endpoint = nil
        boardBusy = false
        boardIssue = nil
        unpin()
        clearTraining()
    }

    private func seedTraining() {
        training = .demo()
        selected = ["GeoOPSD v2", "Baseline"]
        lastSync = Date()
    }

    func seedDemo() {
        reset()
        path = "/data/GeoOPSD/tf-logs"
        options.conda = "agentopsd"
        seedTraining()
        let end = Date()
        var rx = 0.0, tx = 0.0, ticks = 0.0
        let loads = [92, 76, 99, 2, 83, 71, 0, 94]
        let sizes = [21300, 16793, 23654, 409, 17612, 22425, 102, 22937]
        let disks = [DiskReading(id: "/data", used: 1.4 * pow(1024.0, 4.0), total: 2 * pow(1024.0, 4.0))]
        let old = notifyIdle
        notifyIdle = false
        for i in 0...60 {
            let t = Double(i)
            rx += (8.5 + sin(t * 1.19) * 3) * 1_048_576
            tx += (1.2 + cos(t * 1.57) * 0.4) * 1_048_576
            ticks += 530 + sin(t * 1.42) * 110
            let devices = loads.indices.map { j -> GPUReading in
                let delta = loads[j] < 5 || i == 60 ? 0 : Int(12 * sin(t * 1.46 + Double(j)))
                return GPUReading(id: "\(j)", name: "NVIDIA RTX 4090", load: min(100, loads[j] + delta),
                                  used: sizes[j], total: 24_576, temperature: loads[j] < 5 ? 34 : 68)
            }
            let reading = ProbeReading(gpu: devices, disks: disks,
                                       memory: [(178 + 2 * sin(t * 1.67)) * 1_048_576, 256.0 * 1_048_576],
                                       cores: 64, counters: [t, t * 1000, ticks, rx, tx])
            append(reading, date: end.addingTimeInterval(t - 60))
        }
        notifyIdle = old
        delayMS = 12
    }
}
