import Foundation

// Serialize local writes across scenes. Archive files are immutable once the
// catalog references them. The page never selects a local directory or path.
actor ExperimentFiles {
    static let shared = ExperimentFiles()
    private let files = FileManager.default
    private let limit = 1_048_576
    private let failure = ClientError("本机实验库操作失败，请检查剩余空间并重新打开")

    private struct Options: Decodable {
        var key, value, name, chunk: String?
        var size, offset: Int?
    }
    private struct Part: Decodable {
        let chunk: String?
        let error: String?
    }
    private struct Header: Decodable {
        let version: Int
        let revision: Int?
    }

    private func folder() throws -> URL {
        let base = try files.url(for:.applicationSupportDirectory,in:.userDomainMask,appropriateFor:nil,create:true)
        var url = base.appendingPathComponent("Experiments-v1",isDirectory:true)
        if !files.fileExists(atPath:url.path) { try files.createDirectory(at:url,withIntermediateDirectories:true) }
        var flags = URLResourceValues()
        flags.isExcludedFromBackup = true
        try url.setResourceValues(flags)
        return url
    }
    private func valid(_ key: String) -> Bool {
        key.utf8.count == 25 && key.range(of:"^[rw][0-9a-f]{24}$",options:.regularExpression) != nil
    }
    private func bytes(_ url: URL) throws -> Int {
        guard let size = try url.resourceValues(forKeys:[.fileSizeKey]).fileSize else { throw failure }
        return size
    }
    private func listing(_ root: URL) throws -> [String] {
        try files.contentsOfDirectory(atPath:root.path).filter(valid)
    }

    func call(_ action: String, payload: String, part: String? = nil) throws -> String {
        let request = try JSONDecoder().decode(Options.self,from:Data(payload.utf8))
        let root = try folder()
        if action == "files" {
            let rows: [[Any]] = try listing(root).map { name in [name,try bytes(root.appendingPathComponent(name))] }
            return String(decoding:try JSONSerialization.data(withJSONObject:rows),as:UTF8.self)
        }
        guard let key = request.key, key == "index" || valid(key) else { throw failure }
        let dest = root.appendingPathComponent(key)
        let index = key == "index"
        let exists = files.fileExists(atPath:dest.path)
        switch action {
        case "read", "write":
            guard index || key.hasPrefix("r") else { throw failure }
            let maxBytes = index ? 262_144 : limit
            if exists, try bytes(dest) > maxBytes { throw failure }
            if action == "read" {
                if !exists && index { return "null" }
                return try String(contentsOf:dest,encoding:.utf8)
            }
            guard let text = request.value, text.utf8.count <= maxBytes else { throw failure }
            let body = Data(text.utf8)
            let header = try JSONDecoder().decode(Header.self,from:body)
            guard header.version == 1 else { throw failure }
            if index {
                var revision = 0
                if exists {
                    let data = try Data(contentsOf:dest)
                    guard let old = try JSONDecoder().decode(Header.self,from:data).revision, old < Int.max else { throw failure }
                    revision = old
                }
                guard header.revision == revision+1 else { throw failure }
            } else {
                let entries = try listing(root)
                let used = try entries.reduce(0) { $0 + (try bytes(root.appendingPathComponent($1))) }
                guard !exists, entries.count < 192, used + body.count <= 1024*limit else { throw failure }
            }
            try body.write(to:dest,options:[.atomic,.completeFileProtection])
            return "true"
        case "weight":
            guard let part else { throw failure }
            let response = try JSONDecoder().decode(Part.self,from:Data(part.utf8))
            if response.error != nil { return part }
            guard key.hasPrefix("w"), let pos = request.offset, let size = request.size,
                  (1...512*limit).contains(size), (0..<size).contains(pos),
                  let chunk = response.chunk, let data = Data(base64Encoded:chunk),
                  data.count == min(limit,size-pos) else { throw failure }
            if pos == 0 {
                let entries = try listing(root)
                let used = try entries.reduce(0) { $0 + (try bytes(root.appendingPathComponent($1))) }
                guard !exists, entries.count < 192, used + size <= 1024*limit else { throw failure }
                try data.write(to:dest,options:[.withoutOverwriting,.completeFileProtection])
            } else {
                guard exists, try bytes(dest) == pos else { throw failure }
                let file = try FileHandle(forWritingTo:dest)
                defer { try? file.close() }
                guard try file.seekToEnd() == UInt64(pos) else { throw failure }
                try file.write(contentsOf:data)
                if pos+data.count == size { try file.synchronize() }
            }
            return String(try bytes(dest))
        case "delete":
            guard !index else { throw failure }
            if exists { try files.removeItem(at:dest) }
            return "true"
        default: throw failure
        }
    }

    func export(_ payload: String, to staging: URL) throws -> URL {
        let options = try JSONDecoder().decode(Options.self,from:Data(payload.utf8))
        guard let name = options.name, name.utf8.count <= 180, !name.isEmpty,
              name.range(of:"^[a-zA-Z0-9_][a-zA-Z0-9_.-]*$", options:.regularExpression) != nil else { throw failure }
        try files.createDirectory(at:staging,withIntermediateDirectories:true)
        let dest = staging.appendingPathComponent(name)
        if let key = options.key, !key.isEmpty {
            guard valid(key), key.hasPrefix("w") else { throw failure }
            let file = try folder().appendingPathComponent(key)
            guard try bytes(file) == options.size else { throw failure }
            try files.copyItem(at:file,to:dest)
        } else {
            guard let value = options.value, value.utf8.count <= limit else { throw failure }
            try Data(value.utf8).write(to:dest,options:.completeFileProtection)
        }
        return dest
    }
}
