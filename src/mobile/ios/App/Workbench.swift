import SwiftUI
import WebKit

enum LabPage: String, Identifiable {
    case training, process, git, archive
    var id: String { rawValue }
    var title: String { self == .archive ? "本机实验库" : self == .training ? "实验中心" : self == .process ? "进程管理" : "Git Graph" }
    var guide: String { self == .archive ? "experiments" : self == .training ? "tensorboard" : self == .process ? "processes" : "git-graph" }
    var symbol: String { self == .training ? "chart.xyaxis.line" : self == .process ? "cpu" : "point.3.connected.trianglepath.dotted" }
}

struct HelpLink: View {
    let slug: String
    var body: some View {
        if let url = URL(string: "https://superexpertdoctor.github.io/RemoteAnything.github.io/" + slug + ".html") {
            Link(destination: url) { Image(systemName: "questionmark.circle") }.accessibilityLabel("本页帮助")
        }
    }
}

struct WorkbenchSheet: View {
    @EnvironmentObject var workspace: Workspace
    @Environment(\.scenePhase) private var phase
    @Environment(\.dismiss) private var dismiss
    @State private var export: ExportFile?
    @State private var scratch: URL?
    @ObservedObject var session: HostSession
    let page: LabPage

    var body: some View {
        NavigationStack {
            LocalPanel(session: session, workspace: workspace, page: page, active: phase == .active) { file in
                scratch = file.deletingLastPathComponent()
                export = ExportFile(file:file)
            }
                .navigationTitle(page.title)
                .navigationBarTitleDisplayMode(.inline)
                .toolbar {
                    ToolbarItem(placement: .cancellationAction) {
                        Button("返回") { session.lab = nil }
                    }
                    ToolbarItem(placement: .topBarTrailing) { HelpLink(slug: page.guide) }
                }
        }
        .sheet(item:$export,onDismiss:{
            if let scratch { try? FileManager.default.removeItem(at:scratch) }
            scratch = nil
        }) { item in SavePicker(file:item.file) { export = nil } }
        .onChange(of:session.lab) { _,next in if page == .archive && next == nil { dismiss() } }
        .overlay(alignment:.top) { MessageBanner() }
        .overlay { if phase == .background { Rectangle().fill(.regularMaterial).ignoresSafeArea() } }
    }
}

private struct Packet: Decodable, Sendable {
    let id: Int
    let kind, action, label, payload: String
    let elevate: Bool
    var path: String { (try? JSONDecoder().decode(PathValue.self, from: Data(payload.utf8)).path) ?? "" }
    private struct PathValue: Decodable { let path: String }
}

// The SSH worker consumes only bundled programs. Elevated actions pass the
// password once on stdin. Neither the web view nor the profile sees it.
private extension RemoteClient {
    func dispatch(_ request: Packet, scope: String, secret: String?) async throws -> (String, String?) {
        func load(_ file: String) throws -> String {
            guard let url = Bundle.main.url(forResource: file, withExtension: "py") else { throw ClientError("缺少内置脚本") }
            return try String(contentsOf: url, encoding: .utf8)
        }
        let command: String
        let isLog = request.kind == "events"
        if isLog {
            command = try MonitorScripts.command("events")
        } else {
            guard ["agent", "reader", "worktree", "related", "artifacts"].contains(request.kind) else { throw ClientError("请求无效") }
            let files = request.kind == "related" ? ["worker", "agent", "related_agent", "mobile_rpc"] : [request.kind, "mobile_rpc"]
            let script = try "__name__='ra'\n" + files.map { try load($0) }.joined(separator: "\n")
            let python = secret == nil ? "python3" : "sudo -k -S -p '' -- /usr/bin/python3"
            var args = [script, request.action, scope]
            if secret != nil { args.append(request.payload) }
            command = python + " -I -B -u -c " + args.map(MonitorScripts.quote).joined(separator: " ")
        }
        let result = try await exec(command, input: (secret ?? request.payload) + "\n")
        let bytes = try MonitorScripts.message(result, prefix: isLog ? "RA_EVENTS " : "RA_RESULT ", maximum: 9 * 1024 * 1024)
        if request.kind == "artifacts" && request.action == "part" {
            try Task.checkCancellation()
            let end = try await ExperimentFiles.shared.call("weight",payload:request.payload,part:String(decoding:bytes,as:UTF8.self))
            return (end,nil)
        }
        struct Root: Decodable { let root: String }
        let repo = request.kind == "reader" && request.action == "page" ? (try? JSONDecoder().decode(Root.self, from: bytes).root) : nil
        return (String(decoding: bytes, as: UTF8.self), repo)
    }
}

