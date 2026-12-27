import Foundation

@main
enum ReadingsChecks {
    static let series = SeriesID(run: "run1", tag: "train/loss")

    static func batch(_ rows: String, cuts: String = "{}", resets: String = "[]") -> String {
        """
        RA_EVENTS {"files":1,"backlog":false,"state":{"files":{"a":{"id":"a","stamp":1719432257333300187,"size":99,"pos":60,"tail":"cc","partial":false}},"last":{},"next":null},"purges":\(cuts),"resets":\(resets),"points":{"run1": {"train/loss":[\(rows)]}},"stats":{}}

        """
    }

    @MainActor
    static func checkPollLimit() async throws {
        let budget = TrainingPollBudget()
        let first = UUID(), second = UUID()
        try await budget.acquire(first)
        try await budget.acquire(second)
        let pending = (0..<8).map { _ in UUID() }
        var workers: [Task<Void, Error>] = []
        for id in pending {
            let worker = Task { @MainActor in try await budget.acquire(id) }
            workers.append(worker)
            while budget.queuedCount < workers.count { await Task.yield() }
        }
        precondition(budget.active.count == 2 && budget.queuedCount == 8)
        do {
            try await budget.acquire(UUID())
            preconditionFailure("An extra request should not grow the queue")
        } catch is MetricsFailure {}
        workers[0].cancel()
        budget.withdraw(pending[1])
        for worker in workers.prefix(2) {
            do {
                try await worker.value
                preconditionFailure("A cancelled request acquired a slot")
            } catch is CancellationError {}
        }
        precondition(budget.queuedCount == 6)
        budget.release(first)
        for (id, worker) in zip(pending.dropFirst(2), workers.dropFirst(2)) {
            precondition(budget.active == [id, second])
            try await worker.value
            budget.release(id)
        }
        budget.release(second)
        precondition(budget.active.isEmpty && budget.queuedCount == 0)
    }

