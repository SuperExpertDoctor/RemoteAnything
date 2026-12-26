import SwiftUI
import Charts

private struct PlotSpec: Hashable {
    let path: String
    let tag: String
    let revision: UInt64
    let runs: [String]
    let smoothing: Double
    let rawOverlay: Bool
}

private struct PlotLine: Identifiable {
    let key: SeriesID
    let slot: Int
    let smooth: [MetricPoint]
    let raw: [MetricPoint]
    var id: String { key.run }

    // The async boundary keeps conversion to C++ input and smoothing off
    // the main actor. Only a few hundred extrema reach Swift Charts.
    static func prepare(_ spec: PlotSpec, lines: [SeriesID: [MetricPoint]]) async -> [PlotLine] {
        let passes = spec.rawOverlay && spec.smoothing > 0 ? 2 : 1
        // Bound the total number of Swift Charts marks for a five-run comparison.
        let budget = min(180, 720 / max(1, spec.runs.count * passes))
        var plots: [PlotLine] = []
        for (index, run) in spec.runs.enumerated() {
            if Task.isCancelled { return [] }
            let key = SeriesID(run: run, tag: spec.tag)
            guard let values = lines[key], !values.isEmpty else { continue }
            let curve = MetricPoint.plot(values, smoothing: spec.smoothing, budget: budget)
            let raw = spec.rawOverlay && spec.smoothing > 0
                ? MetricPoint.plot(values, smoothing: 0, budget: budget) : []
            plots.append(PlotLine(key: key, slot: index, smooth: curve, raw: raw))
        }
        return plots
    }
}

@MainActor
struct MetricCard: View {
    @ObservedObject var model: MetricsModel
    let tag: String
    @State private var plots: [PlotLine] = []
    @State private var cursor: Double?
    @State private var details = false
    @State private var snapshot: ChartSnapshot?
    @State private var renderFailed = false

    private var spec: PlotSpec {
        let lower = tag.lowercased().split(separator: "/").last
        let unfiltered = lower == "lr" || lower == "learning_rate"
        return PlotSpec(path: model.path, tag: tag, revision: model.training.revision,
                        runs: model.selected, smoothing: unfiltered ? 0 : model.smooth,
                        rawOverlay: model.rawOverlay)
    }

    private var friendly: String {
        switch tag.lowercased() {
        case "train/loss": return "训练损失"
        case "train/lr", "lr", "learning_rate", "train/learning_rate": return "学习率"
        case "val/accuracy", "val/acc": return "验证准确率"
        case "val/loss": return "验证损失"
        default: return tag.split(separator: "/", maxSplits: 1).last.map(String.init) ?? tag
        }
    }

    private var pinned: Bool {
        if case let .metric(key) = model.pin { return key.tag == tag }
        return false
    }

    var body: some View {
        let request = spec
        return VStack(alignment: .leading, spacing: 8) {
            HStack(spacing: 8) {
                Text(friendly).font(.headline).lineLimit(2)
                if friendly != tag {
                    Text(tag).font(.caption).foregroundStyle(.secondary)
                        .lineLimit(1).truncationMode(.middle)
                        .padding(5).background(.quaternary, in: RoundedRectangle(cornerRadius: 7))
                }
                Spacer(minLength: 0)
                pinMenu
            }
            if plots.isEmpty {
                ProgressView().frame(maxWidth: .infinity, minHeight: 200)
            } else {
                LazyVGrid(columns: [GridItem(.adaptive(minimum: 126), alignment: .leading)], spacing: 7) {
                    ForEach(plots) { plot in
                        legend(plot)
                    }
                }
                MetricPlot(lines: plots, cursor: $cursor)
                    .frame(height: 175)
                    .accessibilityLabel(tag)
                HStack {
                    let step = plots.compactMap { selectedPoint($0)?.step }.max()
                    if let step {
                        Text("Step \(step)").foregroundStyle(.secondary).monospacedDigit()
                    }
                    Spacer()
                    Button(action: makeSnapshot) {
                        Image(systemName: "pencil.tip.crop.circle").font(.body).frame(width: 44, height: 44)
                    }.accessibilityLabel("标注并导出曲线")
                    Button {
                        details = true
                    } label: {
                        Label("原始记录", systemImage: "list.bullet").frame(minHeight: 44)
                    }.accessibilityIdentifier("metrics.records.\(tag)")
                }.font(.caption)
            }
        }
        .metricsCard()
        .task(id: request) {
            let next = await PlotLine.prepare(request, lines: model.training.lines)
            guard !Task.isCancelled, spec == request else { return }
            plots = next
        }
        .sheet(isPresented: $details) { statistics }
        .sheet(item: $snapshot) { ChartMarkup(original: $0.image) }
        .alert("无法生成曲线图片", isPresented: $renderFailed) { Button("好", role: .cancel) {} }
    }

