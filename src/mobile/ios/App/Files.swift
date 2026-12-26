import SwiftUI
import UniformTypeIdentifiers
import UIKit

struct ExportFile: Identifiable {
    let id = UUID()
    let file: URL
}

@MainActor
final class FileBrowser: ObservableObject {
    @Published var listing: FolderListing?
    @Published var error: String?
    @Published var busy = false
    @Published var name = ""
    @Published var export: ExportFile?
    private var generation = UUID()
    private var scratch: URL?
    static var cache: URL { FileManager.default.temporaryDirectory.appendingPathComponent("RemoteTransfers",isDirectory:true) }
    func reset() {
        generation = UUID()
        listing = nil
        export = nil
        cleanup()
    }
    func cleanup() {
        if let scratch { try? FileManager.default.removeItem(at:scratch) }
        scratch = nil
    }
    func load(_ remote: RemoteClient, path: String) async {
        guard !busy else { return }
        let stamp = generation
        busy = true
        error = nil
        defer { busy = false }
        do {
            let value = try await remote.list(path)
            if stamp == generation { listing = value; name = value.path }
        } catch { if !Task.isCancelled { self.error = error.localizedDescription } }
    }
    func upload(_ remote: RemoteClient, url: URL) async {
        guard !busy, let listing else { return }
        let stamp = generation
        busy = true
        error = nil
        let scoped = url.startAccessingSecurityScopedResource()
        defer { if scoped { url.stopAccessingSecurityScopedResource() } }
        do {
            let path = listing.fullPath(url.lastPathComponent)
            try await remote.transfer(upload: true, remote: path, local: url)
            busy = false
            if stamp == generation { await load(remote, path: listing.path) }
        } catch { busy = false; self.error = error.localizedDescription }
    }
    func download(_ remote: RemoteClient, entry: FolderListing.Entry) async {
        guard !busy, let listing, export == nil else { return }
        let stamp = generation
        busy = true
        error = nil
        defer { busy = false }
        let directory = Self.cache.appendingPathComponent(UUID().uuidString,isDirectory:true)
        do {
            try FileManager.default.createDirectory(at:directory,withIntermediateDirectories:true,
                attributes: [.protectionKey: FileProtectionType.complete])
            let local = directory.appendingPathComponent(entry.name)
            guard local.deletingLastPathComponent().standardizedFileURL == directory.standardizedFileURL
                else { throw ClientError("无法保存该文件名") }
            try await remote.transfer(upload:false, remote:listing.fullPath(entry.name), local:local)
            guard stamp == generation else { try? FileManager.default.removeItem(at:directory); return }
            scratch = directory
            export = ExportFile(file:local)
        } catch {
            try? FileManager.default.removeItem(at:directory)
            self.error = error.localizedDescription
        }
    }
}

private struct SavePicker: UIViewControllerRepresentable {
    let file: URL
    let finish: ()->Void
    final class Coordinator: NSObject, UIDocumentPickerDelegate {
        let finish: ()->Void
        init(_ finish:@escaping ()->Void) { self.finish = finish }
        func documentPicker(_ controller: UIDocumentPickerViewController, didPickDocumentsAt urls: [URL]) { finish() }
        func documentPickerWasCancelled(_ controller: UIDocumentPickerViewController) { finish() }
    }
    func makeCoordinator() -> Coordinator { Coordinator(finish) }
    func makeUIViewController(context:Context) -> UIDocumentPickerViewController {
        let p = UIDocumentPickerViewController(forExporting:[file],asCopy:true)
        p.delegate = context.coordinator
        return p
    }
    func updateUIViewController(_ uiViewController:UIDocumentPickerViewController,context:Context) {}
}

struct FilesView: View {
    @EnvironmentObject var workspace: Workspace
    @ObservedObject var session: HostSession
    @ObservedObject var browser: FileBrowser
    @State private var picker = false
    @State private var chosen: URL?
    private var remote: RemoteClient { session.remote }

