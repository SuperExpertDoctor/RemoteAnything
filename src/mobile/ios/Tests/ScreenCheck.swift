// Host-side smoke check for launch screens on slow CoreSimulator workers.
// Ignore the status bar, navigation chrome, and home indicator. Every demo
// screen should have both light and dark content in the remaining area.
import CoreGraphics
import Foundation
import ImageIO

let url = URL(fileURLWithPath: CommandLine.arguments[1])
guard let source = CGImageSourceCreateWithURL(url as CFURL, nil),
      let image = CGImageSourceCreateImageAtIndex(source, 0, nil) else { exit(2) }
let scene = CommandLine.arguments.last
let w = 192, h = 360
var pixels = [UInt8](repeating: 0, count: w * h)
let populated = pixels.withUnsafeMutableBytes { memory -> Bool in
    guard let ctx = CGContext(data: memory.baseAddress, width: w, height: h, bitsPerComponent: 8,
                              bytesPerRow: w, space: CGColorSpaceCreateDeviceGray(),
                              bitmapInfo: CGImageAlphaInfo.none.rawValue) else { return false }
    ctx.interpolationQuality = .medium
    ctx.draw(image, in: CGRect(x: 0, y: 0, width: CGFloat(w), height: CGFloat(h)))
    ctx.flush()
    let inner = memory.bindMemory(to: UInt8.self)[(w * 51)..<(w * (h - 51))]
    // On the first cold launch SpringBoard can remain visible for several
    // seconds. A dark wallpaper with bright icons passes a contrast check.
    if scene == "resources" || scene == "evaluation" {
        guard inner.lazy.filter({ $0 > 210 }).count > inner.count / 2 else { return false }
    }
    return inner.lazy.filter { $0 < 170 }.prefix(100).count == 100 &&
        inner.lazy.filter { $0 > 100 }.prefix(100).count == 100
}
guard populated else { exit(1) }

// A training screen can contain its labels and cards while the chart tasks
// are still preparing the downsampled lines. Look for the two run colors in
// the plot area, away from the segmented control, server switcher and tabs.
if scene == "tablet" || scene == "training" || scene == "dark" || scene == "resources" || scene == "evaluation" {
    let width = 512, height = 760
    var rgba = [UInt8](repeating: 0, count: width * height * 4)
    let ready = rgba.withUnsafeMutableBytes { buffer -> Bool in
        guard let ctx = CGContext(data: buffer.baseAddress, width: width, height: height, bitsPerComponent: 8,
                                  bytesPerRow: width * 4, space: CGColorSpaceCreateDeviceRGB(),
                                  bitmapInfo: CGImageAlphaInfo.premultipliedLast.rawValue) else { return false }
        ctx.interpolationQuality = .medium
        ctx.draw(image, in: CGRect(x: 0, y: 0, width: CGFloat(width), height: CGFloat(height)))
        ctx.flush()
        func plotted(_ x: Range<Int>, _ y: Range<Int>) -> Bool {
            var colored = 0
            for row in y {
                for col in x {
                    let k = 4 * (width * (height - row - 1) + col)
                    let r = Int(buffer[k]), g = Int(buffer[k + 1]), b = Int(buffer[k + 2])
                    if max(g, b) - r > 45 { colored += 1 }
                    if colored >= 80 { return true }
                }
            }
            return false
        }
        if scene == "resources" || scene == "evaluation" {
            // Look below the toolbar for rendered series or usage bars.
            return plotted(12..<500, 170..<658)
        }
        if scene == "tablet" {
            return plotted(12..<250, 240..<480) && plotted(262..<500, 240..<480)
                && plotted(12..<500, 490..<732)
        }
        return plotted(22..<490, 415..<558)
    }
    if !ready { exit(1) }
}
exit(0)
