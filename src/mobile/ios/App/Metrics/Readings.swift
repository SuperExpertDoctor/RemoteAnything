import Foundation

struct MetricsFailure: LocalizedError {
    let reason: String
    init(_ reason: String) { self.reason = reason }
    var errorDescription: String? { reason }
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

enum MonitorScripts {
    static func quote(_ text: String) -> String {
        "'" + text.replacingOccurrences(of: "'", with: "'\\''") + "'"
    }

    // Bundle scripts are immutable for the lifetime of this process.
    private static let probe = Result { try load("probe") }
    private static let events = Result { try load("events") }
    static func command(_ name: String) throws -> String {
        switch name {
        case "probe": return try probe.get()
        case "events": return try events.get()
        default: throw MetricsFailure("未知采样脚本")
        }
    }

    private static func load(_ name: String) throws -> String {
        guard let url = Bundle.main.url(forResource: name, withExtension: "py") else {
            throw MetricsFailure("缺少内置脚本 \(name).py")
        }
        return "python3 -I -u -c " + quote(try String(contentsOf: url, encoding: .utf8))
    }

    static func message(_ output: String, prefix: String, maximum: Int) throws -> Data {
        guard output.utf8.count <= maximum else { throw MetricsFailure("采样结果超过读取上限。") }
        // Shell startup banners may have many lines. Avoid materializing every line.
        var rest = output[...]
        while !rest.isEmpty {
            let end = rest.firstIndex(where: \.isNewline) ?? rest.endIndex
            let row = rest[..<end]
            if row.hasPrefix(prefix) { return Data(row.dropFirst(prefix.count).utf8) }
            if end == rest.endIndex { break }
            rest = rest[rest.index(after: end)...]
        }
        throw MetricsFailure("未收到有效的采样结果，请检查服务器 Python 3 和执行权限。")
    }
}

struct GPUReading: Identifiable, Decodable {
    let id: String
    let name: String
    let load: Int
    let used: Int
    let total: Int
    let temperature: Int

    init(id: String, name: String, load: Int, used: Int, total: Int, temperature: Int) {
        self.id = id
        self.name = name
        self.load = load
        self.used = used
        self.total = total
        self.temperature = temperature
    }

    init(from decoder: Decoder) throws {
        var row = try decoder.unkeyedContainer()
        id = String(try row.decode(String.self).prefix(16))
        name = String(try row.decode(String.self).prefix(160))
        load = try row.decode(Int.self)
        used = try row.decode(Int.self)
        total = try row.decode(Int.self)
        temperature = try row.decode(Int.self)
    }

    func isIdle(loadLimit: Double, memoryLimit: Double) -> Bool {
        total > 0 && ra_idle(Double(load), Double(used), loadLimit, memoryLimit) != 0
    }
}

struct DiskReading: Identifiable, Decodable {
    let id: String
    let used: Double
    let total: Double
    init(id: String, used: Double, total: Double) {
        self.id = id
        self.used = used
        self.total = total
    }
    init(from decoder: Decoder) throws {
        var row = try decoder.unkeyedContainer()
        id = String(try row.decode(String.self).prefix(512))
        used = try row.decode(Double.self)
        total = try row.decode(Double.self)
    }
}

struct ProbeReading: Decodable {
    var watchState: String? = nil
    var exits: [Int]? = nil
    let gpu: [GPUReading]
    let disks: [DiskReading]
    let memory: [Double]
    let cores: Int
    let counters: [Double]

    static func decode(_ output: String) async throws -> Self {
        let data = try MonitorScripts.message(output, prefix: "RA_METRICS ", maximum: 512 * 1024)
        let reading = try JSONDecoder().decode(Self.self, from: data)
        guard reading.counters.count == 5, reading.memory.count == 2, reading.memory[1] > 0,
              reading.gpu.count <= 256, Set(reading.gpu.map(\.id)).count == reading.gpu.count,
              reading.disks.count <= 16, Set(reading.disks.map(\.id)).count == reading.disks.count else {
            throw MetricsFailure("资源采样的数据格式异常。")
        }
        return reading
    }
}

// A fresh probe is evidence that SSH responded. Missing counters or zero
// traffic say nothing about reachability. A lost transport closes the workspace.
enum NetworkSampleStatus: String {
    case waiting = "等待采样"
    case online = "SSH 在线"
    case delayed = "采样延迟"
    case failed = "采样异常"

