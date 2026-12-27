import SwiftUI

extension Color {
    // Keep small legends legible on white cards and separate them from blue.
    static let metricGreen = Color(uiColor: UIColor { traits in
        traits.userInterfaceStyle == .dark
            ? UIColor(red: 0.25, green: 0.87, blue: 0.70, alpha: 1)
            : UIColor(red: 0.00, green: 0.43, blue: 0.34, alpha: 1)
    })
}

extension View {
    func metricsCard() -> some View {
        padding(15)
            .background(Color(uiColor: .secondarySystemGroupedBackground),
                        in: RoundedRectangle(cornerRadius: 20, style: .continuous))
    }
}

// Keep the overview light, including when the selected interval contains
// hundreds of readings. Gaps in the sampling history deliberately break paths.
private struct Sparkline: View {
    let samples: [Double?]
    let color: Color
    var range: ClosedRange<Double>?

    var body: some View {
        Canvas { context, size in
            let values = samples.compactMap { $0 }.filter(\.isFinite)
            guard let first = values.min(), let last = values.max() else { return }
            let low = range?.lowerBound ?? first
            let high = range?.upperBound ?? last
            let span = high - low
            let width = size.width - 6
            let height = size.height - 6
            var line = Path()
            var start: CGPoint?
            var end: CGPoint?
            func draw(_ context: inout GraphicsContext) {
                guard let start, let end else { return }
                var fill = line
                fill.addLine(to: CGPoint(x: end.x, y: size.height))
                fill.addLine(to: CGPoint(x: start.x, y: size.height))
                fill.closeSubpath()
                let ramp = Gradient(colors: [color.opacity(0.20), color.opacity(0.01)])
                context.fill(fill, with: .linearGradient(ramp, startPoint: .zero,
                                                        endPoint: CGPoint(x: 0, y: size.height)))
                context.stroke(line, with: .color(color), style: StrokeStyle(lineWidth: 1.8, lineJoin: .round))
            }
            for (index, value) in samples.enumerated() {
                guard let value, value.isFinite else {
                    draw(&context)
                    start = nil
                    end = nil
                    line = Path()
                    continue
                }
                let fraction = span > 0 ? min(1, max(0, (value - low) / span)) : 0.5
                let x = width * CGFloat(index) / CGFloat(max(samples.count - 1, 1)) + 3
                let point = CGPoint(x: x, y: 3 + height * CGFloat(1 - fraction))
                if start == nil { line.move(to: point); start = point } else { line.addLine(to: point) }
                end = point
            }
            draw(&context)
            if let point = end {
                let dot = CGRect(x: point.x - 2.8, y: point.y - 2.8, width: 5.6, height: 5.6)
                context.fill(Path(ellipseIn: dot), with: .color(color))
            }
        }
        .accessibilityHidden(true)
    }
}

@MainActor
struct ResourceView: View {
    @ObservedObject var model: MetricsModel
    let remote: RemoteClient
    let samplingFailed: Bool
    @State private var showIdle = false
    @Environment(\.dynamicTypeSize) private var textSize

    private var series: [ResourceSample] {
        guard let now = model.history.last?.date else { return [] }
        let first = now.addingTimeInterval(-Double(model.minutes) * 60)
        return model.history.filter { $0.date >= first }
    }

