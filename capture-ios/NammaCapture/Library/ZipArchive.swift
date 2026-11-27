import Compression
import Foundation

/// A deliberately small, defensive ZIP reader for scene-package import (Files / AirDrop). Apple ships no public ZIP
/// API on iOS, so this reads the central directory itself and inflates with the Compression framework (raw DEFLATE).
///
/// Refused, before anything is written: encrypted entries, ZIP64, multi-disk archives, compression other than
/// stored/deflate, absolute paths, `..` or `.` components, backslashes, control characters, empty names, duplicate
/// names (also case-insensitively), symbolic links and other non-regular entries, local headers that disagree with
/// the central directory, too many entries, entries or totals over the limits. While extracting, a file that inflates
/// past its declared size is stopped (zip bombs), every CRC-32 is checked, and every path is re-checked to resolve
/// inside the destination. Extraction only ever writes into a fresh directory it creates.
public struct ZipArchive {
    public struct Limits: Sendable {
        public var maxEntries = 10_000
        public var maxEntryBytes: UInt64 = 100_000_000 - 1     // hosting budget: every file < 100 MB
        public var maxTotalBytes: UInt64 = 1_500_000_000
        public var maxPathLength = 512
        public init() {}
    }

    public struct Entry: Equatable, Sendable {
        public let path: String
        public let method: UInt16
        public let crc32: UInt32
        public let compressedSize: UInt64
        public let size: UInt64
        public let localHeaderOffset: UInt64
        public let isDirectory: Bool
    }

    public enum ZipError: Error, Equatable, Sendable, CustomStringConvertible {
        case unreadable(String)
        case notAZip
        case unsupported(String)
        case unsafePath(String)
        case duplicate(String)
        case symlink(String)
        case tooLarge(String)
        case corrupt(String)

        public var description: String {
            switch self {
            case let .unreadable(s): return "The file could not be read (\(s))."
            case .notAZip: return "This is not a ZIP archive."
            case let .unsupported(s): return "Unsupported ZIP feature: \(s)."
            case let .unsafePath(s): return "Unsafe path in the archive: \(s)."
            case let .duplicate(s): return "The archive contains \(s) twice."
            case let .symlink(s): return "The archive contains a link or special file: \(s)."
            case let .tooLarge(s): return "The archive is too large: \(s)."
            case let .corrupt(s): return "The archive is damaged: \(s)."
            }
        }
    }

    public let url: URL
    public let entries: [Entry]
    let limits: Limits

