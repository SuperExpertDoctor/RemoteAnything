import SwiftUI
import UniformTypeIdentifiers

struct Servers: View {
    @EnvironmentObject var workspace: Workspace
    @State private var editing: HostProfile?
    @State private var removing: HostProfile?
    @State private var library: HostSession?
    var body: some View {
        NavigationStack {
            List {
                if !workspace.sessions.isEmpty {
                    Section("已连接") {
                        ForEach(workspace.sessions) { item in
                            HStack {
                                Button {
                                    workspace.current = item.id
                                    workspace.showServers = false
                                } label: {
                                    Label {
                                        VStack(alignment: .leading) {
                                            Text(item.host.name).bold()
                                            Text(item.remote.demo ? "本地演示" : item.host.endpoint).font(.caption).foregroundStyle(.secondary)
                                        }
                                    } icon: { Image(systemName: "server.rack").foregroundStyle(.green) }
                                }
                                Spacer()
                                Button("断开", role: .destructive) { workspace.disconnect(item.id) }
                                    .buttonStyle(.bordered)
                            }.buttonStyle(.borderless)
                        }
                    }
                }
                Section("我的服务器") {
                    Button {
                        let local = HostSession(host:HostProfile(alias:"本机"),remote:RemoteClient())
                        local.lab = .archive
                        library = local
                    } label: { Label("本机实验库 · 离线分析",systemImage:"archivebox") }
                    ForEach(workspace.profiles.filter { p in !workspace.sessions.contains { $0.id == p.id } }) { host in
                        Button { editing = host } label: {
                            Label {
                                VStack(alignment: .leading) {
                                    Text(host.name).font(.headline)
                                    Text(host.endpoint).font(.subheadline).foregroundStyle(.secondary)
                                }
                            } icon: { Image(systemName: host.saved ? "lock.shield" : "server.rack") }
                        }.swipeActions {
                            Button("移除", role: .destructive) { removing = host }
                        }
                    }
                    Button { editing = HostProfile() } label: { Label("添加 SSH 服务器", systemImage: "plus.circle") }
                }
                if workspace.sessions.isEmpty {
                    Section {
                        Button { workspace.demo() } label: { Label("查看演示数据", systemImage: "chart.xyaxis.line") }
                    } footer: { Text("无需登录即可体验看板。演示不会访问服务器。") }
                }
            }
            .navigationTitle("服务器")
            .toolbar {
                if !workspace.sessions.isEmpty { Button("完成") { workspace.showServers = false } }
                else if !workspace.notices.isEmpty { Button("通知") { workspace.showNotices = true } }
            }
            .sheet(item: $editing) { host in Login(target: host) }
            .fullScreenCover(item:$library) { host in WorkbenchSheet(session:host,page:.archive) }
            .confirmationDialog("确定移除此服务器及保存在本机的凭据？此操作不可恢复。", isPresented: Binding(
                get: { removing != nil }, set: { if !$0 { removing = nil } }), titleVisibility: .visible,
                presenting: removing) { host in
                    Button("移除", role: .destructive) { workspace.delete(host) }
                    Button("取消", role: .cancel) {}
                }
        }
    }
}

private enum AuthMode: String, CaseIterable {
    case password = "密码", file = "密钥文件", paste = "粘贴密钥", saved = "钥匙串"
}

private struct Login: View {
    @EnvironmentObject var workspace: Workspace
    @Environment(\.dismiss) var dismiss
    @State var target: HostProfile
    @State private var port = ""
    @State private var auth = AuthMode.password
    @State private var secret = Credentials()
    @State private var retain = false
    @State private var importing = false
    @State private var filename = ""
    @State private var busy = false
    @State private var problem: String?
    @State private var question = false
    @State private var fingerprint = ""
    @State private var operation: Task<Void,Never>?
    private let remote = RemoteClient()

