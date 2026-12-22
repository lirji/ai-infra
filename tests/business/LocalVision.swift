// 隔离测试只在内存中绘制合成标签，OCR 进程只能读取网关实际转发的 PNG。
import AppKit
import Vision

if CommandLine.arguments.last == "label" {
    let label = NSImage(size: NSSize(width: 680, height: 152))
    label.lockFocus()
    NSColor.white.setFill()
    NSRect(origin: .zero, size: label.size).fill()
    ("ORDER 713" as NSString).draw(at: NSPoint(x: 45, y: 30),
        withAttributes: [.font: NSFont.boldSystemFont(ofSize: 74), .foregroundColor: NSColor.black])
    label.unlockFocus()
    let data = NSBitmapImageRep(data: label.tiffRepresentation!)!.representation(using: .png, properties: [:])!
    FileHandle.standardOutput.write(data)
} else {
    let bytes = FileHandle.standardInput.readDataToEndOfFile()
    let request = VNRecognizeTextRequest()
    request.recognitionLevel = .accurate
    request.usesLanguageCorrection = false
    request.recognitionLanguages = ["en-US"]
    try VNImageRequestHandler(data: bytes, options: [:]).perform([request])
    print((request.results ?? []).compactMap { $0.topCandidates(1).first?.string }.joined(separator:" "))
}
