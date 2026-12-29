import SwiftUI
import AppIntents

@main
struct RemoteAnythingApp: App {
    @StateObject private var workspace = Workspace()
    init() {
        try? FileManager.default.removeItem(at: FileBrowser.cache)
    }
    var body: some Scene {
        WindowGroup {
            RootView(live:workspace.live)
                .environmentObject(workspace)
        }
    }
}

struct RootView: View {
    @EnvironmentObject var workspace: Workspace
    @Environment(\.scenePhase) var phase
    @ObservedObject var live: LiveMonitor
    @AppStorage("openServers") var opening = false
    var body: some View {
        Group {
            if let selected = workspace.selected {
                ServerView(session:selected).id(selected.id)
                    .modifier(LabPresentation(session:selected))
            } else { Servers() }
        }
        .sheet(isPresented:$workspace.showServers) { Servers() }
        .sheet(isPresented:$workspace.showNotices) { Notices() }
        .onChange(of:phase,initial:true) { _,new in workspace.foreground(new == .active) }
        .onChange(of:opening,initial:true) { _,flag in
            guard flag else { return }
            if let raw = UserDefaults.standard.string(forKey:"requestedHost"), let id = UUID(uuidString:raw),
               workspace.sessions.contains(where:{ $0.id == id }) { workspace.current = id }
            else if workspace.selected != nil { workspace.showServers = true }
            opening = false
        }
        .onReceive(NotificationCenter.default.publisher(for: UIApplication.didReceiveMemoryWarningNotification)) { _ in
            for s in workspace.sessions {
                s.metrics.reduceMemory()
                s.console.trim()
                if s.pane != .files && !s.files.busy && s.files.export == nil { s.files.listing = nil }
            }
        }
        .onOpenURL { url in
            guard url.isFileURL else { return }
            guard let session = workspace.selected, !session.remote.demo else {
                workspace.issue = "请先连接目标服务器，再选择需要上传的文件。"
                return
            }
            session.pendingFile = url
            session.pane = .files
        }
        .onChange(of:live.problem) { _,error in
            guard let error else { return }
            workspace.sessions.forEach { $0.metrics.unpin() }
            workspace.issue = error
            live.problem = nil
        }
        .alert("RemoteAnything",isPresented:Binding(get:{ workspace.issue != nil },set:{ if !$0 { workspace.issue = nil } })) {
            Button("好",role:.cancel) {}
        } message: { Text(workspace.issue ?? "") }
        .overlay(alignment:.top) { MessageBanner() }
        .overlay { if phase == .background { Rectangle().fill(.regularMaterial).ignoresSafeArea() } }
    }
}

private struct LabPresentation: ViewModifier {
    @ObservedObject var session: HostSession
    func body(content: Content) -> some View {
        content.fullScreenCover(item:$session.lab) { page in
            WorkbenchSheet(session:session,page:page)
        }
    }
}

