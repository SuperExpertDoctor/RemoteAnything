import SwiftUI

@MainActor
final class ConsoleBuffer: ObservableObject {
    @Published var output = ""
    @Published var error: String?
    @Published var text = ""
    private var generation = UUID()
    private var pending = ""
    private var active = false
    func trim(to limit: Int = 16_384) {
        guard output.utf8.count > limit else { return }
        // A suffix can start inside a multi-byte character. Drop just that fragment.
        let tail = output.utf8.suffix(limit).drop(while: { ($0 & 0xc0) == 0x80 })
        output = String(decoding: tail, as: UTF8.self)
    }
    func clear() {
        output = ""
        text = ""
        pending = ""
        generation = UUID()
    }
    func send(_ input: String) {
        guard active && error == nil else { return }
        guard pending.utf8.count + input.utf8.count <= 16384 else { error = "待发送内容过长"; return }
        pending += input
    }
    func loop(_ remote: RemoteClient) async {
        while active && !Task.isCancelled { try? await Task.sleep(for: .milliseconds(160)) }
        guard !Task.isCancelled else { return }
        active = true
        defer { active = false; pending = "" }
        error = nil
        while !Task.isCancelled {
            let batch = pending
            pending = ""
            let stamp = generation
            do {
                let s = try await remote.terminal(batch)
                if !s.isEmpty && stamp == generation {
                    let clean = s.replacingOccurrences(of: "\r\n", with:"\n")
                        .replacingOccurrences(of: "\u{1B}\\[[0-?]*[ -/]*[@-~]", with:"", options: .regularExpression)
                    output += clean
                    if output.utf8.count > 65536 {
                        trim(to: 57_344)
                    }
                }
                try await Task.sleep(for: .milliseconds(s.isEmpty ? 220 : 90))
            } catch {
                if !Task.isCancelled { self.error = error.localizedDescription }
                return
            }
        }
    }
}

struct TerminalView: View {
    @ObservedObject var session: HostSession
    @ObservedObject var log: ConsoleBuffer
    @Environment(\.scenePhase) var phase
    @State private var retry = 0
    @State private var follow = true
    @FocusState private var typing: Bool
    private let dark = Color(red: 0.037, green: 0.076, blue: 0.13)
    private let keys = ["Esc","Tab","Ctrl+C","←","↑","↓","→"]
    private let codes = ["\u{1b}", "\t", "\u{3}", "\u{1b}[D", "\u{1b}[A", "\u{1b}[B", "\u{1b}[C"]

    private var running: Bool { phase == .active && session.pane == .terminal }
    var body: some View {
        VStack(spacing: 6) {
            ScrollViewReader { proxy in
                ScrollView {
                    Text(log.output).font(.system(.footnote, design: .monospaced))
                        .lineSpacing(3).foregroundStyle(Color(red: 0.80, green: 0.94, blue: 0.93)).textSelection(.enabled)
                        .frame(maxWidth: .infinity, alignment: .leading)
                        .padding(.horizontal, 12).padding(.top, 6)
                    Color.clear.frame(height:1).id("end")
                }
                .simultaneousGesture(DragGesture(minimumDistance:20).onChanged { _ in follow = false })
                .onChange(of: log.output) { _,_ in if follow { proxy.scrollTo("end", anchor: .bottom) } }
                .onAppear { proxy.scrollTo("end", anchor: .bottom) }
                .overlay(alignment: .bottomTrailing) {
                    if !follow { Button("最新 ↓") { follow = true; proxy.scrollTo("end", anchor:.bottom) }.buttonStyle(.borderedProminent).padding(5) }
                }
            }
            if let error = log.error {
                HStack { Text(error).font(.caption); Button("重新打开") { retry += 1 } }.foregroundStyle(.orange)
            }
            VStack(spacing: 3) {
                if !typing {
                    ScrollView(.horizontal,showsIndicators:false) {
                        HStack(spacing: 6) {
                            ForEach(["pwd","ls -lh","nvidia-smi","conda env list"],id:\.self) { cmd in
                                key(cmd) { log.send(cmd + "\r"); follow = true }
                            }
                        }
                    }
                }
                ViewThatFits(in:.horizontal) {
                    controls
                    ScrollView(.horizontal,showsIndicators:false) { controls }
                }
                HStack {
                    Text("$").foregroundStyle(.mint).bold()
                    TextField("输入命令", text:$log.text).focused($typing)
                        .textInputAutocapitalization(.never).autocorrectionDisabled().submitLabel(.send)
                        .onSubmit(submit)
                    Button(action: submit) {
                        Image(systemName:"arrow.up.circle.fill").font(.system(size:35)).foregroundStyle(.white, .blue)
                            .frame(width:44,height:44)
                    }.accessibilityLabel("发送命令")
                }
                .padding(.leading,13).padding(.trailing,2).background(.white.opacity(0.1),in:Capsule())
            }.padding(.horizontal,10).padding(.bottom,6)
        }
        .background(dark).foregroundStyle(.white)
        .environment(\.colorScheme,.dark)
        .navigationTitle("终端").navigationBarTitleDisplayMode(.inline)
        .toolbarBackground(dark, for: .navigationBar, .tabBar)
        .toolbarBackground(.visible, for: .navigationBar, .tabBar)
        .toolbarColorScheme(.dark, for: .navigationBar, .tabBar)
        .tint(.mint)
        .toolbar {
            ToolbarItem(placement:.topBarTrailing) {
                Button("清屏") { log.clear() }
            }
        }
        .task(id: "\(running)-\(retry)") { if running { await log.loop(session.remote) } }
        .accessibilityIdentifier("workspace.terminal")
    }
    private var controls: some View {
        HStack(spacing: 4) {
            ForEach(keys.indices,id:\.self) { k in key(keys[k]) { log.send(codes[k]); follow = true } }
        }
    }
    private func key(_ title:String, action:@escaping ()->Void) -> some View {
        Button(action:action) {
            Text(title).font(.system(.caption,design:.monospaced)).lineLimit(1).fixedSize()
                .padding(.horizontal,6).frame(minWidth:44,maxWidth:.infinity,minHeight:36)
                .background(.white.opacity(0.10),in:RoundedRectangle(cornerRadius:10)).frame(minHeight:44)
        }.buttonStyle(.plain)
    }
    private func submit() {
        guard log.text.utf8.count < 16384 else { log.error = "请分段发送命令"; return }
        log.send(log.text + "\r")
        log.text = ""
        follow = true
    }
}
