import ActivityKit
import Foundation

struct Reading: ActivityAttributes {
    var session: UUID
    var server: String
    struct ContentState: Codable, Hashable {
        var metric: String
        var value: String
        var detail: String
        var trend: [Double]
        var captured: Date
    }
}
