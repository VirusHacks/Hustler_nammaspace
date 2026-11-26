#!/usr/bin/env python3
"""Generate the reference marker set (deterministic): 12 asymmetric, high-texture prints with a solid black border.

    uv run --project pipeline python capture-ios/markers/generate_marker.py           # write the set
    uv run --project pipeline python capture-ios/markers/generate_marker.py --check   # regenerate in memory, compare

Marker A is the M2 reference marker. Its image is drawn by exactly the same code path as in M2 (seed 20261130), so
its PNG is byte-identical to the one already printed and measured, and its id `namma-marker-A` is unchanged. Its PDF
(written in M2, with an embedded timestamp) is never rewritten. Markers B-L use the same approach (black border,
random rectangles and circles, the red top-left triangle as the orientation cue, TL/TR/BR/BL corner labels) with
their own seed and palette, plus a large letter in an off-centre box so people can tell the prints apart.

Outputs
  capture-ios/NammaCapture/Resources/namma-marker-<X>.png   image ARKit tracks (the content INSIDE the black border)
  capture-ios/markers/namma-marker-<X>-150mm.pdf            print at 100 % ("actual size"); the black square is 150 mm
  capture-ios/markers/registry.json                         ids, image names, design size, seeds, PNG sha256 and the
                                                            design checks below (read by the Swift registry tests)
Design checks (numbers only, computed here; they are NOT a measurement of ARKit tracking reliability):
  asymmetry     max correlation of a marker with its own 7 rotations / mirror images (low = orientation is unique)
  distinctness  max correlation of a marker with any other marker under all 8 rotations / mirror images
  texture       share of pixels with a strong local gradient (high = many trackable features)
"""
import argparse
import hashlib
import io
import json
import random
import sys
import time
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFont

HERE = Path(__file__).resolve().parent
RESOURCES = HERE.parent / "NammaCapture" / "Resources"
SIDE_MM, DPI = 150.0, 300
px = round(SIDE_MM / 25.4 * DPI)           # 1772 px for the black square
LETTERS = "ABCDEFGHIJKL"                    # 12 markers
SEED_A = 20261130                           # the M2 marker's seed: never change
A_SHA256 = "70b7cc7e73bb5765a83f9817c915d0808f8b9207a6680fa22bf5f7ed36ceb7bc"  # M2 print, already measured
FIXED_DATE = time.strptime("2026-11-30 00:00:00", "%Y-%m-%d %H:%M:%S")  # deterministic PDFs (B-L)
PALETTE = [(0, 0, 0), (200, 30, 30), (20, 90, 200), (240, 180, 0), (30, 150, 70)]  # marker A's colours
EXTRA = [(120, 40, 160), (0, 150, 160), (230, 110, 20), (90, 90, 90), (160, 0, 90)]
# Design-check limits (generator refuses to write a set that misses them).
MAX_SELF_CORRELATION = 0.60
MAX_PAIR_CORRELATION = 0.60
MIN_TEXTURE = 0.02  # marker A (the approved M2 design) measures 0.028


def _font(size: int):
    try:
        return ImageFont.truetype("/System/Library/Fonts/Supplemental/Arial Bold.ttf", size)
    except OSError:
        return ImageFont.load_default()


