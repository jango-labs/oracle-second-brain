// jango-ocr: on-device OCR via Apple Vision. Usage: jango-ocr <image-or-pdf> [page,page,...]
// Prints JSON {"pages":[{"page":N,"text":"..."}]}. Pages are 1-based. No network access.
import Foundation
import Vision
import PDFKit
import AppKit

func recognize(_ cg: CGImage) -> String {
    let req = VNRecognizeTextRequest()
    req.recognitionLevel = .accurate
    req.usesLanguageCorrection = true
    let handler = VNImageRequestHandler(cgImage: cg, options: [:])
    try? handler.perform([req])
    let obs = (req.results ?? [])
    return obs.compactMap { $0.topCandidates(1).first?.string }.joined(separator: "\n")
}

let args = CommandLine.arguments
guard args.count >= 2 else { FileHandle.standardError.write("usage: jango-ocr <file> [pages]\n".data(using: .utf8)!); exit(2) }
let url = URL(fileURLWithPath: args[1])
var pages: [[String: Any]] = []

if url.pathExtension.lowercased() == "pdf" {
    guard let doc = PDFDocument(url: url) else { FileHandle.standardError.write("cannot open pdf\n".data(using: .utf8)!); exit(3) }
    var wanted = Array(1...max(doc.pageCount, 1))
    if args.count >= 3 { wanted = args[2].split(separator: ",").compactMap { Int($0) } }
    for n in wanted where n >= 1 && n <= doc.pageCount {
        guard let page = doc.page(at: n - 1) else { continue }
        let box = page.bounds(for: .mediaBox)
        let scale: CGFloat = 2.0
        let size = CGSize(width: box.width * scale, height: box.height * scale)
        let img = page.thumbnail(of: size, for: .mediaBox)
        var rect = CGRect(origin: .zero, size: img.size)
        if let cg = img.cgImage(forProposedRect: &rect, context: nil, hints: nil) {
            pages.append(["page": n, "text": recognize(cg)])
        }
    }
} else {
    guard let img = NSImage(contentsOf: url) else { FileHandle.standardError.write("cannot open image\n".data(using: .utf8)!); exit(3) }
    var rect = CGRect(origin: .zero, size: img.size)
    if let cg = img.cgImage(forProposedRect: &rect, context: nil, hints: nil) {
        pages.append(["page": 1, "text": recognize(cg)])
    }
}
let out = try JSONSerialization.data(withJSONObject: ["pages": pages], options: [])
FileHandle.standardOutput.write(out)