    var body: some View {
        NavigationStack {
            Form {
                Section("服务器") {
                    TextField("服务器名称（选填）", text: $target.alias)
                    TextField("地址", text: $target.host).keyboardType(.URL)
                    TextField("用户名", text: $target.user)
                    TextField("端口", text: $port).keyboardType(.numberPad)
                }
                Section("身份验证") {
                    Picker("登录方式", selection: $auth) {
                        ForEach(AuthMode.allCases.filter { $0 != .saved || target.saved }, id: \.self) { Text($0.rawValue).tag($0) }
                    }.onChange(of: auth) { _,_ in secret = Credentials(); filename = "" }
                    if auth == .file { Button(filename.isEmpty ? "选择私钥文件" : filename) { importing = true } }
                    if auth == .paste {
                        TextEditor(text: $secret.key).font(.system(.footnote, design:.monospaced)).frame(minHeight: 120)
                            .accessibilityLabel("密钥内容")
                    }
                    if auth != .saved {
                        SecureField(auth == .password ? "SSH 登录密码" : "私钥口令（选填）", text: $secret.password)
                    }
                    Toggle("在本机钥匙串中保存凭据", isOn: $retain)
                }
                if let problem { Text(problem).foregroundStyle(.red).textSelection(.enabled) }
                Button { begin() } label: {
                    HStack {
                        Spacer()
                        if busy { ProgressView() }
                        Text(busy ? "正在连接…" : "连接服务器").bold()
                        Spacer()
                    }
                }
            }
            .textInputAutocapitalization(.never).autocorrectionDisabled()
            .disabled(busy)
            .navigationTitle("连接服务器").navigationBarTitleDisplayMode(.inline)
            .toolbar { ToolbarItem(placement: .cancellationAction) { Button("取消") { operation?.cancel(); dismiss() } } }
            .onAppear { port = String(target.port); if target.saved { auth = .saved; retain = true } }
            .onDisappear { operation?.cancel(); secret = Credentials() }
            .interactiveDismissDisabled(busy)
            .alert("首次连接，确认 SSH 主机指纹", isPresented: $question) {
                Button("取消", role: .cancel) { busy = false }
                Button("确认并连接") { operation = Task { await authenticate() } }
            } message: { Text("\(target.host):\(target.port)\n\(fingerprint)\n请先向管理员核对以上指纹。") }
            .fileImporter(isPresented: $importing, allowedContentTypes: [.data]) { result in
                do {
                    let url = try result.get()
                    let scoped = url.startAccessingSecurityScopedResource()
                    defer { if scoped { url.stopAccessingSecurityScopedResource() } }
                    let file = try FileHandle(forReadingFrom: url)
                    defer { try? file.close() }
                    let bytes = try file.read(upToCount: 131073) ?? Data()
                    guard bytes.count <= 131072, let key = String(data: bytes, encoding:.utf8), key.contains("PRIVATE KEY") else {
                        throw ClientError("请选择 128 KiB 以内的文本私钥")
                    }
                    filename = url.lastPathComponent
                    secret.key = key
                } catch { problem = error.localizedDescription }
            }
        }
    }

    @MainActor private func begin() {
        problem = nil
        target.user = target.user.trimmingCharacters(in: .whitespacesAndNewlines)
        target.host = target.host.trimmingCharacters(in: .whitespacesAndNewlines)
        target.port = Int(port) ?? 0
        guard target.valid else { problem = "请检查地址、用户名和端口（1–65535）"; return }
        if let open = workspace.sessions.first(where: { !$0.remote.demo && $0.host.matches(target) }) {
            workspace.current = open.id
            workspace.showServers = false
            dismiss()
            return
        }
        guard workspace.sessions.count < 6 else { problem = "请先断开一个会话，最多同时连接 6 台服务器"; return }
        if let old = workspace.profiles.first(where: { $0.matches(target) }) {
            target.id = old.id
            target.fingerprint = old.fingerprint
            if target.alias.isEmpty { target.alias = old.alias }
        } else if !target.fingerprint.isEmpty {
            if auth == .saved { problem = "地址、端口或用户改变后请重新输入凭据"; return }
            target.id = UUID()
            target.fingerprint = ""
        }
        guard auth == .saved || auth == .password || (!secret.key.isEmpty && secret.key.utf8.count <= 131072) else {
            problem = "请提供 128 KiB 以内的私钥"; return
        }
        busy = true
        operation = Task {
            do {
                fingerprint = try await remote.fingerprint(target)
                try Task.checkCancellation()
                if target.fingerprint.isEmpty { question = true; return }
                guard target.fingerprint == fingerprint else {
                    throw ClientError("SSH 主机指纹已改变，已拒绝连接。请先核实服务器身份。")
                }
                await authenticate()
            } catch { problem = error.localizedDescription; busy = false }
        }
    }
    @MainActor private func authenticate() async {
        defer { busy = false }
        do {
            let credential: Credentials
            if auth == .saved { credential = try await Keychain.retrieve(target) }
            else { credential = secret }
            try Task.checkCancellation()
            try await remote.connect(target, fingerprint: fingerprint, credential: credential)
            if Task.isCancelled { await remote.disconnect(); return }
            target.fingerprint = fingerprint
            target.saved = workspace.profiles.first(where: { $0.id == target.id })?.saved ?? false
            do {
                if retain {
                    if auth != .saved { try Keychain.save(credential, for: target) }
                    target.saved = true
                } else { try Keychain.remove(target.id); target.saved = false }
            } catch { workspace.issue = error.localizedDescription }
            workspace.update(target)
            let session = HostSession(host: target, remote: remote)
            workspace.append(session)
            secret = Credentials()
            dismiss()
        } catch { problem = error.localizedDescription }
    }
}
