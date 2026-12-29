import SwiftUI
import UserNotifications

struct ToolsView: View {
    @EnvironmentObject var workspace: Workspace
    @ObservedObject var session: HostSession
    @ObservedObject var live: LiveMonitor
    @AppStorage("alerts") private var alerts = false
    @AppStorage("muteInside") private var muteInside = false
    @AppStorage("showAlertDetails") private var showAlertDetails = false
    @State private var asking = false
    var body: some View {
        List {
            Section {
                Button { workspace.showServers = true } label: { Label("我的服务器",systemImage:"server.rack") }
                Button { workspace.showNotices = true } label: { Label("通知中心",systemImage:"bell") }
                if live.active != nil {
                    Button { workspace.sessions.forEach { $0.metrics.unpin() }; live.end() } label: {
                        Label("结束锁屏实时活动",systemImage:"waveform.path.ecg")
                    }
                }
            } footer: { Text("在 GPU 或训练指标旁点图钉，可在锁屏显示指标、趋势和采样时间。仅在应用可更新时同步。") }
            Section("服务器工具") {
                NavigationLink { Radar(model:session.metrics) } label: { Label("GPU 资源雷达",systemImage:"scope") }
                if !session.remote.demo {
                    ForEach([LabPage.process, .git, .training]) { page in
                        Button { session.lab = page } label: { Label(page.title, systemImage:page.symbol) }
                    }
                }
                ForEach(Inspection.allCases.filter { session.remote.demo || $0 == .gpu || $0 == .conda },id:\.self) { tool in
                    NavigationLink { InspectView(tool:tool,remote:session.remote) } label: {
                        Label(tool.rawValue,systemImage:tool.symbol)
                    }
                }
            }
            Section {
                Toggle("前台应用内提醒",isOn:Binding(get:{ !muteInside },set:{ muteInside = !$0 }))
                Toggle("后台系统通知",isOn:Binding(get:{ alerts },set:{ flag in
                    guard flag else { alerts = false; return }
                    asking = true
                    Task {
                        alerts = (try? await UNUserNotificationCenter.current().requestAuthorization(options:[.alert,.sound])) == true
                        asking = false
                        if !alerts { workspace.issue = "请在系统设置中允许通知" }
                    }
                })).disabled(asking)
                Toggle("显示系统通知详情",isOn:$showAlertDetails).disabled(!alerts)
                NavigationLink("开源许可") { Licenses() }
            } footer: { Text("后台可能暂停采样。通知中心最多保留本次使用期间的 80 条消息。") }
        }
        .navigationTitle("更多工具")
    }
}

private struct Licenses: View {
    var body: some View {
        List {
            ForEach(["openssl","libssh2"],id:\.self) { name in
                if let url = Bundle.main.url(forResource: name+"-LICENSE", withExtension:"txt"),
                   let text = try? String(contentsOf:url,encoding:.utf8) {
                    NavigationLink(name) { ScrollView { Text(text).font(.footnote).padding().textSelection(.enabled) } }
                }
            }
        }.navigationTitle("开源许可")
    }
}

private struct Radar: View {
    @ObservedObject var model: MetricsModel
    @State private var idleOnly = false
    @State private var query = ""
    @State private var free = 0
    var body: some View {
        List {
            Section("筛选") {
                Toggle("只显示空闲",isOn:$idleOnly)
                Stepper("可用显存 ≥ \(free) GiB",value:$free,in:0...192)
            }
            Section("空闲条件") {
                Stepper("利用率 ≤ \(Int(model.idleLoad))%",value:$model.idleLoad,in:0...100)
                Stepper("已用显存 ≤ \(Int(model.idleMiB)) MiB",value:$model.idleMiB,in:0...65536,step:256)
                Toggle("连续两次空闲时提醒",isOn:$model.notifyIdle)
            }
            Section("当前服务器") {
                let gpus = (model.current?.gpu ?? []).filter { gpu in
                    (!idleOnly || model.isIdle(gpu)) && (query.isEmpty || gpu.name.localizedCaseInsensitiveContains(query)) &&
                    (free == 0 || gpu.used >= 0 && gpu.total >= gpu.used && gpu.total - gpu.used >= 1024 * free)
                }
                if gpus.isEmpty { Text("没有符合条件的 GPU").foregroundStyle(.secondary) }
                ForEach(gpus) { gpu in
                    VStack(alignment:.leading,spacing:6) {
                        Text("GPU \(gpu.id) · \(gpu.name)").font(.headline)
                        HStack {
                            Text(model.isIdle(gpu) ? "空闲" : gpu.load < 0 || gpu.used < 0 ? "未知" : "使用中")
                                .foregroundStyle(model.isIdle(gpu) ? Color.green : Color.secondary)
                            Spacer()
                            if gpu.load >= 0 { Text("\(gpu.load)%") }
                            if gpu.used >= 0 { Text("\(gpu.used) MiB") }
                        }.font(.subheadline)
                    }
                }
            }
        }
        .searchable(text:$query,prompt:"搜索 GPU 型号")
        .navigationTitle("GPU 资源雷达")
    }
}

