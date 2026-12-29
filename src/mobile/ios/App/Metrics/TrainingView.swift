import SwiftUI
import Charts

private enum TrainingPanel: String, Identifiable {
    case directory, settings
    var id: String { rawValue }
}

func runColor(_ slot: Int) -> Color {
    [Color.blue, Color.metricGreen, Color.purple, Color.orange, Color.pink][slot % 5]
}

private struct TagSection: Identifiable {
    let id: String
    let tags: [String]
}

@MainActor
struct TrainingView: View {
    @ObservedObject var model: MetricsModel
    let remote: RemoteClient
    var showLab: () -> Void = {}
    @State private var external = false
    @State private var panel: TrainingPanel?
    @State private var folded = Set<String>()
    @State private var limits: [String: Int] = [:]
    @State private var filter = ""
    @State private var path = ""
    @State private var leaf = ""
    @Environment(\.dynamicTypeSize) private var textSize
    @Environment(\.horizontalSizeClass) private var width

    private var visibleKeys: [SeriesID] {
        let query = filter.trimmingCharacters(in: .whitespacesAndNewlines)
        return model.training.lines.keys.filter { key in
            model.selected.contains(key.run) && (query.isEmpty || key.tag.localizedCaseInsensitiveContains(query))
        }
    }

    private func sections(_ keys: [SeriesID]) -> [TagSection] {
        let matches = keys.filter { key in
            if !leaf.isEmpty { return key.tag == leaf }
            return path.isEmpty || key.tag.hasPrefix(path + "/")
        }
        let byGroup = Dictionary(grouping: matches) { path.isEmpty ? $0.group : path }
        return byGroup.keys.sorted().map { group in
            let tags = Set((byGroup[group] ?? []).map(\.tag))
            return TagSection(id: group, tags: tags.sorted { $0.localizedStandardCompare($1) == .orderedAscending })
        }
    }

    var body: some View {
        ScrollView {
            LazyVStack(alignment: .leading, spacing: 12) {
                if !remote.demo {
                    Button(action:showLab) {
                        HStack {
                            Label("综合看板 · 实验库与分析", systemImage:"square.grid.2x2")
                            Spacer()
                            Image(systemName:"chevron.right")
                        }
                        .frame(maxWidth:.infinity,minHeight:32)
                    }.buttonStyle(.borderedProminent)
                }
                Picker("显示方式", selection: $external) {
                    Text("标量曲线").tag(false)
                    Text("TensorBoard 链接").tag(true)
                }
                .pickerStyle(.segmented)
                directory
                if model.path.isEmpty {
                    ContentUnavailableView("添加训练日志", systemImage: "chart.xyaxis.line",
                                           description: Text("选择服务器上的日志目录，或在文件页长按目录并设为训练数据源。"))
                } else if external {
                    TensorBoardLink(model: model, remote: remote)
                } else {
                    dashboard
                }
            }
            .padding(.horizontal, 16)
            .padding(.vertical, 10)
            .frame(maxWidth: 1120)
        }
        .background(Color(uiColor: .systemGroupedBackground))
        .navigationTitle("训练看板")
        .toolbar {
            ToolbarItem(placement: .topBarTrailing) {
                Button {
                    panel = .settings
                } label: {
                    Image(systemName: "slider.horizontal.3")
                }
                .accessibilityLabel("看板设置")
                .accessibilityIdentifier("metrics.settings")
            }
        }
        .accessibilityIdentifier("metrics.training")
        .refreshable { try? await model.syncTraining(remote) }
        .sheet(item: $panel) { value in
            if value == .directory {
                LogEditor(model: model, remote: remote)
            } else {
                ChartSettings(model: model, filter: $filter)
            }
        }
        .onChange(of: model.path) { _, _ in
            filter = ""
            folded.removeAll()
            limits.removeAll()
            path = ""
            leaf = ""
            external = false
        }
        .onChange(of: model.training.revision) { _, _ in
            let tags = Set(model.training.lines.keys.map(\.tag))
            if !path.isEmpty && !tags.contains(where: { $0.hasPrefix(path + "/") }) { path = "" }
            if !tags.contains(leaf) { leaf = "" }
            let groups = Set(model.training.lines.keys.map(\.group)).union([path])
            folded.formIntersection(groups)
            limits = limits.filter { groups.contains($0.key) }
        }
    }