    var body: some View {
        List {
            Section {
                HStack {
                    Button { load(".") } label: { Image(systemName:"house") }.accessibilityLabel("主目录")
                    TextField("远端目录",text:$browser.name).textInputAutocapitalization(.never)
                        .autocorrectionDisabled().onSubmit { load(browser.name) }.submitLabel(.go)
                    Button {
                        if let folder = browser.listing { load(folder.fullPath("..")) }
                    } label: { Image(systemName:"arrow.up") }.accessibilityLabel("上级目录")
                }.buttonStyle(.borderless)
                if browser.busy { ProgressView("正在处理…") }
                if let message = browser.error { Text(message).foregroundStyle(.red).font(.footnote) }
            }
            if let folder = browser.listing {
                Section {
                    ForEach(folder.items) { entry in
                        let path = folder.fullPath(entry.name)
                        HStack(spacing:12) {
                            Button {
                                if entry.directory { load(path) } else { download(entry) }
                            } label: {
                                HStack(spacing:12) {
                                    Image(systemName:entry.directory ? "folder.fill":"doc")
                                        .font(.title2).foregroundStyle(entry.directory ? Color.blue : Color.secondary)
                                    VStack(alignment:.leading,spacing:4) {
                                        Text(entry.name).foregroundStyle(.primary).lineLimit(2)
                                        Text(entry.directory ? "文件夹" : ByteCountFormatter.string(fromByteCount:Int64(clamping:entry.size), countStyle:.file))
                                            .font(.caption).foregroundStyle(.secondary)
                                    }
                                    Spacer()
                                }.contentShape(Rectangle())
                            }.buttonStyle(.plain)
                            Menu { actions(entry,path:path) } label: { Image(systemName:"ellipsis").frame(width:44,height:44) }
                                .accessibilityLabel("操作 \(entry.name)")
                        }.contextMenu { actions(entry,path:path) }
                    }
                } header: { Text(folder.truncated ? "仅显示前 \(folder.items.count) 项" : "\(folder.items.count) 项") }
            }
        }
        .disabled(browser.busy)
        .navigationTitle("远程文件")
        .toolbar {
            ToolbarItem(placement:.topBarTrailing) {
                Button { picker = true } label:{ Image(systemName:"square.and.arrow.up") }
                    .disabled(browser.busy || browser.listing == nil).accessibilityLabel("上传")
            }
        }
        .refreshable { await browser.load(remote,path:browser.listing?.path ?? ".") }
        .task { if browser.listing == nil { await browser.load(remote,path:".") } }
        .fileImporter(isPresented:$picker,allowedContentTypes:[.data]) { result in
            do { chosen = try result.get() } catch { browser.error = error.localizedDescription }
        }
        .sheet(item:$browser.export,onDismiss:{ browser.cleanup() }) { item in
            SavePicker(file:item.file) { browser.export = nil }
        }
        .onChange(of:workspace.pendingFile,initial:true) { _,url in
            if workspace.current == session.id, let url {
                chosen = url
                workspace.pendingFile = nil
            }
        }
        .confirmationDialog("上传到 \(session.host.name)？",isPresented:Binding(
            get:{ chosen != nil && browser.listing != nil && !browser.busy },set:{ if !$0 { chosen = nil } }),
            titleVisibility:.visible,presenting:chosen) { url in
            Button("上传") { Task { await browser.upload(remote,url:url) } }
            Button("取消",role:.cancel) {}
        } message: { url in Text(browser.listing?.fullPath(url.lastPathComponent) ?? "") }
        .accessibilityIdentifier("workspace.files")
    }

    @ViewBuilder private func actions(_ entry:FolderListing.Entry,path:String) -> some View {
        if entry.directory { Button("打开") { load(path) } }
        else { Button("下载到“文件”") { download(entry) } }
        Button("用于训练看板") {
            guard session.metrics.useDirectory(path) else { browser.error = "请先停止现有转发或检查日志目录"; return }
            session.pane = .training
            Task { try? await session.metrics.syncTraining(remote) }
        }
        Button("复制路径") { UIPasteboard.general.string = path }
    }
    private func load(_ path:String) { Task { await browser.load(remote,path:path) } }
    private func download(_ entry:FolderListing.Entry) { Task { await browser.download(remote,entry:entry) } }
}
