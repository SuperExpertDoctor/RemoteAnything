import Foundation

struct ClientError: LocalizedError {
    var errorDescription: String?
    init(_ text: String) { errorDescription = text }
}

struct FolderListing: Decodable {
    struct Entry: Decodable, Identifiable {
        let name: String
        let directory: Bool
        let size: UInt64
        let mtime: Int64
        var id: String { name }
    }
    var path: String
    var items: [Entry]
    var truncated: Bool
    func fullPath(_ name: String) -> String { path == "/" ? "/" + name : path + "/" + name }
}

// One serial queue per transport. A blocking libssh2 read must not occupy a cooperative
// Swift executor, and an old session must never close its replacement.
private final class NativeLane: @unchecked Sendable {
    let id = UUID().uuidString
    private let queue = DispatchQueue(label: "io.remoteanything.ssh", qos: .userInitiated)
    private static func invoke(_ op: String, _ args: [String]) throws -> String {
        guard args.allSatisfy({ !$0.utf8.contains(0) }) else { throw ClientError("参数中存在无效字符") }
        let buffers = args.map { strdup($0) }
        defer {
            for case let p? in buffers {
                _ = memset_s(p, strlen(p), 0, strlen(p))
                free(p)
            }
        }
        let input = buffers.map { p -> UnsafePointer<CChar>? in p.map { UnsafePointer($0) } }
        guard !input.contains(where: { $0 == nil }),
              let output = input.withUnsafeBufferPointer({ buf in ra_call(op, buf.baseAddress, Int32(buf.count)) })
        else { throw ClientError("无法分配 SSH 缓冲区") }
        defer { ra_free(output) }
        let message = String(cString: output.advanced(by: 1))
        guard output.pointee == 43 else { throw ClientError(message) }
        return message
    }
    func call(_ op: String, _ args: [String]) async throws -> String {
        if op != "disconnect" && op != "stopBoard" { try Task.checkCancellation() }
        return try await withCheckedThrowingContinuation { continuation in
            let executor = op == "disconnect" ? DispatchQueue.global(qos: .utility) : queue
            executor.async {
                continuation.resume(with: Result { try Self.invoke(op, args) })
            }
        }
    }
    deinit {
        let identifier = id
        queue.async { _ = try? Self.invoke("disconnect", [identifier]) }
    }
}

actor RemoteClient {
    nonisolated let demo: Bool
    private let lane = NativeLane()
    private var closed = false
    private var demoBoard = false
    private var terminalOpened = false
    init(demo: Bool = false) { self.demo = demo }

    func fingerprint(_ target: HostProfile) async throws -> String {
        guard !closed else { throw ClientError("连接已关闭") }
        return try await lane.call("fingerprint", [target.host, String(target.port)])
    }
    func connect(_ target: HostProfile, fingerprint: String, credential: Credentials) async throws {
        guard !closed else { throw ClientError("连接已关闭") }
        _ = try await lane.call("connect", [lane.id, target.host, String(target.port), fingerprint,
                                            target.user, credential.password, credential.key])
        if closed || Task.isCancelled { await disconnect(); throw CancellationError() }
    }
    func disconnect() async {
        closed = true
        _ = try? await lane.call("disconnect", [lane.id])
    }
    private func call(_ op: String, _ args: [String]) async throws -> String {
        guard !demo, !closed else { throw ClientError("SSH 未连接") }
        let result = try await lane.call(op, [lane.id] + args)
        guard !closed else { throw CancellationError() }
        return result
    }
    func exec(_ command: String, input: String = "") async throws -> String {
        try await call("exec", [command, input])
    }
    func terminal(_ text: String) async throws -> String {
        if demo {
            let prompt = "train@atlas-a ~/GeoOPSD $ "
            if !terminalOpened {
                terminalOpened = true
                return DemoData.transcript + "\n" + prompt
            }
            guard !text.isEmpty else { return "" }
            let cmd = text.trimmingCharacters(in: .whitespacesAndNewlines)
            let output = ["pwd":"/data/GeoOPSD", "ls -lh":"configs/   data/   tf-logs/   train.py",
                          "nvidia-smi":"GPU 0   RTX 4090   92%   20.8 GiB", "conda env list":"agentopsd  *  /opt/conda/envs/agentopsd"]
            return cmd + "\n" + (output[cmd] ?? "演示模式，未执行命令") + "\n" + prompt
        }
        return try await call("terminal", [text])
    }
    func list(_ path: String) async throws -> FolderListing {
        if demo { return DemoData.list(path) }
        let response = try await call("list", [path])
        var data = try JSONDecoder().decode(FolderListing.self, from: Data(response.utf8))
        data.items = data.items.filter { !$0.name.contains("/") && !["", ".", ".."].contains($0.name) }
            .sorted { $0.directory != $1.directory ? $0.directory : $0.name.localizedStandardCompare($1.name) == .orderedAscending }
        return data
    }
    func transfer(upload: Bool, remote: String, local: URL) async throws {
        guard !demo else { throw ClientError("演示模式不会传输文件") }
        _ = try await call(upload ? "upload" : "download", [remote, local.path])
    }
    func startBoard(command: String, remote: Int, local: Int) async throws -> Int {
        if demo { demoBoard = true; return local == 0 ? 16006 : local }
        let s = try await call("startBoard", [command, String(remote), String(local), "v2"])
        guard let port = Int(s), (1...65535).contains(port) else { throw ClientError("未返回本地端口") }
        return port
    }
    func waitForBoard(remote port: Int) async throws -> Int {
        if demo { return port == 0 ? 6006 : port }
        for _ in 0..<360 {
            try Task.checkCancellation()
            let line = try await call("boardState", [])
            if line.hasPrefix("ready "), let number = Int(line.dropFirst(6)), (1...65535).contains(number),
               port == 0 || port == number { return number }
            if line.hasPrefix("error ") { throw ClientError(String(line.dropFirst(6))) }
            guard line == "starting" else { throw ClientError("启动失败，请检查 Conda、Python 与 TensorBoard 安装。") }
            try await Task.sleep(nanoseconds: 250_000_000)
        }
        throw ClientError("启动超时，请重新检查服务状态。")
    }
    func stopBoard(finish: Bool = false) async throws {
        if demo { demoBoard = false; return }
        _ = try await call("stopBoard", finish ? ["finish"] : [])
    }
    func boardActive() async throws -> Bool {
        if demo { return demoBoard }
        return try await call("boardStatus", []) == "yes"
    }
}