    private var directory: some View {
        let parts = model.path.split(separator: "/")
        let title = String(parts.dropLast().last ?? parts.last ?? "/")
        return Button {
            panel = .directory
        } label: {
            HStack(spacing: 10) {
                Image(systemName: "folder").font(.title3).foregroundStyle(.blue)
                    .frame(width: 40, height: 40)
                    .background(.blue.opacity(0.10), in: RoundedRectangle(cornerRadius: 12))
                VStack(alignment: .leading, spacing: 3) {
                    Text(model.path.isEmpty ? "添加日志目录" : title)
                        .font(.headline).lineLimit(1).truncationMode(.middle)
                    if !model.path.isEmpty {
                        Text(model.path).font(.caption).foregroundStyle(.secondary)
                            .lineLimit(2).truncationMode(.middle)
                    }
                }
                Spacer()
                if !model.path.isEmpty {
                    if model.syncing {
                        ProgressView()
                    } else {
                        Text(model.readError == nil ? model.training.status : "同步失败")
                            .font(.caption.weight(.medium))
                            .foregroundStyle(model.readError == nil ? Color.metricGreen : Color.orange)
                            .multilineTextAlignment(.trailing)
                    }
                }
                Image(systemName: "chevron.right").font(.caption).foregroundStyle(.secondary)
            }
            .frame(minHeight: 50)
            .contentShape(Rectangle())
        }
        .buttonStyle(.plain)
        .accessibilityIdentifier("metrics.logs")
    }

    @ViewBuilder
    private var dashboard: some View {
        if let issue = model.readError {
            Label(issue, systemImage: "exclamationmark.triangle")
                .foregroundStyle(.orange).font(.subheadline)
        }
        if !model.runs.isEmpty {
            runPicker
            if !filter.isEmpty {
                Button {
                    filter = ""
                } label: {
                    Label("清除筛选　\(filter)", systemImage: "xmark.circle").font(.subheadline)
                }
            }
            let keys = visibleKeys
            tagPicker(TagLevel(tags: Set(keys.map(\.tag)), path: path))
            let visible = sections(keys)
            if visible.isEmpty {
                ContentUnavailableView("没有匹配的指标", systemImage: "magnifyingglass")
            }
            ForEach(visible) { section in
                groupHeader(section)
                if !folded.contains(section.id) {
                    let count = limits[section.id] ?? 4
                    let columns: [GridItem] = section.tags.count > 1 && width == .regular && !textSize.isAccessibilitySize
                        ? [GridItem(.adaptive(minimum: 340), spacing: 12)]
                        : [GridItem(.flexible())]
                    LazyVGrid(columns: columns, spacing: 12) {
                        ForEach(Array(section.tags.prefix(count)), id: \.self) { tag in
                            MetricCard(model: model, tag: tag)
                        }
                    }
                    if section.tags.count > count {
                        Button("再显示 \(min(4, section.tags.count - count)) 个指标") {
                            limits[section.id] = count + 4
                        }.frame(maxWidth: .infinity, minHeight: 44)
                    }
                }
            }
        } else if model.readError == nil && !model.syncing {
            ContentUnavailableView("等待训练数据", systemImage: "chart.xyaxis.line",
                                   description: Text("请检查目录下是否有包含标量的 tfevents 文件。下拉可立即同步。"))
        }
    }

    private func chooseBranch(_ branch: String, tag: String = "") {
        path = branch
        leaf = tag
        limits.removeAll()
        folded.removeAll()
    }