@MainActor
private struct LocalPanel: UIViewRepresentable {
    let session: HostSession
    let workspace: Workspace
    let page: LabPage
    let active: Bool
    let export: (URL) -> Void

    func makeCoordinator() -> Handler { Handler(owner: self) }
    func makeUIView(context: Context) -> WKWebView {
        let config = WKWebViewConfiguration()
        config.websiteDataStore = .nonPersistent()
        config.preferences.javaScriptCanOpenWindowsAutomatically = false
        config.allowsInlineMediaPlayback = true
        config.userContentController.add(context.coordinator, name: "Handset")
        let view = WKWebView(frame: .zero, configuration: config)
        view.allowsLinkPreview = false
        view.scrollView.keyboardDismissMode = .interactive
        view.navigationDelegate = context.coordinator
        context.coordinator.web = view
        context.coordinator.load()
        return view
    }
    func updateUIView(_ web: WKWebView, context: Context) {
        let handler = context.coordinator
        guard handler.active != active else { return }
        handler.active = active
        if !active { handler.cancelAnalysis() }
        web.evaluateJavaScript(active ? "window.RA&&RA.active(true)" : "window.RA&&RA.active(false)", completionHandler: nil)
    }
    static func dismantleUIView(_ web: WKWebView, coordinator: Handler) {
        coordinator.invalidate()
        web.configuration.userContentController.removeScriptMessageHandler(forName: "Handset")
        web.navigationDelegate = nil
        web.stopLoading()
    }

    @MainActor
    final class Handler: NSObject, WKScriptMessageHandler, WKNavigationDelegate {
        weak var web: WKWebView?
        weak var alert: UIAlertController?
        let owner: LocalPanel
        var active: Bool
        private var allowed = ""
        private var requestingAnalysis = false
        func cancelAnalysis() { if requestingAnalysis { task?.cancel() } }
        private var storageKey: String { "control-v1:"+owner.session.host.id.uuidString }
        private var task: Task<Void, Never>?
        private var pending = 0
        private var loaded = false

