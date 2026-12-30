import SwiftUI
import UIKit
import UserNotifications

struct Notice: Identifiable {
    let id = UUID()
    let title: String
    let host: String
    let endpoint: String
    let time = Date()
    var unread = true
}

enum Pane: Int, CaseIterable, Identifiable {
    case resources, training, terminal, files, tools
    var id: Int { rawValue }
    var name: String { ["资源","训练","终端","文件","更多"][rawValue] }
    var fullName: String { ["资源监视","训练看板","终端","远程文件","更多工具"][rawValue] }
    var symbol: String { ["waveform.path.ecg", "chart.xyaxis.line", "terminal", "folder", "ellipsis.circle"][rawValue] }
}

@MainActor
final class HostSession: ObservableObject, Identifiable {
    nonisolated let host: HostProfile
    nonisolated var id: UUID { host.id }
    let remote: RemoteClient
    let metrics = MetricsModel()
    let console = ConsoleBuffer()
    let files = FileBrowser()
    @Published var pane = Pane.resources
    @Published var lab: LabPage?
    var watches = "[]"
    var repository = ""
    @Published var pendingFile: URL?
    @Published var stale = false
    private var poll: Task<Void, Never>?
    private var generation = UUID()
    private var finished = false

    init(host: HostProfile, remote: RemoteClient) {
        self.host = host
        self.remote = remote
        if remote.demo { metrics.seedDemo() }
    }

    func watch(_ active: Bool, workspace: Workspace) {
        if !active {
            generation = UUID()
            poll?.cancel()
            poll = nil
            return
        }
        guard !remote.demo, !finished, poll == nil else { return }
        let stamp = generation
        let client = remote
        let model = metrics
        poll = Task { [weak self, weak workspace] in
            var failures = 0
            var refresh = true
            while !Task.isCancelled {
                do {
                    let prior = self?.lab == .process ? "[]" : (self?.watches ?? "[]")
                    try await model.sample(client, watches:prior)
                    guard !Task.isCancelled, stamp == self?.generation else { return }
                    if let self, prior == watches, lab != .process, let saved = model.current?.watchState, saved.utf8.count<=65536 {
                        watches = saved
                        for pid in (model.current?.exits ?? []).prefix(32) {
                            workspace?.notify("监视进程已退出 · PID \(pid)",host:host)
                        }
                    }
                    failures = 0
                    self?.stale = false
                    if refresh && self?.lab != .training { try? await model.syncTraining(client) }
                    refresh.toggle()
                } catch {
                    guard !Task.isCancelled, stamp == self?.generation else { return }
                    failures += 1
                    self?.stale = true
                    if failures >= 3, let self {
                        if (try? await client.exec("printf RA_OK"))?.contains("RA_OK") == true {
                            if failures == 3 { workspace?.notify("采样失败，请检查远端 Python 3 和 /proc", host: self.host) }
                        } else if !Task.isCancelled && stamp == self.generation {
                            workspace?.notify("SSH 连接中断", host: self.host)
                            workspace?.disconnect(self.id)
                            return
                        }
                    }
                }
                try? await Task.sleep(for: .seconds(5))
            }
        }
    }

    func stop() {
        finished = true
        lab = nil
        watches = "[]"
        repository = ""
        generation = UUID()
        poll?.cancel()
        poll = nil
        pendingFile = nil
        metrics.reset()
        files.reset()
        console.clear()
        Task { [remote] in await remote.disconnect() }
    }
}

@MainActor
final class Workspace: ObservableObject {
    @Published var profiles: [HostProfile] = []
    @Published var sessions: [HostSession] = []
    @Published var current: UUID?
    @Published var notices: [Notice] = []
    @Published var banner: Notice?
    @Published var issue: String?
    @Published var showServers = false
    @Published var showNotices = false
    @Published var active = true
    let live = LiveMonitor()
    var selected: HostSession? { sessions.first { $0.id == current } ?? sessions.first }
    private let key = "profiles.v1"

    init() {
        live.dismissed = { [weak self] id in
            self?.sessions.first(where: { $0.id == id })?.metrics.unpin()
        }
        if let raw = UserDefaults.standard.data(forKey: key),
           let list = try? JSONDecoder().decode([HostProfile].self, from: raw) { profiles = list }
        #if DEBUG && targetEnvironment(simulator)
        if ProcessInfo.processInfo.arguments.contains("-check-session-lifetimes") {
            for _ in 0..<8 {
                weak var retired: HostSession?
                weak var retiredModel: MetricsModel?
                autoreleasepool {
                    demo()
                    retired = selected
                    retiredModel = selected?.metrics
                    if let session = selected {
                        session.console.output = String(repeating: "训练日志\n", count: 4_000)
                        session.console.trim()
                        session.metrics.reduceMemory()
                        precondition(session.console.output.utf8.count <= 16_384 && !session.console.output.hasPrefix("\u{FFFD}"))
                        precondition(session.metrics.history.count <= 60)
                        disconnect(session.id)
                    }
                }
                precondition(retired == nil && retiredModel == nil && sessions.isEmpty)
            }
            notices.removeAll()
        }
        #endif
        if ProcessInfo.processInfo.arguments.contains("-demo") { demo() }
    }