    private func makeSnapshot() {
        let chart = VStack(alignment: .leading, spacing: 18) {
            Text(tag).font(.title.bold()).lineLimit(2)
            ForEach(plots) { plot in
                let point = selectedPoint(plot)
                HStack {
                    Text(plot.key.displayRun).lineLimit(1)
                    Spacer()
                    if let point { Text("Step \(point.step)    \(MetricsModel.format(point.value))") }
                }.monospacedDigit().foregroundStyle(runColor(plot.slot))
            }
            MetricPlot(lines: plots, cursor: .constant(cursor)).frame(height: 310)
            Text("RemoteAnything").font(.caption).foregroundStyle(.secondary)
        }
        .padding(30).frame(width: 860).background(.white)
        .environment(\.colorScheme, .light)
        .environment(\.dynamicTypeSize, .large)
        let renderer = ImageRenderer(content: chart)
        renderer.scale = 1
        if let image = renderer.uiImage { snapshot = ChartSnapshot(image: image) }
        else { renderFailed = true }
    }

    private var pinMenu: some View {
        Menu {
            ForEach(plots) { plot in
                Button(plot.key.displayRun) { model.choosePin(.metric(plot.key)) }
            }
        } label: {
            Image(systemName: pinned ? "pin.fill" : "pin").frame(width: 44, height: 44)
        }
        .disabled(plots.isEmpty)
        .accessibilityLabel("选择要显示在实时活动中的实验")
        .accessibilityIdentifier("metrics.pin.\(tag)")
    }

    private func selectedPoint(_ plot: PlotLine) -> MetricPoint? {
        guard let values = model.training.lines[plot.key] else { return nil }
        if let cursor { return MetricPoint.nearest(to: cursor, in: values) }
        return values.last
    }

    private func legend(_ plot: PlotLine) -> some View {
        VStack(alignment: .leading, spacing: 2) {
            HStack(spacing: 4) {
                Circle().frame(width: 7, height: 7)
                Text(plot.key.displayRun).lineLimit(1).truncationMode(.middle)
            }.font(.caption.weight(.medium))
            Text(selectedPoint(plot).map { MetricsModel.format($0.value) } ?? "—")
                .font(.title3.bold()).monospacedDigit().lineLimit(1).minimumScaleFactor(0.65)
        }.foregroundStyle(runColor(plot.slot))
    }

    private var statistics: some View {
        NavigationStack {
            List {
                ForEach(plots) { plot in
                    let points = model.training.lines[plot.key] ?? []
                    Section {
                        LabeledContent("记录数", value: "\(points.count)")
                        if let low = points.min(by: { $0.value < $1.value }) {
                            LabeledContent("最低值", value: "\(MetricsModel.format(low.value)) · Step \(low.step)")
                        }
                        if let high = points.max(by: { $0.value < $1.value }) {
                            LabeledContent("最高值", value: "\(MetricsModel.format(high.value)) · Step \(high.step)")
                        }
                    } header: {
                        Text(plot.key.displayRun).foregroundStyle(runColor(plot.slot))
                    }
                }
                Text("仅统计当前设备保留的原始采样点。").font(.footnote).foregroundStyle(.secondary)
            }
            .navigationTitle(tag).navigationBarTitleDisplayMode(.inline)
            .toolbar { Button("完成") { details = false } }
        }
        .presentationDetents([.medium, .large])
    }
}

private struct MetricPlot: View {
    let lines: [PlotLine]
    @Binding var cursor: Double?

    var body: some View {
        Chart {
            ForEach(lines) { plot in
                let color = runColor(plot.slot)
                ForEach(plot.raw) { item in
                    LineMark(x: .value("Step", Double(item.step)), y: .value("原始值", item.value),
                             series: .value("轨迹", "raw-\(plot.slot)"))
                        .foregroundStyle(color.opacity(0.22))
                        .lineStyle(StrokeStyle(lineWidth: 1))
                }
                ForEach(plot.smooth) { item in
                    LineMark(x: .value("Step", Double(item.step)), y: .value("指标", item.value),
                             series: .value("轨迹", "curve-\(plot.slot)"))
                        .foregroundStyle(color)
                        .lineStyle(StrokeStyle(lineWidth: 2, lineCap: .round, lineJoin: .round))
                }
                if let last = plot.smooth.last {
                    PointMark(x: .value("Step", Double(last.step)), y: .value("指标", last.value))
                        .symbolSize(23).foregroundStyle(color)
                }
            }
            if let cursor {
                RuleMark(x: .value("选中步数", cursor))
                    .foregroundStyle(.secondary)
                    .lineStyle(StrokeStyle(lineWidth: 1, dash: [4, 3]))
            }
        }
        .chartXSelection(value: $cursor)
        .chartLegend(.hidden)
        .chartXAxis {
            AxisMarks(values: .automatic(desiredCount: 4)) { value in
                AxisValueLabel {
                    if let x = value.as(Double.self) {
                        Text(x.formatted(.number.notation(.compactName)))
                    }
                }
            }
        }
        .chartYAxis {
            AxisMarks(position: .leading, values: .automatic(desiredCount: 4)) { value in
                AxisGridLine(stroke: StrokeStyle(lineWidth: 0.7, dash: [3, 3]))
                AxisValueLabel {
                    if let number = value.as(Double.self) {
                        Text(String(format: "%.3g", number))
                    }
                }
            }
        }
    }
}
