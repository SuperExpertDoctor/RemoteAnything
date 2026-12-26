import ActivityKit
import WidgetKit
import SwiftUI

private struct Trend: View {
    let data: [Double]
    var body: some View {
        Canvas { ctx, size in
            guard data.count >= 2, let lo = data.min(), let hi = data.max() else { return }
            var path = Path()
            for (i, value) in data.enumerated() {
                let relative = lo == hi ? 0.5 : (value - lo) / (hi - lo)
                let pt = CGPoint(x: size.width * Double(i) / Double(data.count - 1), y: (size.height - 4) * (1 - relative) + 2)
                if i == 0 { path.move(to: pt) } else { path.addLine(to: pt) }
            }
            ctx.stroke(path, with: .color(.mint), lineWidth: 2.0)
        }
        .frame(height: 42)
    }
}

private struct ReadingView: View {
    let info: ActivityViewContext<Reading>
    var body: some View {
        VStack(alignment: .leading, spacing: 6) {
            HStack {
                Label("RemoteAnything", systemImage: "desktopcomputer").font(.caption.bold())
                Spacer()
                Text(info.attributes.server).font(.caption).lineLimit(1)
            }
            HStack {
                VStack(alignment: .leading) {
                    Text(info.state.metric).font(.subheadline).lineLimit(1)
                    Text(info.state.value).font(.title.bold().monospacedDigit()).foregroundStyle(.mint)
                        .lineLimit(1).minimumScaleFactor(0.65)
                }
                Spacer()
                Trend(data: info.state.trend).frame(width: 104)
            }
            HStack {
                Text(info.state.detail).lineLimit(1)
                Spacer()
                Text(info.isStale ? "上次采样" : "更新")
                Text(info.state.captured, style: .time)
            }.font(.caption).foregroundStyle(info.isStale ? Color.orange : Color.secondary)
        }.padding(14).foregroundStyle(.white)
    }
}

@main
struct Monitor: Widget {
    var body: some WidgetConfiguration {
        ActivityConfiguration(for: Reading.self) { context in
            ReadingView(info: context)
                .activityBackgroundTint(Color(red: 0.03, green: 0.08, blue: 0.16))
                .activitySystemActionForegroundColor(.white)
        } dynamicIsland: { context in
            DynamicIsland {
                DynamicIslandExpandedRegion(.leading) {
                    Label(context.attributes.server, systemImage: "waveform.path.ecg")
                        .lineLimit(1).font(.caption)
                }
                DynamicIslandExpandedRegion(.trailing) {
                    Text(context.state.value).foregroundStyle(.mint).monospacedDigit()
                }
                DynamicIslandExpandedRegion(.bottom) {
                    HStack {
                        VStack(alignment: .leading) {
                            Text(context.state.metric).lineLimit(1)
                            Text(context.state.detail).font(.caption).lineLimit(1)
                            Text(context.state.captured, style: .time).font(.caption)
                                .foregroundStyle(context.isStale ? Color.orange : Color.secondary)
                        }
                        Spacer()
                        Trend(data: context.state.trend).frame(width: 104)
                    }
                }
            } compactLeading: {
                Image(systemName: "waveform.path.ecg").foregroundStyle(.mint)
            } compactTrailing: {
                Text(context.state.value).font(.caption.monospacedDigit()).lineLimit(1)
                    .foregroundStyle(context.isStale ? Color.orange : Color.mint)
            } minimal: {
                Image(systemName: "waveform.path.ecg").foregroundStyle(context.isStale ? Color.orange : Color.mint)
            }
        }
    }
}
