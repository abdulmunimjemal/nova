import AppKit
import Metal
import QuartzCore

/// Development only: pictures of the mascot, drawn by Core Animation's own renderer into memory, so they can be
/// compared with the page it was made from. No window and no screen.
enum MascotShots {
    struct Shot {
        let name: String
        let lines: [[String: JSONValue]]
        /// Seconds after the last line when the picture is taken.
        var after = 1.5
    }

    static let shots: [Shot] = [
        Shot(name: "sleeping", lines: [["state": "sleeping"]]),
        Shot(name: "waking", lines: [["state": "waking"]], after: 0.45),
        Shot(name: "listening", lines: [["state": "listening", "level": .number(0.6)]]),
        Shot(name: "active", lines: [["state": "listening", "mode": "active", "level": .number(0.6)]]),
        Shot(name: "thinking", lines: [["state": "thinking"]]),
        Shot(name: "speaking", lines: [["state": "speaking", "level": .number(0.6)],
                                       ["talk": .object(["in": .number(0), "every": .number(0.1),
                                                         "levels": .array(Array(repeating: .number(0.6), count: 80))])]]),
        Shot(name: "acting", lines: [["state": "acting"]]),
        Shot(name: "error", lines: [["state": "error"]]),
        Shot(name: "caption", lines: [["state": "acting", "caption": "Opening Safari"]]),
        Shot(name: "alarm", lines: [["state": "listening", "alarm": "No answer from the model."]]),
        Shot(name: "hover", lines: [["state": "listening", "hover": true, "drag": true]]),
    ]

    /// Each feeling on top of speaking and of listening, after plain listening and speaking.
    static func feelingShots(under state: String) -> [Shot] {
        let base = shots.first { $0.name == state }!
        return [Shot(name: "neutral-\(state)", lines: base.lines)] + Feeling.allCases.map { feeling in
            // The heart is caught on its way up.
            Shot(name: "\(feeling.rawValue)-\(state)", lines: base.lines + [["feel": .string(feeling.rawValue)]],
                 after: feeling == .loving ? 0.85 : 1.5)
        }
    }

    /// Each named colour (novakit/settings/drawing.py), a colour of the user's own, each antenna tip, no cheeks,
    /// and a problem in another colour.
    static var lookShots: [Shot] {
        func shot(_ name: String, _ colour: String = "#9d8cfb", tip: String = "star", cheeks: Bool = true,
                  then more: [String: JSONValue] = ["state": "listening", "level": .number(0.6)]) -> Shot {
            Shot(name: name, lines: [["look": .object(["colour": .string(colour), "tip": .string(tip),
                                                        "cheeks": .bool(cheeks)])], more])
        }
        return [shot("violet"), shot("blue", "#6aaefc"), shot("teal", "#48d3c7"), shot("green", "#72d288"),
                shot("pink", "#f786d8"), shot("orange", "#ffa45e"), shot("own-red", "#e5484d"),
                shot("own-dark", "#14213d"), shot("own-grey", "#8c8c8c"), shot("tip-heart", tip: "heart"),
                shot("tip-dot", "#48d3c7", tip: "dot"), shot("tip-none", tip: "none"),
                shot("no-cheeks", "#6aaefc", cheeks: false),
                shot("sleeping-green", "#72d288", then: ["state": "sleeping"]),
                shot("thinking-orange", "#ffa45e", then: ["state": "thinking"]),
                shot("acting-blue", "#6aaefc", then: ["state": "acting"]),
                shot("error-pink", "#f786d8", then: ["state": "error"]),
                shot("alarm-pink", "#f786d8", then: ["state": "listening", "alarm": "No answer."]),
                shot("alarm-orange", "#ffa45e", then: ["state": "listening", "alarm": "No answer."]),
                shot("alarm-violet", then: ["state": "listening", "alarm": "No answer."])]
    }

    static func write(to folder: URL, scale: Double = 3) throws {
        let looks = folder.appendingPathComponent("looks")
        try sheet(try write(lookShots, to: looks, scale: scale), scale: scale, to: looks.appendingPathComponent("looks.png"))
        _ = try write(shots, to: folder, scale: scale)
        let feelings = folder.appendingPathComponent("feelings")
        let listening = try write(feelingShots(under: "listening"), to: feelings, scale: scale)
        let speaking = try write(feelingShots(under: "speaking"), to: feelings, scale: scale)
        try sheet(listening + speaking, scale: scale, to: feelings.appendingPathComponent("feelings.png"))
    }

    private static func write(_ shots: [Shot], to folder: URL, scale: Double) throws -> [(String, CGImage)] {
        try FileManager.default.createDirectory(at: folder, withIntermediateDirectories: true)
        var out: [(String, CGImage)] = []
        for shot in shots {
            let page = MascotPage()
            guard let film = Film(page, scale: scale) else { return out }
            for line in shot.lines { page.apply(line) }
            CATransaction.flush()
            if let image = film.frame(at: CACurrentMediaTime() + shot.after) {
                try png(image, to: folder.appendingPathComponent("\(shot.name).png"))
                out.append((shot.name, image))
            }
        }
        return out
    }

