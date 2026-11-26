import Foundation
import ImageIO

/// Raw 8-bit grayscale samples of grid.png / height.png, read with ImageIO without drawing into a colour-managed
/// context, so values come back exactly as stored (identical to the Python and JavaScript readers).
public struct GrayImage: Equatable {
    public let width: Int
    public let height: Int
    public let pixels: [UInt8]  // row-major, row 0 = smallest z

    public enum LoadError: Error { case unreadable, notGray8 }

    public init(width: Int, height: Int, pixels: [UInt8]) {
        self.width = width
        self.height = height
        self.pixels = pixels
    }

    public init(contentsOf url: URL) throws {
        guard let src = CGImageSourceCreateWithURL(url as CFURL, nil),
              let img = CGImageSourceCreateImageAtIndex(src, 0, nil),
              let data = img.dataProvider?.data else { throw LoadError.unreadable }
        guard img.bitsPerComponent == 8, img.bitsPerPixel == 8, img.colorSpace?.model == .monochrome else {
            throw LoadError.notGray8
        }
        let bytes = CFDataGetBytePtr(data)!
        var out = [UInt8](repeating: 0, count: img.width * img.height)
        for r in 0..<img.height {
            for c in 0..<img.width { out[r * img.width + c] = bytes[r * img.bytesPerRow + c] }
        }
        self.init(width: img.width, height: img.height, pixels: out)
    }

    public subscript(col: Int, row: Int) -> UInt8 { pixels[row * width + col] }
}
