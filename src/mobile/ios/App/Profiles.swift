import Foundation
import Security
import LocalAuthentication

struct HostProfile: Codable, Identifiable, Equatable {
    var id = UUID()
    var alias = ""
    var host = ""
    var port = 22
    var user = ""
    var fingerprint = ""
    var saved = false
    var name: String { alias.isEmpty ? "\(host)-\(user)-\(port)" : alias }
    var endpoint: String { "\(user)@\(host):\(port)" }
    func matches(_ other: Self) -> Bool {
        host.lowercased() == other.host.lowercased() && user == other.user && port == other.port
    }
    var valid: Bool {
        !host.isEmpty && host.utf8.count <= 255 && !host.contains(where: \.isWhitespace) &&
        !user.isEmpty && user.utf8.count <= 255 && !user.contains(where: \.isWhitespace) &&
        (1...65535).contains(port) && alias.count <= 64
    }
}

struct Credentials: Codable {
    var password = ""
    var key = ""
}

// Never store login material in UserDefaults. Authorize each retrieval independently.
// A credential can only be retrieved for its original endpoint AND host key.
enum Keychain {
    private static func query(_ id: UUID) -> [String: Any] {
        [kSecClass as String: kSecClassGenericPassword,
         kSecAttrService as String: "io.remoteanything.ssh",
         kSecAttrAccount as String: id.uuidString]
    }
    struct Record: Codable {
        let host: String
        let user: String
        let port: Int
        let fingerprint: String
        let secret: Credentials
    }
    static func remove(_ id: UUID) throws {
        let result = SecItemDelete(query(id) as CFDictionary)
        if result != errSecSuccess && result != errSecItemNotFound { throw ClientError("无法移除钥匙串记录") }
    }
    static func save(_ secret: Credentials, for target: HostProfile) throws {
        var settings = query(target.id)
        guard let acl = SecAccessControlCreateWithFlags(nil, kSecAttrAccessibleWhenPasscodeSetThisDeviceOnly,
                                                      .userPresence, nil) else {
            throw ClientError("请先设置设备密码")
        }
        let record = Record(host: target.host, user: target.user, port: target.port,
                            fingerprint: target.fingerprint, secret: secret)
        settings[kSecAttrAccessControl as String] = acl
        let encoded = try JSONEncoder().encode(record)
        settings[kSecValueData as String] = encoded
        let update = [kSecValueData as String: encoded]
        let status = SecItemUpdate(query(target.id) as CFDictionary, update as CFDictionary)
        if status == errSecSuccess { return }
        guard status == errSecItemNotFound, SecItemAdd(settings as CFDictionary, nil) == errSecSuccess else {
            throw ClientError("凭据未保存，请检查设备密码及钥匙串容量")
        }
    }
    static func retrieve(_ target: HostProfile) async throws -> Credentials {
        try await Task.detached(priority: .userInitiated) {
            var settings = query(target.id)
            settings[kSecReturnData as String] = true
            let context = LAContext()
            settings[kSecUseAuthenticationContext as String] = context
            context.localizedReason = "解锁 \(target.endpoint) 的 SSH 凭据"
            var item: CFTypeRef?
            guard SecItemCopyMatching(settings as CFDictionary, &item) == errSecSuccess,
                  let data = item as? Data else { throw ClientError("凭据未解锁，请重试或手动输入") }
            let r = try JSONDecoder().decode(Record.self, from: data)
            guard r.user == target.user && r.host == target.host && r.port == target.port &&
                  r.fingerprint == target.fingerprint && !r.fingerprint.isEmpty else {
                throw ClientError("存档与原主机不匹配，请手动输入")
            }
            return r.secret
        }.value
    }
}