    static let timeout: TimeInterval = 15

    static func resolve(last: Date?, now: Date, failed: Bool, demo: Bool) -> Self {
        if failed { return .failed }
        guard let last else { return .waiting }
        return !demo && now.timeIntervalSince(last) >= timeout ? .delayed : .online
    }

    func currentRate(_ rate: Double?) -> Double? { self == .online ? rate : nil }
}

// Retain only numeric samples, never the repeated GPU model names and disk paths.
struct ResourceSample {
    let date: Date
    let cpu: Double?
    let memory: Double
    let rx: Double?
    let tx: Double?
    let load: [String: Int]
    let usedMiB: Double?

    static func make(_ next: ProbeReading, after previous: [Double], at date: Date) -> ResourceSample {
        var rates = [Double](repeating: -1, count: 3)
        if previous.count == 5 && next.counters.count == 5 {
            ra_rates(previous, next.counters, &rates)
        }
        let used = next.gpu.filter { $0.used >= 0 }.map { Double($0.used) }
        return ResourceSample(date: date, cpu: (0...100).contains(rates[0]) ? rates[0] : nil,
                              memory: next.memory[0] / 1_048_576,
                              rx: rates[1] >= 0 ? rates[1] : nil, tx: rates[2] >= 0 ? rates[2] : nil,
                              load: Dictionary(uniqueKeysWithValues: next.gpu.map { ($0.id, $0.load) }),
                              usedMiB: used.isEmpty ? nil : used.reduce(0,+))
    }

    static func limit(gpuCount: Int) -> Int {
        min(360, 24_000 / max(1, gpuCount))
    }
}

struct SeriesID: Hashable {
    let run: String
    let tag: String

    var group: String {
        guard let index = tag.firstIndex(of: "/") else { return "" }
        return String(tag[..<index])
    }

    var displayRun: String { run == "." ? "根目录" : run }
}

/// One tap target per immediate child. Duplicate leaf names under other paths
/// stay distinct, even when a tag is also the name of a branch.
struct TagLevel {
    let path: String
    let prefix: String
    let parent: String
    let branches: [String: Int]
    let leaves: [String]

    init(tags: Set<String>, path: String) {
        self.path = path
        let root = path.isEmpty ? "" : path + "/"
        prefix = root
        parent = path.lastIndex(of: "/").map { String(path[..<$0]) } ?? ""
        var counts: [String: Int] = [:]
        var direct: [String] = []
        for tag in tags where tag.hasPrefix(root) {
            let suffix = tag.dropFirst(root.count)
            if let slash = suffix.firstIndex(of: "/"), slash != suffix.startIndex {
                counts[String(suffix[..<slash]), default: 0] += 1
            } else if !suffix.isEmpty {
                direct.append(String(suffix))
            }
        }
        branches = counts
        leaves = direct.sorted()
    }
}

struct MetricPoint: Identifiable, Equatable {
    let step: Int64
    let value: Double
    var id: Int64 { step }

    static func nearest(to step: Double, in points: [MetricPoint]) -> MetricPoint? {
        guard let last = points.last, step.isFinite else { return nil }
        var lo = 0, hi = points.count
        while lo < hi {
            let mid = (lo + hi) / 2
            if Double(points[mid].step) < step { lo = mid + 1 } else { hi = mid }
        }
        if lo == points.count { return last }
        if lo == 0 { return points[0] }
        let a = points[lo - 1], b = points[lo]
        return abs(Double(a.step) - step) <= abs(Double(b.step) - step) ? a : b
    }