    var body: some View {
        ScrollView {
            if let machine = model.current, let latest = model.history.last {
                let recent = series
                VStack(spacing: 12) {
                    interval(latest)
                    if let card = model.gpu {
                        gpu(machine, card: card, samples: recent)
                    } else {
                        Label("未检测到可读取的 NVIDIA GPU", systemImage: "cpu")
                            .font(.subheadline).foregroundStyle(.secondary)
                            .frame(maxWidth: .infinity, alignment: .leading).metricsCard()
                    }
                    adaptivePair {
                        reading("CPU", icon: "cpu", value: percent(latest.cpu),
                                points: recent.map(\.cpu), color: .metricGreen, range: 0...100)
                        reading("内存", icon: "memorychip",
                                value: "\(decimal(latest.memory)) / \(decimal(machine.memory[1] / 1_048_576)) GiB",
                                points: recent.map(\.memory), color: .purple)
                    }
                    networkCard(latest, recent: recent)
                    if !machine.disks.isEmpty { storage(machine.disks) }
                }
                .padding(.horizontal, 16).padding(.bottom)
                .frame(maxWidth: 1050)
                .monospacedDigit()
            } else {
                VStack(spacing: 24) {
                    networkCard(nil, recent: [])
                    ProgressView("正在读取服务器资源")
                }.padding(.horizontal, 16).padding(.top, 12)
            }
        }
        .background(Color(uiColor: .systemGroupedBackground))
        .navigationTitle("资源监视")
        .accessibilityIdentifier("metrics.resource")
        .sensoryFeedback(.selection, trigger: model.chosenGPU) { old, new in !old.isEmpty && !new.isEmpty }
        .sheet(isPresented: $showIdle) { IdleRules(model: model) }
    }

    private func adaptivePair<Content: View>(@ViewBuilder content: () -> Content) -> some View {
        let layout = textSize.isAccessibilitySize
            ? AnyLayout(VStackLayout(alignment: .leading, spacing: 12))
            : AnyLayout(HStackLayout(alignment: .top, spacing: 12))
        return layout { content() }
    }

    private func interval(_ latest: ResourceSample) -> some View {
        HStack {
            Text(latest.date, style: .time)
                .foregroundStyle(.secondary)
            Spacer()
            Menu {
                Picker("显示范围", selection: $model.minutes) {
                    ForEach([1, 5, 15, 30], id: \.self) { Text("近 \($0) 分钟").tag($0) }
                }
            } label: {
                Label("近 \(model.minutes) 分钟", systemImage: "clock")
                    .frame(minHeight: 44)
            }
        }.font(.subheadline)
    }

    private func gpu(_ machine: ProbeReading, card: GPUReading, samples: [ResourceSample]) -> some View {
        let available = machine.gpu.filter(model.isIdle).count
        let pinned = model.pin == .gpu(card.id)
        return VStack(alignment: .leading, spacing: 8) {
            HStack {
                Text("GPU").font(.title3.bold())
                Spacer()
                Text("共 \(machine.gpu.count) 张").font(.subheadline)
                Button {
                    showIdle = true
                } label: {
                    Label("空闲 \(available) 张", systemImage: "slider.horizontal.3")
                        .font(.subheadline.weight(.medium)).foregroundStyle(Color.metricGreen)
                        .frame(minHeight: 44)
                }.accessibilityIdentifier("metrics.gpu.threshold")
            }
            if machine.gpu.count <= 8 {
                ViewThatFits(in: .horizontal) {
                    HStack(spacing: 4) {
                        ForEach(machine.gpu) { item in
                            gpuButton(item, selected: card.id == item.id)
                        }
                    }
                    LazyVGrid(columns: Array(repeating: GridItem(.flexible(), spacing: 6), count: 4), spacing: 6) {
                        ForEach(machine.gpu) { item in
                            gpuButton(item, selected: card.id == item.id)
                        }
                    }
                }
            } else {
                ScrollView(.horizontal) {
                    LazyHStack(spacing: 5) {
                        ForEach(machine.gpu) { item in
                            gpuButton(item, selected: card.id == item.id)
                        }
                    }
                }.scrollIndicators(.hidden)
            }
            HStack {
                Text("GPU \(card.id)").font(.headline)
                Text(card.name).lineLimit(2).font(.caption).foregroundStyle(.secondary)
                Spacer()
                Button {
                    model.choosePin(.gpu(card.id))
                } label: {
                    Image(systemName: pinned ? "pin.fill" : "pin").frame(width: 44, height: 44)
                }
                .disabled(card.load < 0)
                .accessibilityLabel("在实时活动中查看 GPU \(card.id)")
            }
            let history = samples.map { sample -> Double? in
                guard let load = sample.load[card.id], load >= 0 else { return nil }
                return Double(load)
            }
            HStack(spacing: 12) {
                VStack(alignment: .leading, spacing: 2) {
                    Text(card.load >= 0 ? "\(card.load)%" : "—").font(.title.bold())
                    Text("利用率").font(.caption).foregroundStyle(.secondary)
                }
                Sparkline(samples: history, color: .blue, range: 0...100).frame(height: 54)
            }
            if card.total > 0, card.used >= 0 {
                let used = decimal(Double(card.used) / 1024)
                let capacity = decimal(Double(card.total) / 1024)
                LabeledContent("显存占用", value: "\(used) / \(capacity) GiB").font(.subheadline)
                ProgressView(value: min(1.0, Double(card.used) / Double(card.total)))
            } else {
                Text("显存暂不可读").foregroundStyle(.secondary).font(.caption)
            }
        }.metricsCard()
    }

