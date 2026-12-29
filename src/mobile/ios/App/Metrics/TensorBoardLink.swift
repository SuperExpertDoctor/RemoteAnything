import SwiftUI
import SafariServices

@MainActor
struct TensorBoardLink: View {
    @ObservedObject var model: MetricsModel
    let remote: RemoteClient
    @AppStorage("relatedPopup") private var ask = false
    @State private var choose = false
    @State private var open = false
    @State private var demoNotice = false
    @FocusState private var focused: Bool

    var body: some View {
        VStack(alignment: .leading, spacing: 14) {
            HStack {
                Label("TensorBoard", systemImage: "globe").font(.headline)
                Spacer()
                if model.boardBusy {
                    ProgressView()
                } else if model.endpoint != nil {
                    Text(remote.demo ? "演示" : "转发中").font(.caption).foregroundStyle(Color.metricGreen)
                }
            }
            if let endpoint = model.endpoint, let url = endpoint.url {
                link(endpoint, url: url)
            } else {
                setup
            }
            if let issue = model.boardIssue {
                Label(issue, systemImage: "exclamationmark.triangle")
                    .font(.subheadline).foregroundStyle(.orange)
            }
        }
        .metricsCard()
        .accessibilityIdentifier("metrics.ports")
        Text(remote.demo ? "演示模式仅展示本机链接，不会启动服务。" :
                "转发只绑定本机回环地址。请在前台浏览，其他应用也可能访问此端口，使用结束后请停止转发。")
            .foregroundStyle(.secondary).font(.footnote)
    }

    private var setup: some View {
        VStack(alignment: .leading, spacing: 12) {
            Picker("启动方式", selection: $model.options.persistent) {
                Text("SSH 直连").tag(false)
                Text("tmux 常驻").tag(true)
            }
            .pickerStyle(.segmented)
            .accessibilityIdentifier("metrics.runtime")
            Text(model.options.persistent ? "断开后远端继续运行。用同一设备和目录重新连接，点停止结束服务。" : "服务随 SSH 连接结束，无需安装 tmux。")
                .foregroundStyle(.secondary).font(.footnote)
            Toggle("启动时弹出关联进程窗口", isOn: $ask).font(.subheadline)
            Text("Conda 环境").font(.subheadline.weight(.medium))
            TextField("可选，留空使用 PATH", text: $model.options.conda)
            if !model.options.conda.isEmpty {
                TextField("Conda 可执行文件路径（自动查找）", text: $model.options.executable)
            }
            HStack {
                port("远端端口", value: $model.options.remotePort)
                port("本地端口", value: $model.options.localPort)
            }
            if !model.choices.isEmpty {
                Text("请选择同目录服务。停止转发会保留已有服务。").font(.footnote).foregroundStyle(.secondary)
                ForEach(model.choices) { choice in
                    Button(candidateName(choice)) { Task { await model.start(remote, picked: choice) } }
                        .disabled(choice.port == 0)
                }
            }
            Button {
                focused = false
                Task {
                    await model.start(remote)
                    choose = ask && !model.choices.isEmpty
                }
            } label: {
                Label(model.boardBusy ? "正在处理" : "启动并转发", systemImage: "play")
                    .frame(maxWidth: .infinity, minHeight: 34)
            }
            .buttonStyle(.borderedProminent)
            .accessibilityIdentifier("metrics.startBoard")
            .confirmationDialog("关联进程", isPresented: $choose, titleVisibility: .visible) {
                ForEach(model.choices.filter { $0.port > 0 }) { choice in
                    Button(candidateName(choice)) { Task { await model.start(remote, picked: choice) } }
                }
                Button("取消", role: .cancel) {}
            }
        }
        .textFieldStyle(.roundedBorder)
        .textInputAutocapitalization(.never)
        .autocorrectionDisabled()
        .focused($focused)
        .disabled(model.boardBusy)
    }

    private func candidateName(_ c: BoardCandidate) -> String {
        c.port > 0 ? "PID \(c.pid) · 端口 \(c.port)   复用" : "PID \(c.pid) · 未确认监听"
    }

    private func port(_ label: String, value: Binding<String>) -> some View {
        VStack(alignment: .leading, spacing: 6) {
            Text(label).font(.subheadline.weight(.medium))
            TextField("自动", text: value)
                .keyboardType(.numberPad)
                .accessibilityLabel(label)
        }
    }

    private func link(_ endpoint: BoardEndpoint, url: URL) -> some View {
        VStack(spacing: 12) {
            Text(url.absoluteString)
                .font(.system(.subheadline, design: .monospaced).weight(.semibold))
                .foregroundStyle(.blue)
                .textSelection(.enabled)
                .padding(.vertical, 14).padding(.horizontal, 6)
                .frame(maxWidth: .infinity)
                .background(.blue.opacity(0.08), in: RoundedRectangle(cornerRadius: 12))
            LabeledContent("启动方式", value: endpoint.forward ? "仅转发" : (model.options.persistent ? "tmux 常驻" : "SSH 直连"))
            LabeledContent("远端端口", value: String(endpoint.remote))
            LabeledContent("本地端口", value: String(endpoint.local))
            LabeledContent("Conda 环境", value: model.options.conda.isEmpty ? "PATH" : model.options.conda)
            Button {
                if remote.demo { demoNotice = true } else { open = true }
            } label: {
                Label("在浏览器中打开", systemImage: "safari").frame(maxWidth: .infinity, minHeight: 34)
            }.buttonStyle(.borderedProminent)
            Button(role: .destructive) {
                Task { await model.stop(remote) }
            } label: {
                Label(endpoint.forward ? "停止转发" : "停止服务与转发", systemImage: "stop").frame(maxWidth: .infinity, minHeight: 44)
            }
            .accessibilityIdentifier("metrics.stopBoard")
        }
        .disabled(model.boardBusy)
        .sheet(isPresented: $open) { BoardBrowser(url: url).ignoresSafeArea() }
        .alert("演示模式", isPresented: $demoNotice) {
            Button("好") {}
        } message: {
            Text("连接真实服务器并启动服务后，可在 Safari 浏览器中查看完整的 TensorBoard 页面。")
        }
    }
}

private struct BoardBrowser: UIViewControllerRepresentable {
    let url: URL
    func makeUIViewController(context: Context) -> SFSafariViewController {
        SFSafariViewController(url: url)
    }
    func updateUIViewController(_ uiViewController: SFSafariViewController, context: Context) {}
}