    static func main() async throws {
        try await checkPollLimit()
        let now = Date(timeIntervalSince1970: 10_000)
        func status(_ age: Double?, failed: Bool = false, demo: Bool = false) -> NetworkSampleStatus {
            NetworkSampleStatus.resolve(last: age.map { now.addingTimeInterval(-$0) },
                                        now: now, failed: failed, demo: demo)
        }
        precondition(status(nil) == .waiting && status(nil, failed: true) == .failed)
        precondition(status(0) == .online && status(0).currentRate(nil) == nil)
        precondition(status(14.9).currentRate(0) == 0)
        precondition(status(15) == .delayed && status(15).currentRate(1024) == nil)
        precondition(status(0, failed: true).currentRate(0) == nil)
        precondition(status(16, failed: true) == .failed && status(90, demo: true) == .online)
        let sample = try await ProbeReading.decode("""
        Ignore banners
        RA_METRICS {"memory":[4194304,8388608],"counters":[5,40,20,9000,400],"disks":[["/",36,80]],"cores":4,"gpu":[["0","NVIDIA RTX",4,512,20480,33]]}

        """)
        precondition(sample.gpu.first?.isIdle(loadLimit: 5, memoryLimit: 1024) == true)
        precondition(sample.gpu.first?.isIdle(loadLimit: 2, memoryLimit: 1024) == false)
        let first = ResourceSample.make(sample, after: [], at: Date())
        precondition(first.cpu == nil && first.rx == nil && first.tx == nil)
        let second = ResourceSample.make(sample, after: [3, 20, 15, 4000, 200], at: Date())
        precondition(second.cpu == 75 && second.rx == 2500 && second.tx == 100 && second.memory == 4)
        let old = ResourceSample.make(sample, after: [6, 20, 15, 4000, 200], at: Date())
        precondition(old.cpu == nil && old.tx == nil && old.rx == nil)
        precondition(ResourceSample.limit(gpuCount: 0) == 360)
        precondition(ResourceSample.limit(gpuCount: 256) * 256 <= 24000)
        precondition(series.group == "train" && SeriesID(run: ".", tag: "acc").group.isEmpty)
        precondition(SeriesID(run: ".", tag: "val/scene/acc").group == "val")
        let paths: Set<String> = ["collect/rollout/env", "collect/rollout/total", "collect/rollout", "eval/rollout/env"]
        let collect = TagLevel(tags: paths, path: "collect")
        precondition(collect.branches == ["rollout": 2] && collect.leaves == ["rollout"])
        let rollout = TagLevel(tags: paths, path: "collect/rollout")
        precondition(rollout.parent == "collect" && rollout.leaves == ["env", "total"])

        var store = TrainingCache()
        store = try await store.applying(batch("[1,0,0.7],[2,0,0.6],[3,0,0.5]"))
        let cursor = try await store.request(path: "~/a b", recursive: true)
        precondition(cursor.contains("1719432257333300187") && cursor.hasSuffix("\n"))
        let curves = store.lines[series] ?? []
        precondition(curves.map(\.step) == [1, 2, 3])
        precondition(MetricPoint.nearest(to: 1.7, in: curves)?.step == 2)
        precondition(MetricPoint.nearest(to: -2, in: curves)?.step == 1)
        precondition(MetricPoint.nearest(to: 4, in: curves)?.step == 3)
        do {
            _ = try await store.applying("RA_EVENTS {\"error\":\"permission\"}")
            preconditionFailure("Failed requests cannot be merged")
        } catch is MetricsFailure {}
        precondition(store.lines[series] == curves)
        store = try await store.applying(batch("[3,0,0.4],[4,0,0.15],[4,0,0.1]"))
        precondition(store.lines[series]?.map(\.value) == [0.7, 0.6, 0.4, 0.1])
        store = try await store.applying(batch("[3,0,\"nan\"]"))
        precondition(store.lines[series]?.map(\.step) == [1, 2, 4])
        store = try await store.applying(batch("[3,0,0.9]", cuts: "{\"run1\":{\"train/loss\":2}}"))
        precondition(store.lines[series]?.map(\.step) == [1, 3])
        store = try await store.applying(batch("[2,0,0.2]", cuts: "{\"run1\":{\"*\":1}}"))
        precondition(store.lines[series]?.map(\.step) == [2])
        store = try await store.applying(batch("[9,0,0.3]", resets: "[\"run1\"]"))
        precondition(store.lines[series]?.map(\.step) == [9])

        // Replay enough synthetic history to hit the per-connection allocation.
        let many = (0..<140).map { "\"tag\($0)\":[[0,0,1.0]]" }.joined(separator: ",")
        store = try await store.applying(batch("").replacingOccurrences(of: "\"train/loss\":[]", with: many))
        precondition(store.lines.count == TrainingCache.maxSeries)
        for i in 0..<2 {
            let rows = (0..<10000).map { "[\(i * 10000 + $0),0,1.5]" }.joined(separator: ",")
            store = try await store.applying(batch(rows))
            precondition(store.lines.values.reduce(0) { $0 + $1.count } <= TrainingCache.maxPoints)
            precondition(store.lines[series]?.count == TrainingCache.maxPoints / TrainingCache.maxSeries)
        }
        let stateBeforeTrim = store.lines[series]?.last
        store.reduceMemory()
        precondition(store.lines[series]?.last == stateBeforeTrim)
        precondition(store.lines[series]?.count == 16_000 / TrainingCache.maxSeries)
        precondition(store.lines.values.reduce(0) { $0 + $1.count } <= 16_000)
        let points = (0..<12000).map { MetricPoint(step: Int64($0), value: $0 == 214 ? 4.7 : 0.1) }
        let sparse = MetricPoint.plot(points, smoothing: 0)
        precondition(sparse.count <= 180 && sparse.first == points.first && sparse.last == points.last)
        precondition(sparse.contains(points[214]))
        let smoothed = MetricPoint.plot(points, smoothing: 0.65)
        precondition(smoothed.count <= 180 && !smoothed.contains(points[214]))
        precondition(TrainingCache.demo().lines.count == 9)
        print("iOS metrics checks passed")
    }
}