    static func plot(_ points: [MetricPoint], smoothing: Double, budget: Int = 180) -> [MetricPoint] {
        guard !points.isEmpty, (4...8192).contains(budget), points.count <= 12_000 else { return [] }
        var pairs: [Double] = []
        pairs.reserveCapacity(points.count * 2)
        for point in points {
            pairs.append(Double(point.step))
            pairs.append(point.value)
        }
        var buffer = [Double](repeating: 0, count: 2 * budget)
        let count = Int(ra_curve(pairs, Int32(pairs.count), Int32(budget), smoothing, &buffer))
        guard count >= 0, count <= buffer.count, count.isMultiple(of: 2) else { return [] }
        var result: [MetricPoint] = []
        for i in stride(from: 0, to: count, by: 2) {
            guard let step = Int64(exactly: buffer[i]), buffer[i + 1].isFinite else { continue }
            if result.last?.step == step { result.removeLast() }
            result.append(MetricPoint(step: step, value: buffer[i + 1]))
        }
        return result
    }
}

private struct EventRow: Decodable {
    let step: Int64
    let value: Double?

    init(from decoder: Decoder) throws {
        var row = try decoder.unkeyedContainer()
        step = try row.decode(Int64.self)
        _ = try row.decode(Double.self) // wall clock
        if let number = try? row.decode(Double.self) {
            value = number.isFinite ? number : nil
        } else {
            // The reader sends NaN and infinity as strings. An invalid
            // correction still has to replace a previous valid value.
            _ = try row.decode(String.self)
            value = nil
        }
    }
}

private struct EventCursor: Codable {
    struct Position: Codable {
        let id: String
        let stamp, size, pos: Int64
        let tail: String
        let partial: Bool
    }
    let files: [String: Position]
    let last: [String: [String: Int64]]
    let next: String?
}

private enum EventReply: Decodable {
    case failure(String)
    case page(EventBatch)

    private enum Keys: String, CodingKey { case error }

    init(from decoder: Decoder) throws {
        let header = try decoder.container(keyedBy: Keys.self)
        if let error = try header.decodeIfPresent(String.self, forKey: .error) {
            self = .failure(error)
        } else {
            self = .page(try EventBatch(from: decoder))
        }
    }
}

private struct EventBatch: Decodable {
    let points: [String: [String: [EventRow]]]
    let resets: [String]
    let purges: [String: [String: Int64]]
    let state: EventCursor
    let files: Int
    let backlog: Bool
    let stats: [String: Int]
}

struct TrainingCache {
    static let maxSeries = 128
    static let maxPoints = 80_000
    private var cursor: EventCursor?
    private(set) var lines: [SeriesID: [MetricPoint]] = [:]
    private(set) var status = "准备同步"
    private(set) var backlog = false
    private(set) var revision: UInt64 = 0

    private struct Request: Encodable {
        let path: String
        let state: EventCursor?
        let recursive: Bool
    }

    func request(path: String, recursive: Bool) async throws -> String {
        let encoded = try JSONEncoder().encode(Request(path: path, state: cursor, recursive: recursive))
        guard encoded.count < 4 * 1024 * 1024 else {
            throw MetricsFailure("日志目录过大，请改选更具体的子目录。")
        }
        return String(decoding: encoded, as: UTF8.self) + "\n"
    }