    /// Read and check the central directory. Nothing is extracted.
    public init(url: URL, limits: Limits = Limits()) throws {
        self.url = url
        self.limits = limits
        let fh: FileHandle
        do { fh = try FileHandle(forReadingFrom: url) } catch { throw ZipError.unreadable(error.localizedDescription) }
        defer { try? fh.close() }
        let fileSize = (try? fh.seekToEnd()) ?? 0
        guard fileSize >= 22 else { throw ZipError.notAZip }
        // End of central directory: in the last 22 + 65535 bytes.
        let tailLen = min(fileSize, 22 + 65_535)
        try fh.seek(toOffset: fileSize - tailLen)
        let tail = try fh.read(upToCount: Int(tailLen)) ?? Data()
        guard let eocd = Self.lastIndex(of: [0x50, 0x4B, 0x05, 0x06], in: tail) else { throw ZipError.notAZip }
        let e = tail.subdata(in: eocd..<tail.count)
        guard e.count >= 22 else { throw ZipError.corrupt("end record") }
        if Self.u16(e, 4) != 0 || Self.u16(e, 6) != 0 { throw ZipError.unsupported("multi-disk archive") }
        let count = Int(Self.u16(e, 10))
        let cdSize = UInt64(Self.u32(e, 12))
        let cdOffset = UInt64(Self.u32(e, 16))
        if Self.u16(e, 10) == 0xFFFF || Self.u32(e, 12) == 0xFFFF_FFFF || Self.u32(e, 16) == 0xFFFF_FFFF {
            throw ZipError.unsupported("ZIP64")
        }
        guard count <= limits.maxEntries else { throw ZipError.tooLarge("\(count) entries") }
        guard cdOffset + cdSize <= fileSize - tailLen + UInt64(eocd) else { throw ZipError.corrupt("central directory outside the file") }
        try fh.seek(toOffset: cdOffset)
        let cd = try fh.read(upToCount: Int(cdSize)) ?? Data()
        guard cd.count == Int(cdSize) else { throw ZipError.corrupt("short central directory") }

        var out: [Entry] = []
        var seen = Set<String>()
        var total: UInt64 = 0
        var p = 0
        for _ in 0..<count {
            guard p + 46 <= cd.count, Self.u32(cd, p) == 0x0201_4B50 else { throw ZipError.corrupt("central directory entry") }
            let flags = Self.u16(cd, p + 8)
            let method = Self.u16(cd, p + 10)
            let crc = Self.u32(cd, p + 16)
            let csize = Self.u32(cd, p + 20), usize = Self.u32(cd, p + 24)
            let nameLen = Int(Self.u16(cd, p + 28)), extraLen = Int(Self.u16(cd, p + 30)), commentLen = Int(Self.u16(cd, p + 32))
            let disk = Self.u16(cd, p + 34)
            let external = Self.u32(cd, p + 38)
            let local = Self.u32(cd, p + 42)
            let madeBy = Self.u16(cd, p + 4) >> 8
            guard p + 46 + nameLen + extraLen + commentLen <= cd.count else { throw ZipError.corrupt("entry name") }
            let nameData = cd.subdata(in: (p + 46)..<(p + 46 + nameLen))
            p += 46 + nameLen + extraLen + commentLen
            guard let name = String(data: nameData, encoding: .utf8) else { throw ZipError.unsafePath("not UTF-8") }
            if flags & 0x1 != 0 { throw ZipError.unsupported("encrypted entry \(name)") }
            if disk != 0 { throw ZipError.unsupported("multi-disk archive") }
            if csize == 0xFFFF_FFFF || usize == 0xFFFF_FFFF || local == 0xFFFF_FFFF { throw ZipError.unsupported("ZIP64") }
            if method != 0 && method != 8 { throw ZipError.unsupported("compression method \(method) in \(name)") }
            let isDir = name.hasSuffix("/")
            try Self.checkPath(isDir ? String(name.dropLast()) : name, limits: limits)
            // Unix file type in the high 16 bits of the external attributes (made by Unix = 3, or macOS = 19).
            if madeBy == 3 || madeBy == 19 {
                let type = (external >> 16) & 0o170000
                if type == 0o120000 { throw ZipError.symlink(name) }
                if type != 0 && type != 0o100000 && type != 0o040000 { throw ZipError.symlink(name) }
                if type == 0o040000 && !isDir { throw ZipError.symlink(name) }
            }
            let key = name.lowercased()
            if !seen.insert(key).inserted { throw ZipError.duplicate(name) }
            if !isDir {
                if UInt64(usize) > limits.maxEntryBytes { throw ZipError.tooLarge("\(name) is \(usize) bytes") }
                total += UInt64(usize)
                if total > limits.maxTotalBytes { throw ZipError.tooLarge("\(total) bytes in total") }
            }
            out.append(Entry(path: isDir ? String(name.dropLast()) : name, method: method, crc32: crc, compressedSize: UInt64(csize),
                             size: UInt64(usize), localHeaderOffset: UInt64(local), isDirectory: isDir))
        }
        // A file and a directory of the same name, or a file used as a directory ("a" and "a/b").
        let files = Set(out.filter { !$0.isDirectory }.map { $0.path.lowercased() })
        for e in out {
            var parts = e.path.lowercased().split(separator: "/").dropLast()
            while !parts.isEmpty {
                if files.contains(parts.joined(separator: "/")) { throw ZipError.duplicate("\(e.path) (inside a file)") }
                parts = parts.dropLast()
            }
        }
        entries = out
    }

    static func checkPath(_ name: String, limits: Limits) throws {
        if name.isEmpty { throw ZipError.unsafePath("empty name") }
        if name.count > limits.maxPathLength { throw ZipError.unsafePath("name too long") }
        if name.hasPrefix("/") || name.contains("\\") || name.contains(":") { throw ZipError.unsafePath(name) }
        if name.unicodeScalars.contains(where: { $0.value < 0x20 || $0.value == 0x7F }) { throw ZipError.unsafePath("control character") }
        for c in name.split(separator: "/", omittingEmptySubsequences: false) where c.isEmpty || c == "." || c == ".." {
            throw ZipError.unsafePath(name)
        }
    }