struct ServerView: View {
    @ObservedObject var session: HostSession
    @EnvironmentObject var workspace: Workspace
    @Environment(\.horizontalSizeClass) var width
    var body: some View {
        if width == .regular {
            NavigationSplitView {
                List {
                    Section("服务器") {
                        Button { workspace.showServers = true } label: { Label(session.host.name,systemImage:"server.rack") }
                    }
                    Section("工作区") {
                        ForEach(Pane.allCases) { item in
                            Button { session.pane = item } label: {
                                Label(item.fullName,systemImage:item.symbol)
                                    .frame(maxWidth:.infinity,alignment:.leading).contentShape(Rectangle())
                            }
                            .listRowBackground(item == session.pane ? Color.accentColor.opacity(0.13) : Color.clear)
                        }
                    }
                }.navigationTitle("RemoteAnything").navigationBarTitleDisplayMode(.inline)
                    .navigationSplitViewColumnWidth(min:210,ideal:240,max:300)
            } detail: {
                panel(session.pane).id(session.pane)
            }.navigationSplitViewStyle(.balanced)
        } else {
            TabView(selection:$session.pane) {
                ForEach(Pane.allCases) { item in
                    panel(item).tabItem { Label(item.name,systemImage:item.symbol) }.tag(item)
                }
            }
        }
    }
    private func panel(_ item:Pane) -> some View {
        NavigationStack {
            screen(item).toolbar {
                ToolbarItem(placement:.topBarLeading) {
                    Button { workspace.showServers = true } label: {
                        HStack(spacing:6) {
                            Circle().fill(session.stale ? .orange : .green).frame(width:8,height:8)
                            Text(session.host.name).font(.subheadline.weight(.semibold)).lineLimit(1).truncationMode(.middle).frame(maxWidth:135,alignment:.leading)
                            Image(systemName:"chevron.down").font(.caption2)
                        }
                    }.accessibilityLabel("切换服务器")
                }
                ToolbarItemGroup(placement:.topBarTrailing) {
                    HelpLink(slug: ["resources","tensorboard","files","files","apple"][item.rawValue])
                    Button { workspace.showNotices = true } label: {
                        Image(systemName:"bell").overlay(alignment:.topTrailing) {
                            if workspace.notices.contains(where:\.unread) {
                                Circle().fill(.red).frame(width:8,height:8).offset(x:2,y:-2)
                            }
                        }
                    }.accessibilityLabel("通知中心")
                }
            }
            .safeAreaInset(edge:.top,spacing:0) {
                if session.stale {
                    Text("上次采样失败，正在重试").font(.caption).foregroundStyle(.orange).padding(5)
                } else if session.remote.demo {
                    Text("演示数据 · 未连接服务器").font(.caption)
                        .foregroundStyle(item == .terminal ? Color.white.opacity(0.78) : Color.secondary)
                        .padding(4)
                }
            }
        }
    }
    @ViewBuilder private func screen(_ pane:Pane) -> some View {
        switch pane {
        case .resources: ResourceView(model:session.metrics, remote:session.remote, samplingFailed:session.stale)
        case .training: TrainingView(model:session.metrics,remote:session.remote,showLab:{ session.lab = .training })
        case .terminal: TerminalView(session:session,log:session.console)
        case .files: FilesView(session:session,browser:session.files)
        case .tools: ToolsView(session:session,live:workspace.live)
        }
    }
}

struct ShortcutHost: AppEntity {
    static let typeDisplayRepresentation: TypeDisplayRepresentation = "服务器"
    static let defaultQuery = Query()
    let id: UUID
    let name: String
    var displayRepresentation: DisplayRepresentation { DisplayRepresentation(title: "\(name)") }
    struct Query: EntityQuery {
        func entities(for identifiers:[UUID]) async throws -> [ShortcutHost] {
            try await suggestedEntities().filter { identifiers.contains($0.id) }
        }
        func suggestedEntities() async throws -> [ShortcutHost] {
            guard let data = UserDefaults.standard.data(forKey:"profiles.v1") else { return [] }
            return try JSONDecoder().decode([HostProfile].self,from:data).map { ShortcutHost(id:$0.id,name:$0.name) }
        }
    }
}
struct OpenServer: AppIntent {
    static let title: LocalizedStringResource = "打开服务器"
    static let openAppWhenRun = true
    @Parameter(title:"服务器") var server: ShortcutHost?
    @MainActor func perform() async throws -> some IntentResult {
        UserDefaults.standard.set(server?.id.uuidString,forKey:"requestedHost")
        UserDefaults.standard.set(true,forKey:"openServers")
        return .result()
    }
}
struct RemoteShortcuts: AppShortcutsProvider {
    static var appShortcuts: [AppShortcut] {
        AppShortcut(intent: OpenServer(),phrases:["打开 \(.applicationName) 的服务器"],shortTitle:"打开服务器",systemImageName:"server.rack")
    }
}