    @ViewBuilder
    private func tagPicker(_ level: TagLevel) -> some View {
        if !level.branches.isEmpty || level.leaves.count > 1 || !path.isEmpty || !leaf.isEmpty {
            VStack(alignment: .leading, spacing: 4) {
                if !path.isEmpty {
                    HStack {
                        Button { chooseBranch(level.parent) } label: {
                            Label("上一级", systemImage: "chevron.left").frame(minHeight: 44)
                        }
                        Text(path).font(.subheadline.bold()).lineLimit(1).truncationMode(.middle)
                    }
                }
                ScrollView(.horizontal) {
                    LazyHStack(spacing: 8) {
                        Button(path.isEmpty ? "全部指标" : "全部子项") { chooseBranch(path) }
                            .buttonStyle(.borderedProminent).tint(leaf.isEmpty ? Color.accentColor : Color.secondary)
                        ForEach(level.branches.keys.sorted(), id: \.self) { name in
                            Button {
                                chooseBranch(level.prefix + name)
                            } label: {
                                HStack(spacing: 6) {
                                    Text(name)
                                    Text("\(level.branches[name] ?? 0)").monospacedDigit()
                                    Image(systemName: "chevron.right").font(.caption)
                                }.lineLimit(1).frame(maxWidth: 260)
                            }.buttonStyle(.bordered)
                        }
                        ForEach(level.leaves, id: \.self) { name in
                            Button(name) { chooseBranch(path, tag: level.prefix + name) }
                                .buttonStyle(.bordered)
                                .tint(leaf == level.prefix + name ? Color.accentColor : Color.secondary)
                        }
                    }.frame(minHeight: 44)
                }
                .scrollIndicators(.hidden)
                .id(level.path)
            }
            .font(.subheadline)
        }
    }

    private var runPicker: some View {
        VStack(alignment: .leading, spacing: 4) {
            ScrollView(.horizontal) {
                HStack(spacing: 8) {
                    ForEach(model.runs, id: \.self) { run in
                        runButton(run)
                    }
                }
            }.scrollIndicators(.hidden)
            if model.selected.count == 5 {
                Text("最多同时对比 5 个实验，请先取消一个再切换。").font(.caption).foregroundStyle(.secondary)
            } else {
                Text("点名称看全部指标，勾选可叠加曲线。").font(.caption).foregroundStyle(.secondary)
            }
        }
    }

    private func runButton(_ run: String) -> some View {
        let index = model.selected.firstIndex(of: run)
        let active = index != nil
        let color = index.map(runColor) ?? Color.secondary
        return HStack(spacing:0) {
            Button {
                model.toggleRun(run)
                if sections(visibleKeys).isEmpty { chooseBranch("") }
            } label: {
                Image(systemName:active ? "checkmark.square.fill" : "square")
                    .foregroundStyle(color).frame(width:40,height:44)
            }
            .accessibilityLabel("叠加 "+run)
            .accessibilityAddTraits(active ? .isSelected : [])
            .disabled(active ? model.selected.count == 1 : model.selected.count >= 5)
            Button {
                model.selected = [run]
                filter = ""
                chooseBranch("")
            } label: {
                Text(run == "." ? "根目录" : run)
                    .lineLimit(1).truncationMode(.middle).frame(maxWidth: 220)
                    .padding(.trailing,13)
                    .frame(minHeight:44)
                    .contentShape(Rectangle())
            }
            .accessibilityLabel("查看 "+run+" 的全部指标")
        }
        .font(.subheadline.weight(.medium))
        .foregroundStyle(active ? color : .primary)
        .background(active ? color.opacity(0.09) : Color(uiColor: .secondarySystemGroupedBackground), in: Capsule())
        .overlay(Capsule().strokeBorder(active ? color.opacity(0.4) : Color.clear))
        .buttonStyle(.plain)
    }