    /// Extract every entry into `destination`, which must not exist yet (it is created). On any error the partly
    /// written directory is removed and the error rethrown.
    public func extract(to destination: URL, progress: ((UInt64, UInt64) -> Void)? = nil) throws {
        let fm = FileManager.default
        guard !fm.fileExists(atPath: destination.path) else { throw ZipError.unreadable("destination exists") }
        try fm.createDirectory(at: destination, withIntermediateDirectories: false)
        do {
            let root = destination.standardizedFileURL.resolvingSymlinksInPath().path
            let fh = try FileHandle(forReadingFrom: url)
            defer { try? fh.close() }
            let total = entries.reduce(UInt64(0)) { $0 + $1.size }
            var done: UInt64 = 0
            for e in entries {
                let target = destination.appendingPathComponent(e.path)
                if e.isDirectory {
                    try fm.createDirectory(at: target, withIntermediateDirectories: true)
                    continue
                }
                try fm.createDirectory(at: target.deletingLastPathComponent(), withIntermediateDirectories: true)
                let parent = target.deletingLastPathComponent().standardizedFileURL.resolvingSymlinksInPath().path
                guard parent == root || parent.hasPrefix(root + "/") else { throw ZipError.unsafePath(e.path) }
                try fh.seek(toOffset: e.localHeaderOffset)
                guard let lh = try fh.read(upToCount: 30), lh.count == 30, Self.u32(lh, 0) == 0x0403_4B50 else {
                    throw ZipError.corrupt("local header of \(e.path)")
                }
                let nameLen = Int(Self.u16(lh, 26)), extraLen = Int(Self.u16(lh, 28))
                let localName = try fh.read(upToCount: nameLen) ?? Data()
                if String(data: localName, encoding: .utf8) != (e.isDirectory ? e.path + "/" : e.path) {
                    throw ZipError.corrupt("local name of \(e.path) differs from the directory")
                }
                if Self.u16(lh, 8) != e.method { throw ZipError.corrupt("method of \(e.path) differs") }
                try fh.seek(toOffset: e.localHeaderOffset + 30 + UInt64(nameLen) + UInt64(extraLen))
                guard FileManager.default.createFile(atPath: target.path, contents: nil) else { throw ZipError.unreadable("cannot create \(e.path)") }
                let out = try FileHandle(forWritingTo: target)
                defer { try? out.close() }
                var crc = CRC32()
                var written: UInt64 = 0
                let sink: (Data) throws -> Void = { chunk in
                    written += UInt64(chunk.count)
                    if written > e.size { throw ZipError.tooLarge("\(e.path) inflates past its declared size") }
                    crc.update(chunk)
                    try out.write(contentsOf: chunk)
                }
                var remaining = e.compressedSize
                if e.method == 0 {
                    if e.compressedSize != e.size { throw ZipError.corrupt("stored size of \(e.path)") }
                    while remaining > 0 {
                        let n = Int(min(remaining, 1 << 20))
                        guard let d = try fh.read(upToCount: n), d.count == n else { throw ZipError.corrupt("\(e.path) is truncated") }
                        try sink(d)
                        remaining -= UInt64(n)
                    }
                } else {
                    var failure: Error?
                    let filter = try OutputFilter(.decompress, using: .zlib) { data in
                        guard let data, failure == nil else { return }
                        do { try sink(data) } catch { failure = error }
                    }
                    while remaining > 0 {
                        let n = Int(min(remaining, 1 << 20))
                        guard let d = try fh.read(upToCount: n), d.count == n else { throw ZipError.corrupt("\(e.path) is truncated") }
                        try filter.write(d)
                        if let failure { throw failure }
                        remaining -= UInt64(n)
                    }
                    try filter.finalize()
                    if let failure { throw failure }
                }
                if written != e.size { throw ZipError.corrupt("\(e.path) has \(written) bytes, expected \(e.size)") }
                if crc.value != e.crc32 { throw ZipError.corrupt("checksum (CRC-32) of \(e.path)") }
                done += e.size
                progress?(done, total)
            }
        } catch {
            try? fm.removeItem(at: destination)
            if let z = error as? ZipError { throw z }
            throw ZipError.corrupt("\(error)")
        }
    }

    // MARK: little-endian helpers

    static func u16(_ d: Data, _ o: Int) -> UInt16 {
        UInt16(d[d.startIndex + o]) | UInt16(d[d.startIndex + o + 1]) << 8
    }
    static func u32(_ d: Data, _ o: Int) -> UInt32 {
        UInt32(u16(d, o)) | UInt32(u16(d, o + 2)) << 16
    }
    static func lastIndex(of sig: [UInt8], in d: Data) -> Int? {
        guard d.count >= sig.count else { return nil }
        var i = d.count - 22
        while i >= 0 {
            if d[d.startIndex + i] == sig[0] && d[d.startIndex + i + 1] == sig[1] && d[d.startIndex + i + 2] == sig[2] && d[d.startIndex + i + 3] == sig[3] {
                return i
            }
            i -= 1
        }
        return nil
    }
}

/// CRC-32 (IEEE 802.3, the ZIP checksum), table-driven.
public struct CRC32 {
    static let table: [UInt32] = (0..<256).map { i -> UInt32 in
        var c = UInt32(i)
        for _ in 0..<8 { c = (c & 1) != 0 ? 0xEDB8_8320 ^ (c >> 1) : c >> 1 }
        return c
    }
    private var crc: UInt32 = 0xFFFF_FFFF
    public init() {}
    public mutating func update(_ data: Data) {
        var c = crc
        data.withUnsafeBytes { (buf: UnsafeRawBufferPointer) in
            for b in buf { c = Self.table[Int((c ^ UInt32(b)) & 0xFF)] ^ (c >> 8) }
        }
        crc = c
    }
    public var value: UInt32 { crc ^ 0xFFFF_FFFF }
}