    private static func png(_ image: CGImage, to file: URL) throws {
        try NSBitmapImageRep(cgImage: image).representation(using: .png, properties: [:])?.write(to: file)
    }

    /// A labelled grid, three across, of the part of each picture the character is in.
    private static func sheet(_ pictures: [(String, CGImage)], scale: Double, to file: URL) throws {
        let part = CGRect(x: 40, y: 0, width: 140, height: 112), label = 20.0, across = 3
        let cell = CGSize(width: part.width * scale, height: (part.height + label) * scale)
        let rows = (pictures.count + across - 1) / across
        guard let context = CGContext(data: nil, width: Int(cell.width) * across, height: Int(cell.height) * rows,
                                      bitsPerComponent: 8, bytesPerRow: 0, space: CGColorSpace(name: CGColorSpace.sRGB)!,
                                      bitmapInfo: CGImageAlphaInfo.premultipliedLast.rawValue) else { return }
        context.setFillColor(RGB(0xe8e8ee).cg())
        context.fill(CGRect(x: 0, y: 0, width: context.width, height: context.height))
        let font = NSFont.systemFont(ofSize: 10 * scale, weight: .semibold)
        for (i, (name, image)) in pictures.enumerated() {
            let x = Double(i % across) * cell.width, y = Double(rows - 1 - i / across) * cell.height
            let crop = part.applying(CGAffineTransform(scaleX: scale, y: scale))
            if let cut = image.cropping(to: crop) {
                context.draw(cut, in: CGRect(x: x, y: y + label * scale, width: Double(cut.width), height: Double(cut.height)))
            }
            context.textPosition = CGPoint(x: x + 8 * scale, y: y + 7 * scale)
            CTLineDraw(CTLineCreateWithAttributedString(NSAttributedString(
                string: name, attributes: [.font: font, .foregroundColor: NSColor.darkGray])), context)
        }
        if let image = context.makeImage() { try png(image, to: file) }
    }

    /// The mascot's layers inside a renderer of their own, so their animations run there.
    final class Film {
        private let width, height: Int
        private let queue: any MTLCommandQueue
        private let texture: any MTLTexture
        private let renderer: CARenderer
        private let holder = CALayer()

        init?(_ page: MascotPage, scale: Double) {
            (width, height) = (Int(MascotPlace.size.width * scale), Int(MascotPlace.size.height * scale))
            guard let device = MTLCreateSystemDefaultDevice(), let queue = device.makeCommandQueue() else { return nil }
            let description = MTLTextureDescriptor.texture2DDescriptor(pixelFormat: .bgra8Unorm, width: width,
                                                                       height: height, mipmapped: false)
            description.usage = [.renderTarget, .shaderRead]
            description.storageMode = .shared
            guard let texture = device.makeTexture(descriptor: description) else { return nil }
            (self.queue, self.texture) = (queue, texture)
            renderer = CARenderer(mtlTexture: texture, options: [kCARendererMetalCommandQueue: queue])
            holder.frame = CGRect(x: 0, y: 0, width: width, height: height)
            page.root.anchorPoint = .zero
            page.root.position = .zero
            page.root.transform = CATransform3DMakeScale(scale, scale, 1)
            holder.addSublayer(page.root)
            renderer.layer = holder
            renderer.bounds = holder.frame
            CATransaction.flush()
        }

        func frame(at time: Double) -> CGImage? {
            // The renderer draws over what is there, so the last picture is wiped first.
            let blank = [UInt8](repeating: 0, count: width * height * 4)
            texture.replace(region: MTLRegionMake2D(0, 0, width, height), mipmapLevel: 0, withBytes: blank,
                            bytesPerRow: width * 4)
            renderer.beginFrame(atTime: time, timeStamp: nil)
            renderer.addUpdate(holder.frame)
            renderer.render()
            renderer.endFrame()
            // The queue runs its work in order, so this one finishes after the drawing.
            let done = queue.makeCommandBuffer()
            done?.commit()
            done?.waitUntilCompleted()
            var pixels = [UInt8](repeating: 0, count: width * height * 4)
            texture.getBytes(&pixels, bytesPerRow: width * 4, from: MTLRegionMake2D(0, 0, width, height), mipmapLevel: 0)
            // The renderer counts rows from the bottom.
            var upright = [UInt8]()
            upright.reserveCapacity(pixels.count)
            for row in stride(from: height - 1, through: 0, by: -1) {
                upright += pixels[row * width * 4..<(row + 1) * width * 4]
            }
            return upright.withUnsafeMutableBytes {
                CGContext(data: $0.baseAddress, width: width, height: height, bitsPerComponent: 8, bytesPerRow: width * 4,
                          space: CGColorSpace(name: CGColorSpace.sRGB)!,
                          bitmapInfo: CGImageAlphaInfo.premultipliedFirst.rawValue | CGBitmapInfo.byteOrder32Little.rawValue)?
                    .makeImage()
            }
        }
    }
}