    private func groupHeader(_ section: TagSection) -> some View {
        let closed = folded.contains(section.id)
        return Button {
            if closed { folded.remove(section.id) } else { folded.insert(section.id) }
        } label: {
            HStack {
                Image(systemName: closed ? "chevron.right" : "chevron.down")
                    .font(.caption.bold()).frame(width: 14)
                Text(section.id.isEmpty ? "未分组" : section.id).font(.headline).lineLimit(1)
                Text("\(section.tags.count) 个指标").font(.caption).foregroundStyle(.secondary)
                Spacer()
                Text("平滑 \(model.smooth, specifier: "%.2f")").font(.caption).foregroundStyle(.secondary)
            }
            .frame(minHeight: 44)
            .contentShape(Rectangle())
        }
        .buttonStyle(.plain)
        .accessibilityValue(closed ? "已收起" : "已展开")
        .accessibilityIdentifier("metrics.group.\(section.id)")
    }
}

@MainActor
private struct LogEditor: View {
    @ObservedObject var model: MetricsModel
    let remote: RemoteClient
    @Environment(\.dismiss) private var dismiss
    @State private var path = ""
    @State private var recursive = true
    @State private var invalid = false

    var body: some View {
        NavigationStack {
            Form {
                Section("远端目录或事件文件") {
                    TextField("/data/project/tf-logs", text: $path, axis: .vertical)
                        .autocorrectionDisabled().textInputAutocapitalization(.never)
                        .accessibilityIdentifier("metrics.path")
                    Toggle("包含子目录", isOn: $recursive)
                }
                if model.endpoint != nil || model.boardBusy {
                    Text("更换目录前请先停止当前 TensorBoard 转发。").foregroundStyle(.orange)
                } else if invalid {
                    Text("请检查路径，最长 4096 字节。").foregroundStyle(.red)
                } else {
                    Text("内置看板只读取标量。要启动原版 TensorBoard，请选择日志目录。")
                        .foregroundStyle(.secondary)
                }
            }
            .navigationTitle("训练日志").navigationBarTitleDisplayMode(.inline)
            .onAppear { path = model.path; recursive = model.recursive }
            .toolbar {
                ToolbarItem(placement: .cancellationAction) { Button("取消") { dismiss() } }
                ToolbarItem(placement: .confirmationAction) {
                    Button("开始同步") {
                        guard model.useDirectory(path, recursive: recursive) else { invalid = true; return }
                        dismiss()
                        Task { try? await model.syncTraining(remote) }
                    }
                    .disabled(model.endpoint != nil || model.boardBusy || path.isEmpty)
                }
            }
        }
        .presentationDetents([.medium, .large])
    }
}

@MainActor
private struct ChartSettings: View {
    @ObservedObject var model: MetricsModel
    @Binding var filter: String
    @Environment(\.dismiss) private var dismiss
    @State private var smoothing = 0.65

    var body: some View {
        NavigationStack {
            Form {
                Section("显示指标") {
                    TextField("按 Tag 筛选", text: $filter)
                        .autocorrectionDisabled().textInputAutocapitalization(.never)
                    Toggle("叠加原始曲线", isOn: $model.rawOverlay)
                    HStack {
                        Text("指数平滑")
                        Spacer()
                        Text(smoothing, format: .number.precision(.fractionLength(2))).monospacedDigit()
                    }
                    Slider(value: $smoothing, in: 0...0.99, step: 0.01)
                        .accessibilityLabel("指数平滑")
                }
                Section("读取状态") {
                    if let last = model.lastSync {
                        LabeledContent("最近同步") { Text(last, style: .time) }
                    }
                    LabeledContent("指标序列", value: "\(model.training.lines.count)")
                    Text("每个连接最多保留 128 条序列和 8 万个点。记录统计使用保留的原始值。")
                        .font(.footnote).foregroundStyle(.secondary)
                }
            }
            .navigationTitle("看板设置").navigationBarTitleDisplayMode(.inline)
            .onAppear { smoothing = model.smooth }
            .onDisappear { model.smooth = smoothing }
            .toolbar { Button("完成") { dismiss() } }
        }
    }
}