        init(owner: LocalPanel) { self.owner = owner; self.active = owner.active }
        private var valid: Bool {
            web != nil && owner.session.lab == owner.page && (owner.page == .archive || owner.workspace.sessions.contains { $0 === owner.session })
        }
        func invalidate() {
            task?.cancel()
            task = nil
            alert?.dismiss(animated: false)
            web = nil
            allowed = ""
        }
        func load() {
            guard let url = Bundle.main.url(forResource: "workbench", withExtension: "html"),
                  let doc = try? String(contentsOf: url, encoding: .utf8) else {
                owner.workspace.issue = "工作区资源加载失败"
                owner.session.lab = nil
                return
            }
            web?.loadHTMLString(doc, baseURL: nil)
        }
        func webView(_ webView: WKWebView, decidePolicyFor action: WKNavigationAction, decisionHandler: @escaping (WKNavigationActionPolicy) -> Void) {
            decisionHandler(!loaded && action.request.url?.absoluteString == "about:blank" ? .allow : .cancel)
        }
        func webViewWebContentProcessDidTerminate(_ webView: WKWebView) {
            guard valid else { return }
            owner.workspace.notify("工作区视图已关闭，请重新打开", host: owner.session.host)
            owner.session.lab = nil
        }
        func webView(_ webView: WKWebView, didFinish navigation: WKNavigation!) {
            guard !loaded, valid else { return }
            loaded = true
            let s = owner.session
            let path = owner.page == .training ? s.metrics.path : owner.page == .git ? s.repository : ""
            let args = ["type":owner.page.rawValue, "host":s.host.name, "path":path, "jobs":owner.page == .process ? s.watches : "[]",
                        "control":owner.page == .process ? (UserDefaults.standard.string(forKey: storageKey) ?? "{}") : "{}",
                        "source":owner.page == .training ? s.host.id.uuidString : "",
                        "inside":UserDefaults.standard.bool(forKey:"muteInside") ? "false" : "true",
                        "user":owner.page == .training ? s.host.user : "", "address":owner.page == .training ? s.host.host : "",
                        "port":owner.page == .training ? String(s.host.port) : ""]
            webView.callAsyncJavaScript("RA.start(type,host,path,jobs,control,source,inside,user,address,port)", arguments:args, in:nil, in:.page, completionHandler:nil)
            #if DEBUG && targetEnvironment(simulator)
            if s.remote.demo, owner.page == .archive, ProcessInfo.processInfo.arguments.contains("-check-evaluation") {
                verifyEvaluationDemo(in: webView)
            }
            #endif
        }
        private func reply(_ id: Int, _ value: String = "null", _ error: String = "") {
            guard valid, id == pending else { return }
            pending = 0
            requestingAnalysis = false
            web?.callAsyncJavaScript("RA.receive(token,result,problem)", arguments:["token":id,"result":value,"problem":error],
                                     in:nil, in:.page, completionHandler:nil)
        }
        func userContentController(_ controller: WKUserContentController, didReceive message: WKScriptMessage) {
            guard valid, message.frameInfo.isMainFrame, message.webView === web,
                  let text = message.body as? String, text.utf8.count <= 5_000_000,
                  let req = try? JSONDecoder().decode(Packet.self, from: Data(text.utf8)) else { return }
            let s = owner.session
            if req.kind == "report" && req.id == 0 {
                owner.workspace.notify(String(req.label.prefix(72)) + (["exit","review","ai"].contains(req.action) ? "" : "失败"), host:s.host, shown:req.action != "exit")
                return
            }
            if req.kind == "control" && req.id == 0 && owner.page == .process &&
               req.action == "save" && req.payload.utf8.count <= 400000 {
                if req.payload == "{\"version\":1}" { UserDefaults.standard.removeObject(forKey:storageKey) }
                else { UserDefaults.standard.set(req.payload, forKey:storageKey) }
                return
            }
            if req.kind == "watch" && req.id == 0 && owner.page == .process && req.payload.utf8.count <= 32768 {
                s.watches = req.payload
                return
            }
            guard pending == 0, req.id > 0 else { return }
            pending = req.id
            guard active else { reply(req.id, "null", "cancel"); return }
            if (owner.page == .training || owner.page == .archive) && req.kind == "library" && !req.elevate {
                local(req)
                return
            }
            if owner.page == .process, req.kind == "ai", !req.elevate,
               ["models","test","analyse"].contains(req.action), req.payload.utf8.count <= 20000 {
                requestingAnalysis = true
                task = Task { @MainActor [weak self] in
                    do {
                        let text = try await AnalysisClient.query(req.payload)
                        if Task.isCancelled || self?.active != true { self?.reply(req.id, "null", "cancel") }
                        else { self?.reply(req.id,text) }
                    } catch {
                        self?.reply(req.id,"null",Task.isCancelled ? "cancel" : "无法连接 AI，请检查地址、网络或证书")
                    }
                }
                return
            }
            if owner.page == .git {
                if req.kind == "access" {
                    allowed = ""
                    if req.action == "lock" { reply(req.id, "true"); return }
                    guard req.action == "unlock", req.path.hasPrefix("/"), s.repository == req.path else {
                        reply(req.id, "null", "请先打开仓库"); return
                    }
                    authorize(req)
                    return
                }
                if req.kind == "terminal" && !allowed.isEmpty && req.path == allowed {
                    s.console.text = "cd -- " + MonitorScripts.quote(allowed)
                    s.lab = nil
                    s.pane = .terminal
                    return
                }
            }
            guard (owner.page == .git && ["reader","worktree"].contains(req.kind)) ||
                    (owner.page == .process && req.kind == "agent") ||
                    (owner.page == .training && (req.kind == "events" || (req.kind == "related" && ["scan","stop"].contains(req.action)) ||
                     (req.kind == "artifacts" && ["scan","part","processes","browse","observe"].contains(req.action)))) else {
                reply(req.id, "null", "请求无效"); return
            }
            if req.elevate {
                guard req.kind == "agent", ["inspect","end"].contains(req.action), req.payload.utf8.count <= 8192 else {
                    reply(req.id, "null", "此操作无法授权"); return
                }
                authorize(req)
            } else { execute(req) }
        }
        private func local(_ req: Packet) {
            task = Task { @MainActor [weak self] in
                guard let self else { return }
                do {
                    switch req.action {
                    case "resources":
                        let rows: [[Double?]] = owner.session.metrics.history.suffix(120).map { sample in
                            let loads = sample.load.values.filter { (0...100).contains($0) }
                            let gpu = loads.isEmpty ? nil : Double(loads.reduce(0,+)) / Double(loads.count)
                            return [sample.date.timeIntervalSince1970 * 1000, sample.cpu, sample.memory, gpu, sample.usedMiB]
                        }
                        reply(req.id,String(decoding:try JSONEncoder().encode(rows),as:UTF8.self))
                    case "export":
                        let staging = FileBrowser.cache.appendingPathComponent(UUID().uuidString,isDirectory:true)
                        let file = try await ExperimentFiles.shared.export(req.payload,to:staging)
                        guard valid && active && !Task.isCancelled else {
                            try? FileManager.default.removeItem(at:staging)
                            reply(req.id,"null","cancel")
                            return
                        }
                        owner.export(file)
                        reply(req.id,"true")
                    default:
                        let output = try await ExperimentFiles.shared.call(req.action,payload:req.payload)
                        reply(req.id,output)
                    }
                } catch {
                    reply(req.id,"null","本机实验库操作失败，请检查剩余空间并重新打开")
                }
            }
        }
        private func authorize(_ req: Packet) {
            guard var root = web?.window?.rootViewController else { reply(req.id,"null","cancel"); return }
            while let next = root.presentedViewController { root = next }
            let sudo = req.elevate
            let detail = sudo ? String(req.label.prefix(1600)) : req.path + "\nGit 可能运行仓库钩子。仅在信任该仓库时允许更改。"
            let sheet = UIAlertController(title:sudo ? "本次操作需要 sudo" : "允许更改仓库？",
                                          message:owner.session.host.name + "\n" + detail, preferredStyle:.alert)
            if sudo { sheet.addTextField { field in
                field.placeholder = "当前远程用户的 sudo 密码"
                field.isSecureTextEntry = true
                field.autocorrectionType = .no
            }}
            sheet.addAction(UIAlertAction(title:"取消",style:.cancel){ [weak self] _ in self?.reply(req.id,"null","cancel") })
            sheet.addAction(UIAlertAction(title:"继续",style:.default){ [weak self, weak sheet] _ in
                guard let self, valid, active else { self?.reply(req.id,"null","cancel"); return }
                if !sudo { allowed = req.path; reply(req.id,"true"); return }
                let password = sheet?.textFields?.first?.text ?? ""
                sheet?.textFields?.first?.text = ""
                guard !password.isEmpty, password.utf8.count <= 4096, !password.contains(where: { $0.isNewline || $0 == "\0" })
                else { reply(req.id,"null","密码格式不正确"); return }
                execute(req,password:password)
            })
            alert = sheet
            root.present(sheet,animated:true)
        }
        private func execute(_ req: Packet, password: String? = nil) {
            let remote = owner.session.remote, scope = allowed
            task = Task { [weak self] in
                do {
                    let (result, root) = try await remote.dispatch(req,scope:scope,secret:password)
                    guard !Task.isCancelled, let self, valid else { return }
                    if let root { owner.session.repository = root }
                    reply(req.id,result)
                } catch {
                    self?.reply(req.id,"null",req.elevate ? "sudo 授权失败，请检查密码和权限" : String(error.localizedDescription.prefix(250)))
                }
            }
        }
    }
}