    func applying(_ output: String) async throws -> TrainingCache {
        let row = try MonitorScripts.message(output, prefix: "RA_EVENTS ", maximum: 8 * 1024 * 1024 + 256)
        let batch: EventBatch
        switch try JSONDecoder().decode(EventReply.self, from: row) {
        case .page(let result): batch = result
        case .failure(let reason):
            switch reason {
            case "missing": throw MetricsFailure("日志路径不存在。")
            case "permission": throw MetricsFailure("无权读取日志。")
            case "large": throw MetricsFailure("日志过多，请改选一个实验子目录。")
            default: throw MetricsFailure("读取失败，请确认日志路径和服务器权限。")
            }
        }
        try Task.checkCancellation()

        let resets = Set(batch.resets)
        var wanted = Set(lines.keys.filter { !resets.contains($0.run) })
        var clipped = false
        for run in batch.points.keys.sorted() {
            guard let tags = batch.points[run] else { continue }
            for tag in tags.keys.sorted() {
                let key = SeriesID(run: run, tag: tag)
                if wanted.count < Self.maxSeries {
                    wanted.insert(key)
                } else if !wanted.contains(key) {
                    clipped = true
                }
            }
        }
        let limit = min(12_000, Self.maxPoints / max(1, wanted.count))
        var result = TrainingCache()
        result.revision = revision
        for key in wanted {
            try Task.checkCancellation()
            let previous = resets.contains(key.run) ? [] : (lines[key] ?? [])
            let additions = batch.points[key.run]?[key.tag] ?? []
            let cuts = batch.purges[key.run]
            let cut = [cuts?["*"], cuts?[key.tag]].compactMap { $0 }.min()
            let points = Self.merge(previous, cut: cut, changes: additions, limit: limit)
            if !points.isEmpty { result.lines[key] = points }
        }
        if !batch.points.isEmpty || !batch.purges.isEmpty || !batch.resets.isEmpty {
            result.revision &+= 1
        }
        result.cursor = batch.state
        result.backlog = batch.backlog
        if clipped || (batch.stats["limited"] ?? 0) > 0 {
            result.status = "已达读取上限，可缩小日志范围"
        } else if batch.backlog {
            result.status = "读取历史中"
        } else if (batch.stats["inaccessible"] ?? 0) > 0 {
            result.status = "部分文件无权访问"
        } else if batch.files == 0 {
            result.status = "未找到事件文件"
        } else if result.lines.isEmpty {
            result.status = "暂无标量"
        } else {
            result.status = "已同步 · \(batch.files) 个文件"
        }
        return result
    }

    private static func merge(_ previous: [MetricPoint], cut: Int64?, changes: [EventRow],
                              limit: Int) -> [MetricPoint] {
        if cut == nil, changes.isEmpty {
            return previous.count <= limit ? previous : Array(previous.suffix(limit))
        }
        var values: [Int64: Double] = [:]
        for point in previous {
            if let cut, point.step >= cut { break }
            values[point.step] = point.value
        }
        for point in changes {
            values[point.step] = point.value
        }
        return values.keys.sorted().suffix(limit).compactMap { step in
            values[step].map { MetricPoint(step: step, value: $0) }
        }
    }

    mutating func reduceMemory() {
        let limit = max(32, 16000 / max(1, lines.count))
        for key in Array(lines.keys) {
            if let points = lines[key], points.count > limit {
                lines[key] = Array(points.suffix(limit))
            }
        }
        revision &+= 1
    }

    static func demo() -> TrainingCache {
        var result = TrainingCache()
        for (index, run) in ["GeoOPSD v2", "Baseline", "Ablation"].enumerated() {
            for tag in ["train/loss", "train/lr", "val/accuracy"] {
                let key = SeriesID(run: run, tag: tag)
                result.lines[key] = (0...200).map { i -> MetricPoint in
                    let t = Double(i) / 200
                    let drift = sin(Double(i * 93 + index * 19)) * 0.047 * (1 - t)
                    let value: Double
                    switch tag {
                    case "train/loss":
                        let final = [0.1329, 0.3461, 0.2546][index]
                        value = final + 1.72 * exp(-t * 6) * (1 - t) + drift
                    case "train/lr":
                        value = [0.000015, 0.000021, 0.000011][index] + 0.00008 * (1 + cos(t * .pi)) / 2
                    default:
                        value = [0.918, 0.8848, 0.8602][index] - 0.5 * (1 - t) * exp(-4 * t) + drift
                    }
                    return MetricPoint(step: Int64(i * 100), value: value)
                }
            }
        }
        result.status = "演示 · 6 个文件"
        result.revision = 1
        return result
    }
}