enum Inspection: String, CaseIterable {
    case processes = "进程监视", gpu = "GPU 进程与显存", ports = "监听端口", conda = "Conda 环境", git = "Git Graph"
    var symbol: String {
        switch self {
        case .processes: return "list.bullet.rectangle"
        case .gpu: return "cpu"
        case .ports: return "point.3.connected.trianglepath.dotted"
        case .conda: return "cube"
        case .git: return "point.topleft.down.to.point.bottomright.curvepath"
        }
    }
    func command(path:String) -> String {
        switch self {
        case .processes: return #"ps -u "$(id -u)" -o pid,%cpu,rss,stat,comm --sort=-rss | head -61"#
        case .gpu: return "nvidia-smi --query-compute-apps=pid,process_name,used_memory --format=csv 2>&1 | head -100"
        case .ports: return "ss -lntp 2>&1 | head -100"
        case .conda: return "conda env list 2>&1 | head -120"
        case .git: return "git --no-pager -C " + MonitorScripts.quote(path) + " log --graph --oneline --decorate --all -100 2>&1 | head -c 65536"
        }
    }
}

struct InspectView: View {
    var tool: Inspection
    let remote: RemoteClient
    @State private var path = "."
    @State private var output = ""
    @State private var refresh = 0
    @State private var working = false
    var body: some View {
        VStack {
            if tool == .git {
                HStack {
                    TextField("远端仓库绝对路径",text:$path).textInputAutocapitalization(.never)
                        .autocorrectionDisabled().textFieldStyle(.roundedBorder).onSubmit { refresh += 1 }
                    Button("打开") { refresh += 1 }
                }.padding(.horizontal)
            }
            ScrollView([.horizontal,.vertical]) {
                Text(output).textSelection(.enabled).font(.system(.footnote,design:.monospaced)).padding()
            }.frame(maxWidth:.infinity,maxHeight:.infinity,alignment:.topLeading)
            if working { ProgressView() }
        }
        .navigationTitle(tool.rawValue).navigationBarTitleDisplayMode(.inline)
        .toolbar { Button("刷新") { refresh += 1 }.disabled(working) }
        .task(id:refresh) {
            working = true
            defer { working = false }
            if remote.demo { output = DemoData.inspection(tool); return }
            do {
                let data = try await remote.exec(tool.command(path:path))
                if !Task.isCancelled { output = data.isEmpty ? "暂无数据" : String(data.prefix(65536)) }
            } catch { if !Task.isCancelled { output = error.localizedDescription } }
        }
    }
}

struct Notices: View {
    @EnvironmentObject var workspace: Workspace
    @Environment(\.dismiss) var dismiss
    @State private var confirm = false
    var body: some View {
        NavigationStack {
            List {
                if workspace.notices.isEmpty {
                    ContentUnavailableView("暂无通知",systemImage:"bell")
                } else {
                    Section {
                        ForEach(workspace.notices) { item in
                            NavigationLink {
                                List {
                                    LabeledContent("服务器",value:item.host)
                                    LabeledContent("连接",value:item.endpoint)
                                    LabeledContent("状态",value:item.title)
                                    LabeledContent("时间",value:item.time.formatted())
                                }.navigationTitle("消息详情").onAppear {
                                    if let i = workspace.notices.firstIndex(where:{ $0.id == item.id }) {
                                        workspace.notices[i].unread = false
                                    }
                                }
                            } label: {
                                HStack {
                                    Image(systemName:item.title.contains("GPU") ? "cpu":"server.rack").foregroundStyle(.blue)
                                    VStack(alignment:.leading,spacing:5) {
                                        Text(item.title).font(.headline)
                                        Text(item.host + " · " + item.time.formatted(date:.omitted,time:.shortened))
                                            .foregroundStyle(.secondary).font(.subheadline)
                                    }
                                    Spacer()
                                    if item.unread { Circle().fill(.blue).frame(width:8,height:8).accessibilityLabel("未读") }
                                }
                            }
                        }
                    } header: { Text("\(workspace.notices.filter(\.unread).count) 条未读") }
                }
            }
            .navigationTitle("通知中心")
            .toolbar {
                ToolbarItem(placement:.cancellationAction) { Button("关闭") { dismiss() } }
                ToolbarItemGroup(placement:.topBarTrailing) {
                    Button("全部已读") { for i in workspace.notices.indices { workspace.notices[i].unread = false } }
                    Button { confirm = true } label: { Image(systemName:"trash") }.accessibilityLabel("清空通知")
                }
            }
            .confirmationDialog("清空通知后不可恢复",isPresented:$confirm,titleVisibility:.visible) {
                Button("清空通知",role:.destructive) { workspace.notices.removeAll() }
            }
        }.presentationDetents([.medium,.large]).presentationDragIndicator(.visible)
    }
}
