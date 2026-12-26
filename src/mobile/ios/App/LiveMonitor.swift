import ActivityKit
import SwiftUI

@MainActor
final class LiveMonitor: ObservableObject {
    private var activity: Activity<Reading>?
    private var pending: Task<Void, Never>?
    private var observer: Task<Void, Never>?
    var dismissed: ((UUID) -> Void)?
    @Published var active: UUID?
    @Published var problem: String?
    private var last = Date.distantPast
    init() {
        // A relaunch does not restore SSH connections. Remove stale lock screen cards.
        for old in Activity<Reading>.activities {
            Task { await old.end(nil, dismissalPolicy: .immediate) }
        }
    }

    func show(_ host: HostProfile, metric: String, value: String, detail: String, trend: [Double]) {
        guard ActivityAuthorizationInfo().areActivitiesEnabled else {
            if problem == nil { problem = "请在系统设置中允许 RemoteAnything 使用实时活动。" }
            return
        }
        let state = Reading.ContentState(metric: String(metric.prefix(52)), value: String(value.prefix(32)),
            detail: String(detail.prefix(52)), trend: trend.suffix(48).filter(\.isFinite), captured: Date())
        let content = ActivityContent(state: state, staleDate: Date().addingTimeInterval(35))
        if let activity, active == host.id {
            if activity.activityState == .ended || activity.activityState == .dismissed {
                end()
                dismissed?(host.id)
                return
            }
            if activity.content.state.metric == state.metric && Date().timeIntervalSince(last) < 4 { return }
            last = Date()
            pending?.cancel()
            pending = Task { if !Task.isCancelled { await activity.update(content) } }
        } else {
            end()
            do {
                let attrs = Reading(session: host.id, server: String((host.alias.isEmpty ? "训练服务器" : host.alias).prefix(32)))
                activity = try Activity.request(attributes: attrs, content: content, pushType: nil)
                active = host.id
                if let activity {
                    observer = Task { [weak self] in
                        for await state in activity.activityStateUpdates {
                            guard !Task.isCancelled, self?.activity?.id == activity.id else { return }
                            if state == .dismissed || state == .ended {
                                self?.activity = nil
                                self?.active = nil
                                self?.dismissed?(host.id)
                                break
                            }
                        }
                    }
                }
                last = Date()
            } catch { problem = "暂时无法开启实时活动。请在前台操作并检查系统权限。" }
        }
    }
    func end() {
        observer?.cancel()
        observer = nil
        pending?.cancel()
        pending = nil
        if let old = activity { Task { await old.end(nil, dismissalPolicy: .immediate) } }
        active = nil
        activity = nil
    }
}
