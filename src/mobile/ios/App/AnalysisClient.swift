import Foundation

/// Only the bundled local panel can use this ephemeral, no-redirect HTTP client.
private final class NoAnalysisRedirect: NSObject, URLSessionTaskDelegate, @unchecked Sendable {
    func urlSession(_ session: URLSession, task: URLSessionTask, willPerformHTTPRedirection response: HTTPURLResponse,
                    newRequest request: URLRequest, completionHandler: @escaping (URLRequest?) -> Void) {
        completionHandler(nil)
    }
}

enum AnalysisClient {
    private struct Payload: Decodable {
        let url, key, body: String
    }
    private struct Reply: Encodable {
        let status: Int
        let text: String
    }
    private struct Completion: Decodable {
        struct Choice: Decodable {
            struct Message: Decodable { let content: String }
            let message: Message
        }
        let choices: [Choice]
    }
    static func query(_ input: String) async throws -> String {
        let p = try JSONDecoder().decode(Payload.self, from: Data(input.utf8))
        guard let url = URL(string: p.url), url.scheme == "https", url.host != nil,
              url.user == nil, url.password == nil, url.fragment == nil, url.query == nil,
              url.path.hasSuffix("/chat/completions"), (1...1024).contains(p.key.utf8.count),
              p.key.utf8.allSatisfy({ (33...126).contains($0) }), p.body.utf8.count <= 16384 else {
            throw URLError(.badURL)
        }
        let config = URLSessionConfiguration.ephemeral
        config.urlCache = nil
        config.httpCookieStorage = nil
        config.urlCredentialStorage = nil
        config.timeoutIntervalForRequest = 35
        config.timeoutIntervalForResource = 45
        let session = URLSession(configuration: config, delegate: NoAnalysisRedirect(), delegateQueue: nil)
        defer { session.invalidateAndCancel() }
        var request = URLRequest(url: url)
        request.httpMethod = "POST"
        request.httpBody = Data(p.body.utf8)
        request.setValue("application/json", forHTTPHeaderField: "Content-Type")
        request.setValue("Bearer " + p.key, forHTTPHeaderField: "Authorization")
        try Task.checkCancellation()
        let (bytes,response) = try await session.bytes(for: request)
        guard let code = (response as? HTTPURLResponse)?.statusCode else { throw URLError(.badServerResponse) }
        var text = ""
        if code == 200 {
            var data = Data()
            for try await byte in bytes {
                guard data.count < 131072 else { throw URLError(.dataLengthExceedsMaximum) }
                data.append(byte)
            }
            let result = try JSONDecoder().decode(Completion.self, from: data)
            text = String((result.choices.first?.message.content ?? "").prefix(4096)).replacingOccurrences(of:p.key, with:"***")
        }
        return String(decoding:try JSONEncoder().encode(Reply(status:code,text:text)),as:UTF8.self)
    }
}
