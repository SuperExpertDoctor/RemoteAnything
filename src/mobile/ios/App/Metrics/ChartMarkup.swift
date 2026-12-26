import PencilKit
import SwiftUI

// Keep just one rasterized chart and one drawing while the sheet is presented.
// The chart stays fixed at the selected sample even when a new SSH batch arrives.
struct ChartSnapshot: Identifiable {
    let id = UUID()
    let image: UIImage
}

private struct DrawingLayer: UIViewRepresentable {
    let canvas: PKCanvasView
    func makeUIView(context: Context) -> PKCanvasView {
        canvas.isOpaque = false
        canvas.backgroundColor = .clear
        canvas.isScrollEnabled = false
        canvas.drawingPolicy = .anyInput
        canvas.tool = PKInkingTool(.pen, color: .systemRed, width: 3)
        return canvas
    }
    func updateUIView(_ view: PKCanvasView, context: Context) {}
}

private struct ImageShare: UIViewControllerRepresentable {
    let image: UIImage
    func makeUIViewController(context: Context) -> UIActivityViewController {
        UIActivityViewController(activityItems: [image], applicationActivities: nil)
    }
    func updateUIViewController(_ view: UIActivityViewController, context: Context) {}
}

struct ChartMarkup: View {
    let original: UIImage
    @Environment(\.dismiss) var dismiss
    @State private var canvas = PKCanvasView()
    @State private var output: ChartSnapshot?
    @State private var ink = Color.red

    private func export() {
        guard canvas.bounds.width > 0 else { return }
        let scale = original.size.width / canvas.bounds.width
        let format = UIGraphicsImageRendererFormat()
        format.scale = 1
        let renderer = UIGraphicsImageRenderer(size: original.size, format: format)
        let image = renderer.image { _ in
            let rect = CGRect(origin: .zero, size: original.size)
            original.draw(in: rect)
            canvas.drawing.image(from: canvas.bounds, scale: scale).draw(in: rect)
        }
        output = ChartSnapshot(image: image)
    }

    var body: some View {
        NavigationStack {
            VStack(spacing: 12) {
                Spacer()
                Image(uiImage: original).resizable().scaledToFit()
                    .overlay {
                        GeometryReader { geometry in
                            DrawingLayer(canvas: canvas)
                                .onChange(of: geometry.size.width) { old, new in
                                    guard old > 0, new > 0 else { return }
                                    let factor = new / old
                                    canvas.drawing = canvas.drawing.transformed(using: CGAffineTransform(scaleX: factor, y: factor))
                                }
                        }
                    }
                    .clipShape(RoundedRectangle(cornerRadius: 14))
                    .padding(.horizontal)
                HStack {
                    ColorPicker("画笔颜色", selection: $ink, supportsOpacity: false).labelsHidden()
                        .onChange(of: ink) { _,new in canvas.tool = PKInkingTool(.pen, color: UIColor(new), width: 3) }
                    Spacer()
                    Button("撤销") { canvas.undoManager?.undo() }
                    Button("清除标注") { canvas.drawing = PKDrawing() }
                }.buttonStyle(.bordered).padding(.horizontal)
                Text("可用手指或 Apple Pencil 标注，导出后原始数据保持不变。")
                    .font(.footnote).foregroundStyle(.secondary)
                Spacer()
            }
            .background(Color(uiColor:.systemGroupedBackground))
            .navigationTitle("标注曲线").navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement:.cancellationAction) { Button("关闭") { dismiss() } }
                ToolbarItem(placement:.confirmationAction) {
                    Button("导出图片", systemImage:"square.and.arrow.up",action:export)
                }
            }
            .sheet(item:$output) { ImageShare(image:$0.image) }
        }
    }
}
