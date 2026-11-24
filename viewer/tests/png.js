// Minimal PNG reader for tests (Node has no canvas): 8-bit grayscale, non-interlaced, as grid.png / height.png are
// written. Reads the raw stored values, with no colour management, the way the shared fixtures must be decoded.
import { readFileSync } from "node:fs";
import { inflateSync } from "node:zlib";

/** @param {string | URL} path @returns {{ width: number, height: number, data: Uint8Array }} */
export function readGrayPng(path) {
  const buf = readFileSync(path);
  if (buf.readUInt32BE(0) !== 0x89504e47) throw new Error("not a PNG");
  let off = 8;
  let width = 0, height = 0;
  const idat = [];
  while (off < buf.length) {
    const len = buf.readUInt32BE(off);
    const type = buf.toString("latin1", off + 4, off + 8);
    const body = buf.subarray(off + 8, off + 8 + len);
    if (type === "IHDR") {
      width = body.readUInt32BE(0);
      height = body.readUInt32BE(4);
      const [depth, colour, , , interlace] = body.subarray(8, 13);
      if (depth !== 8 || colour !== 0 || interlace !== 0) throw new Error("expected 8-bit grayscale, non-interlaced");
    } else if (type === "IDAT") idat.push(body);
    else if (type === "gAMA" || type === "iCCP" || type === "sRGB") throw new Error(`unexpected colour chunk ${type}`);
    off += 12 + len;
  }
  const raw = inflateSync(Buffer.concat(idat));
  const data = new Uint8Array(width * height);
  for (let r = 0; r < height; r++) {
    const f = raw[r * (width + 1)];
    for (let c = 0; c < width; c++) {
      const x = raw[r * (width + 1) + 1 + c];
      const a = c > 0 ? data[r * width + c - 1] : 0;
      const b = r > 0 ? data[(r - 1) * width + c] : 0;
      const d = r > 0 && c > 0 ? data[(r - 1) * width + c - 1] : 0;
      let p;
      if (f === 0) p = 0;
      else if (f === 1) p = a;
      else if (f === 2) p = b;
      else if (f === 3) p = (a + b) >> 1;
      else if (f === 4) {
        const pa = Math.abs(b - d), pb = Math.abs(a - d), pc = Math.abs(a + b - 2 * d);
        p = pa <= pb && pa <= pc ? a : pb <= pc ? b : d;
      } else throw new Error(`bad filter ${f}`);
      data[r * width + c] = (x + p) & 0xff;
    }
  }
  return { width, height, data };
}

/** ImageData-like RGBA view, for the viewer's gridFromImageData(). @param {{width:number,height:number,data:Uint8Array}} g */
export function toImageData({ width, height, data }) {
  const rgba = new Uint8ClampedArray(width * height * 4);
  data.forEach((v, i) => rgba.set([v, v, v, 255], i * 4));
  return { width, height, data: rgba };
}