    private func gpuButton(_ item: GPUReading, selected: Bool) -> some View {
        let idle = model.isIdle(item)
        let tint: Color = idle ? .metricGreen : .secondary
        return Button {
            model.chosenGPU = item.id
        } label: {
            VStack(spacing: 3) {
                Text(item.id).font(.subheadline.bold())
                Circle().fill(idle ? (selected ? Color.white : Color.metricGreen) : Color.clear)
                    .frame(width: 4, height: 4)
            }
            .foregroundStyle(selected ? Color.white : idle ? Color.metricGreen : Color.primary)
            .frame(minWidth: 44, maxWidth: 88, minHeight: 44)
            .background(selected ? Color.blue : tint.opacity(0.11), in: RoundedRectangle(cornerRadius: 12))
        }
        .accessibilityLabel("GPU \(item.id) \(idle ? "空闲" : "未空闲")")
        .accessibilityAddTraits(selected ? .isSelected : [])
        .accessibilityIdentifier("metrics.gpu.\(item.id)")
    }

    private func percent(_ value: Double?) -> String {
        value.map { decimal($0) + "%" } ?? "—"
    }

    private func decimal(_ number: Double) -> String {
        number.formatted(.number.precision(.fractionLength(0...1)))
    }

    private func reading(_ title: String, icon: String, value: String, points: [Double?],
                         color: Color, range: ClosedRange<Double>? = nil) -> some View {
        VStack(alignment: .leading, spacing: 8) {
            Label(title, systemImage: icon).font(.subheadline.weight(.semibold))
            Text(value).font(.title3.bold()).minimumScaleFactor(0.72).lineLimit(2)
            Sparkline(samples: points, color: color, range: range).frame(height: 46)
        }
        .frame(maxWidth: .infinity, alignment: .leading)
        .metricsCard()
    }

    private func networkCard(_ latest: ResourceSample?, recent: [ResourceSample]) -> some View {
        // A single deadline per snapshot, without a polling timer or another SSH request.
        let time = latest?.date ?? .distantPast
        let schedule = [time, time.addingTimeInterval(NetworkSampleStatus.timeout)]
        return TimelineView(.explicit(schedule)) { tick in
            let state = NetworkSampleStatus.resolve(last: latest?.date, now: max(tick.date, Date()),
                                                    failed: samplingFailed, demo: remote.demo)
            VStack(alignment: .leading, spacing: 10) {
                HStack(spacing: 6) {
                    Image(systemName: "network").foregroundStyle(.blue)
                    Text("网络").font(.headline)
                    if state == .online && !textSize.isAccessibilitySize {
                        Text("采样 \(model.delayMS) ms").font(.caption).foregroundStyle(.secondary)
                            .lineLimit(1).minimumScaleFactor(0.8)
                    }
                    Spacer(minLength: 2)
                    networkBadge(state)
                }
                adaptivePair {
                    networkRate("下载", icon: "arrow.down", speed: state.currentRate(latest?.rx),
                                points: recent.map(\.rx), color: .metricGreen)
                    networkRate("上传", icon: "arrow.up", speed: state.currentRate(latest?.tx),
                                points: recent.map(\.tx), color: .blue)
                }
                .opacity(state == .online ? 1 : 0.65)
            }
            .metricsCard()
        }
    }