def draw_marker(letter: str, seed: int) -> Image.Image:
    """Marker A follows the M2 drawing sequence exactly; B-L add their own palette mix and a large letter."""
    rng = random.Random(seed)
    img = Image.new("RGB", (px, px), "black")
    d = ImageDraw.Draw(img)
    border = round(px * 0.08)
    inner = (border, border, px - border, px - border)
    d.rectangle(inner, fill="white")
    palette = PALETTE if letter == "A" else rng.sample(PALETTE + EXTRA, 6)
    # Texture: random rectangles and circles (ARKit needs many distinct features), no symmetry.
    for _ in range(260):
        x0, y0 = rng.randint(inner[0], inner[2] - 40), rng.randint(inner[1], inner[3] - 40)
        w, h = rng.randint(20, 160), rng.randint(20, 160)
        col = rng.choice(palette)
        box = (x0, y0, min(x0 + w, inner[2]), min(y0 + h, inner[3]))
        (d.rectangle if rng.random() < 0.6 else d.ellipse)(box, fill=col)
    # Strong asymmetric cue: a large solid triangle in the TOP-LEFT quadrant only (same on every marker).
    q = border + round(px * 0.05)
    d.polygon([(q, q), (q + round(px * 0.28), q), (q, q + round(px * 0.28))], fill=(200, 30, 30))
    font = _font(round(px * 0.05))
    if letter != "A":
        # The marker's letter, large, in a box whose position depends on the seed (never centred, never symmetric).
        big = _font(round(px * 0.22))
        bx = border + round(px * rng.uniform(0.42, 0.56))
        by = border + round(px * rng.uniform(0.40, 0.52))
        bw, bh = round(px * 0.26), round(px * 0.28)
        d.rectangle((bx, by, bx + bw, by + bh), fill="black")
        d.rectangle((bx + 14, by + 14, bx + bw - 14, by + bh - 14), fill="white")
        d.text((bx + bw // 2, by + bh // 2), letter, fill="black", font=big, anchor="mm")
    for label, (x, y) in {"TL": (border + 10, border + 10), "TR": (px - border - 110, border + 10),
                          "BR": (px - border - 110, px - border - 100), "BL": (border + 10, px - border - 100)}.items():
        d.rectangle((x - 6, y - 6, x + 100, y + 86), fill="white")
        d.text((x, y), label, fill="black", font=font)
    return img


def seed_for(letter: str) -> int:
    return SEED_A if letter == "A" else SEED_A + 7919 * (LETTERS.index(letter))


def png_bytes(img: Image.Image) -> bytes:
    buf = io.BytesIO()
    img.save(buf, format="PNG", optimize=True)
    return buf.getvalue()


def pdf_bytes(img: Image.Image, letter: str) -> bytes:
    """A4 page with the square centred, a 100 mm scale bar and printing instructions (measure after printing!)."""
    a4 = (round(210 / 25.4 * DPI), round(297 / 25.4 * DPI))
    page = Image.new("RGB", a4, "white")
    off = ((a4[0] - px) // 2, round(40 / 25.4 * DPI))
    page.paste(img, off)
    pd = ImageDraw.Draw(page)
    bar_y = off[1] + px + round(15 / 25.4 * DPI)
    bar = round(100 / 25.4 * DPI)
    pd.rectangle((off[0], bar_y, off[0] + bar, bar_y + 20), fill="black")
    for mm in range(0, 101, 10):  # 10 mm ticks so a misprint is visible without a ruler
        x = off[0] + round(mm / 25.4 * DPI)
        pd.rectangle((x - 2, bar_y - (24 if mm % 50 == 0 else 12), x + 2, bar_y), fill="black")
    try:
        small = ImageFont.truetype("/System/Library/Fonts/Supplemental/Arial.ttf", 40)
    except OSError:
        small = ImageFont.load_default()
    lines = ["Scale bar: 100 mm (10 mm ticks). Print at 100 % (actual size). The black square should be 150 mm;",
             "MEASURE it with a ruler and enter the measured width in the app (Reference markers).",
             f"Namma Space reference marker {letter} (id namma-marker-{letter}; top-left = red triangle).",
             "Each id must appear only once per venue. Tape it flat; do not laminate with a glossy finish."]
    for i, text in enumerate(lines):
        pd.text((off[0], bar_y + 40 + 55 * i), text, fill="black", font=small)
    buf = io.BytesIO()
    page.save(buf, format="PDF", resolution=DPI, creationDate=FIXED_DATE, modDate=FIXED_DATE,
              title=f"namma-marker-{letter}", producer="capture-ios/markers/generate_marker.py")
    return buf.getvalue()


# ---- design checks -------------------------------------------------------------------------------------------

def _gray(img: Image.Image, n: int = 96) -> np.ndarray:
    g = np.asarray(img.convert("L").resize((n, n), Image.Resampling.BOX), dtype=np.float64)
    border = round(n * 0.08) + 1  # compare what ARKit tracks: the content inside the black border
    g = g[border:-border, border:-border]
    return (g - g.mean()) / (g.std() + 1e-12)


def _dihedral(a: np.ndarray) -> list[np.ndarray]:
    out = []
    for flip in (False, True):
        b = np.fliplr(a) if flip else a
        out += [np.rot90(b, k) for k in range(4)]
    return out  # out[0] is the identity


def _corr(a: np.ndarray, b: np.ndarray) -> float:
    return float((a * b).mean())


def texture_share(img: Image.Image) -> float:
    g = np.asarray(img.convert("L"), dtype=np.float64)
    gy, gx = np.gradient(g)
    return float((np.hypot(gx, gy) > 40).mean())


def design_checks(images: dict[str, Image.Image]) -> dict:
    grays = {k: _gray(v) for k, v in images.items()}
    out = {}
    for k, g in grays.items():
        self_corr = max(_corr(g, t) for t in _dihedral(g)[1:])
        pair = max((_corr(g, t) for o, h in grays.items() if o != k for t in _dihedral(h)), default=0.0)
        out[k] = {"asymmetry": round(self_corr, 4), "distinctness": round(pair, 4),
                  "texture": round(texture_share(images[k]), 4)}
    return out


def build() -> tuple[dict[str, bytes], dict]:
    images = {L: draw_marker(L, seed_for(L)) for L in LETTERS}
    files: dict[str, bytes] = {}
    for L, img in images.items():
        files[f"NammaCapture/Resources/namma-marker-{L}.png"] = png_bytes(img)
        if L != "A":
            files[f"markers/namma-marker-{L}-150mm.pdf"] = pdf_bytes(img, L)
    a = hashlib.sha256(files["NammaCapture/Resources/namma-marker-A.png"]).hexdigest()
    if a != A_SHA256:
        raise SystemExit(f"marker A changed ({a}); it must stay byte-identical to the M2 print")
    checks = design_checks(images)
    bad = [f"{k}: {v}" for k, v in checks.items() if v["asymmetry"] > MAX_SELF_CORRELATION
           or v["distinctness"] > MAX_PAIR_CORRELATION or v["texture"] < MIN_TEXTURE]
    if bad:
        raise SystemExit("design checks failed: " + "; ".join(bad))
    registry = {
        "version": 1,
        "description": "Namma Space reference markers. Generated by capture-ios/markers/generate_marker.py. Design "
                       "checks are image statistics only, not a measurement of ARKit tracking. The physical width "
                       "used for tracking is always the operator's measurement of the print.",
        "nominalWidthMetres": SIDE_MM / 1000, "dpi": DPI, "pixels": px,
        "limits": {"maxSelfCorrelation": MAX_SELF_CORRELATION, "maxPairCorrelation": MAX_PAIR_CORRELATION,
                   "minTexture": MIN_TEXTURE},
        "markers": [{"id": f"namma-marker-{L}", "imageName": f"namma-marker-{L}", "letter": L, "seed": seed_for(L),
                     "pdf": f"namma-marker-{L}-150mm.pdf",
                     "pngSha256": hashlib.sha256(files[f"NammaCapture/Resources/namma-marker-{L}.png"]).hexdigest(),
                     "design": checks[L]} for L in LETTERS],
    }
    files["markers/registry.json"] = (json.dumps(registry, indent=1) + "\n").encode()
    return files, registry


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--check", action="store_true", help="regenerate in memory and compare with the files on disk")
    args = ap.parse_args(argv)
    files, registry = build()
    root = HERE.parent
    if args.check:
        diff = [rel for rel, data in files.items() if not (root / rel).exists() or (root / rel).read_bytes() != data]
        print("marker set up to date" if not diff else "out of date: " + ", ".join(diff))
        return 1 if diff else 0
    for rel, data in files.items():
        (root / rel).write_bytes(data)
    for m in registry["markers"]:
        print(f"{m['id']}: asymmetry {m['design']['asymmetry']:.3f}  distinctness {m['design']['distinctness']:.3f}  "
              f"texture {m['design']['texture']:.3f}")
    print(f"{len(LETTERS)} markers {px}x{px} px = {SIDE_MM} mm at {DPI} dpi (marker A unchanged, its M2 PDF kept)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