    func demo() {
        if let open = sessions.first(where: { $0.remote.demo }) { current = open.id; showServers = false; return }
        let host = HostProfile(alias: "训练机 A", host: "192.0.2.10", user: "train")
        let s = HostSession(host: host, remote: RemoteClient(demo: true))
        let flags = ProcessInfo.processInfo.arguments
        if let i = flags.firstIndex(of: "-pane"), flags.count > i + 1, let p = Int(flags[i+1]) {
            s.pane = Pane(rawValue: p) ?? .resources
        }
        #if DEBUG && targetEnvironment(simulator)
        if flags.contains("-check-evaluation") { s.lab = .archive }
        #endif
        append(s)
        notify("GPU 3 已空闲", host: host, simulated: true)
        if flags.contains("-notices") { showNotices = true }
    }

    func update(_ profile: HostProfile) {
        profiles.removeAll { $0.id == profile.id }
        profiles.insert(profile, at: 0)
        persist()
    }
    private func persist() {
        do { UserDefaults.standard.set(try JSONEncoder().encode(profiles), forKey: key) }
        catch { issue = "无法保存服务器信息" }
    }
    func delete(_ target: HostProfile) {
        do {
            try Keychain.remove(target.id)
            disconnect(target.id)
            profiles.removeAll { $0.id == target.id }
            persist()
        } catch { issue = error.localizedDescription }
    }
    func append(_ session: HostSession) {
        let profile = session.host
        sessions.append(session)
        session.metrics.boardFailure = { [weak self] message in self?.notify("TensorBoard · " + message, host: profile) }
        session.metrics.idleChanged = { [weak self] message in self?.notify(message, host: profile) }
        session.metrics.unpinned = { [weak self] in
            if self?.live.active == profile.id { self?.live.end() }
        }
        session.metrics.pinned = { [weak self] title, value, detail, trend in
            guard let self else { return }
            for other in self.sessions where other.id != profile.id { other.metrics.unpin() }
            self.live.show(profile, metric: title, value: value, detail: detail, trend: trend)
        }
        current = profile.id
        showServers = false
        session.watch(active, workspace: self)
        if !session.remote.demo { notify("SSH 连接成功", host: profile) }
    }
    func foreground(_ state: Bool) {
        active = state
        if !state { banner = nil }
        sessions.forEach { $0.watch(state, workspace: self) }
    }
    func disconnect(_ id: UUID) {
        guard let item = sessions.first(where: { $0.id == id }) else { return }
        if live.active == id { live.end() }
        item.stop()
        sessions.removeAll { $0.id == id }
        if current == id { current = sessions.first?.id }
        if sessions.isEmpty { showServers = false }
    }
    func notify(_ title: String, host: HostProfile, simulated: Bool = false, shown: Bool = false) {
        let item = Notice(title: title, host: host.name, endpoint: host.endpoint)
        notices.insert(item, at: 0)
        if notices.count > 80 { notices.removeLast(notices.count - 80) }
        if active || UIApplication.shared.applicationState != .background {
            if active && !simulated && !shown && !showNotices && !UserDefaults.standard.bool(forKey:"muteInside") {
                banner = item
            }
            return
        }
        guard !simulated, UserDefaults.standard.bool(forKey: "alerts") else { return }
        let content = UNMutableNotificationContent()
        let details = UserDefaults.standard.bool(forKey:"showAlertDetails")
        content.title = details && !host.alias.isEmpty ? host.alias : "RemoteAnything"
        content.body = details ? title : "有新消息，请打开应用查看"
        content.sound = .default
        UNUserNotificationCenter.current().add(UNNotificationRequest(
            identifier: host.id.uuidString + (title.contains("GPU") ? ".gpu" : ".ssh"),
            content: content, trigger: nil)) { _ in }
    }
}

struct MessageBanner: View {
    @EnvironmentObject var workspace: Workspace
    var body: some View {
        if let item = workspace.banner {
            HStack(spacing:10) {
                Image(systemName:"bell.badge").foregroundStyle(.tint)
                Text(item.host + " · " + item.title).font(.subheadline.weight(.medium)).lineLimit(3)
                Spacer(minLength:0)
                Button { workspace.banner = nil } label: {
                    Image(systemName:"xmark").frame(width:36,height:36)
                }.accessibilityLabel("关闭提醒")
            }
            .padding(10)
            .frame(maxWidth:540)
            .background(.regularMaterial,in:RoundedRectangle(cornerRadius:16))
            .shadow(color:.black.opacity(0.12),radius:7,y:4)
            .padding(10)
            .task(id:item.id) {
                try? await Task.sleep(for:.seconds(4))
                if !Task.isCancelled && item.id == workspace.banner?.id { workspace.banner = nil }
            }
        }
    }
}