    private func networkBadge(_ state: NetworkSampleStatus) -> some View {
        let tint: Color = state == .online ? .metricGreen : state == .waiting ? .secondary : .orange
        return HStack(spacing: 5) {
            if state == .failed || state == .delayed {
                Image(systemName: state == .failed ? "exclamationmark.triangle.fill" : "clock")
            } else {
                Circle().frame(width: 7, height: 7)
            }
            Text(state.rawValue)
        }
        .font(.caption.weight(.semibold))
        .foregroundStyle(tint)
        .padding(.horizontal, 9).padding(.vertical, 5)
        .background(tint.opacity(0.11), in: Capsule())
        .accessibilityElement(children: .combine)
        .accessibilityLabel("网络状态，\(state.rawValue)")
        .accessibilityIdentifier("metrics.network.status")
    }

    private func networkRate(_ label: String, icon: String, speed: Double?, points: [Double?],
                             color: Color) -> some View {
        let speedText = speed.map { bytes($0) + "/s" } ?? "—"
        return VStack(alignment: .leading, spacing: 5) {
            Label(label, systemImage: icon).font(.subheadline.weight(.medium)).foregroundStyle(color)
            Text(speedText).font(.headline).minimumScaleFactor(0.75).lineLimit(2)
            Sparkline(samples: points, color: color).frame(height: 31)
        }.frame(maxWidth: .infinity, alignment: .leading)
    }

    private func bytes(_ value: Double) -> String {
        var result = value
        let names = ["B", "KiB", "MiB", "GiB", "TiB", "PiB"]
        var index = 0
        while result >= 1024 && index < names.count - 1 {
            result /= 1024
            index += 1
        }
        return decimal(result) + " " + names[index]
    }

    private func storage(_ disks: [DiskReading]) -> some View {
        VStack(alignment: .leading, spacing: 10) {
            Label("存储空间", systemImage: "internaldrive").font(.headline)
            ForEach(disks) { disk in
                VStack(alignment: .leading, spacing: 5) {
                    Text(disk.id).font(.subheadline.weight(.medium)).lineLimit(2)
                    HStack {
                        Text("已用 \(bytes(disk.used))").foregroundStyle(.secondary)
                        Spacer()
                        Text("可用 \(bytes(max(0, disk.total - disk.used)))")
                    }.font(.caption)
                    ProgressView(value: min(1, max(0, disk.used / max(1, disk.total))))
                }
            }
        }.metricsCard()
    }
}

@MainActor
private struct IdleRules: View {
    @ObservedObject var model: MetricsModel
    @Environment(\.dismiss) private var dismiss

    var body: some View {
        NavigationStack {
            Form {
                Section("空闲条件") {
                    VStack(alignment: .leading) {
                        Text("利用率 ≤ \(Int(model.idleLoad))%")
                        Slider(value: $model.idleLoad, in: 0...100, step: 1)
                            .accessibilityLabel("利用率上限")
                    }
                    Stepper("已用显存 ≤ \(Int(model.idleMiB)) MiB", value: $model.idleMiB,
                            in: 0...131_072, step: 256)
                }
                Section {
                    Toggle("GPU 空闲提醒", isOn: $model.notifyIdle)
                } footer: {
                    Text("连续两次采样同时满足上述条件后提醒一次。GPU 再次忙碌后，才会触发下一次提醒。")
                }
            }
            .navigationTitle("GPU 空闲提醒").navigationBarTitleDisplayMode(.inline)
            .toolbar { Button("完成") { dismiss() } }
        }
        .presentationDetents([.medium, .large])
    }
}
