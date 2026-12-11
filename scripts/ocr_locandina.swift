// Legge il testo di una locandina (immagine) con il riconoscimento testo di macOS (Vision).
// Uso:  swift scripts/ocr_locandina.swift immagine.jpg
// Stampa un JSON con le righe riconosciute dall'alto in basso: testo, posizione e altezza (0-1) di ciascuna.
import Foundation
import Vision
import AppKit

guard CommandLine.arguments.count > 1,
      let img = NSImage(contentsOfFile: CommandLine.arguments[1]),
      let cg = img.cgImage(forProposedRect: nil, context: nil, hints: nil) else {
    FileHandle.standardError.write("immagine non leggibile\n".data(using: .utf8)!)
    exit(1)
}

let richiesta = VNRecognizeTextRequest()
richiesta.recognitionLevel = .accurate
richiesta.recognitionLanguages = ["it-IT"]
richiesta.usesLanguageCorrection = true

try VNImageRequestHandler(cgImage: cg, options: [:]).perform([richiesta])

var righe: [[String: Any]] = []
for oss in (richiesta.results ?? []) {
    guard let migliore = oss.topCandidates(1).first else { continue }
    let b = oss.boundingBox  // origine in basso a sinistra
    righe.append(["t": migliore.string, "x": Double(b.minX), "y": Double(1 - b.maxY), "h": Double(b.height),
                  "w": Double(b.width), "c": Double(migliore.confidence)])
}
righe.sort { ($0["y"] as! Double) < ($1["y"] as! Double) }
let dati = try JSONSerialization.data(withJSONObject: ["righe": righe], options: [])
print(String(data: dati, encoding: .utf8)!)
