// Host-side smoke check for launch screens on slow CoreSimulator workers.
// Ignore the status bar, navigation chrome, and home indicator. Every demo
// screen should have both light and dark content in the remaining area.
import CoreGraphics
import Foundation
import ImageIO

let url = URL(fileURLWithPath: CommandLine.arguments[1])
guard let source = CGImageSourceCreateWithURL(url as CFURL, nil),
      let image = CGImageSourceCreateImageAtIndex(source, 0, nil) else { exit(2) }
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
    return inner.lazy.filter { $0 < 170 }.prefix(100).count == 100 &&
        inner.lazy.filter { $0 > 100 }.prefix(100).count == 100
}
exit(populated ? 0 : 1)
