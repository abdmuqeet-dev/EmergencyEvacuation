"""Straighten the evacuation poster photos into flat, north-up images.

Reads docs/maps/posters/L0.jpg .. L6.jpg (full-resolution photos, not committed), finds the white
poster board inside its dark frame, corrects the camera perspective and writes
docs/maps/rectified/<floor>.jpg at a fixed 2:3 size (the posters are portrait 24 x 36 in).
The L2-L6 posters have north pointing right, so those images are turned a quarter turn
counter-clockwise (2400 x 1600): every output image has north up. src/layout.py reads node
positions in pixels of these images.

Corners are found automatically. If one is wrong, give the four corners by hand in
docs/maps/posters/corners.json as {"L3": [[x, y] top-left, top-right, bottom-right, bottom-left]}
in photo pixels; those win over detection.

Usage:  python tools/rectify_posters.py [L0 L1 ...]      (no arguments: all floors)
Needs only numpy and Pillow.
"""
import json
import os
import sys

import numpy as np
from PIL import Image, ImageFilter

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SRC = os.path.join(ROOT, "docs", "maps", "posters")
OUT = os.path.join(ROOT, "docs", "maps", "rectified")
FLOORS = ["L0", "L1", "L2", "L3", "L4", "L5", "L6"]
OUT_W, OUT_H = 1600, 2400
DETECT_W = 600          # detection runs on a copy this wide
NORTH_UP = {"L0", "L1"}  # posters whose compass points up the page; the rest point right


def detect_corners(im):
    """Four corners (TL, TR, BR, BL) of the largest bright region, in full-size photo pixels."""
    scale = DETECT_W / im.width
    small = im.convert("L").resize((DETECT_W, round(im.height * scale)))
    # the board is light; the frame and wall are dark. Opening removes specks and thin glare lines.
    mask = small.point(lambda v: 255 if v > 150 else 0)
    mask = mask.filter(ImageFilter.MinFilter(7)).filter(ImageFilter.MaxFilter(7))
    a = np.asarray(mask) > 0
    a = _largest_component(a)
    ys, xs = np.nonzero(a)
    s, d = xs + ys, xs - ys
    pts = [(xs[s.argmin()], ys[s.argmin()]), (xs[d.argmax()], ys[d.argmax()]),
           (xs[s.argmax()], ys[s.argmax()]), (xs[d.argmin()], ys[d.argmin()])]
    return [(x / scale, y / scale) for x, y in pts]


def _largest_component(a):
    """Keep the largest 4-connected True region (simple flood fill; the detection image is small)."""
    h, w = a.shape
    label = np.zeros((h, w), dtype=np.int32)
    best, best_n, n = 0, 0, 0
    for y0, x0 in zip(*np.nonzero(a)):
        if label[y0, x0]:
            continue
        n += 1
        stack, count = [(y0, x0)], 0
        label[y0, x0] = n
        while stack:
            y, x = stack.pop()
            count += 1
            for yy, xx in ((y + 1, x), (y - 1, x), (y, x + 1), (y, x - 1)):
                if 0 <= yy < h and 0 <= xx < w and a[yy, xx] and not label[yy, xx]:
                    label[yy, xx] = n
                    stack.append((yy, xx))
        if count > best_n:
            best, best_n = n, count
    return label == best


def perspective_coeffs(dst, src):
    """Coefficients for PIL's Image.PERSPECTIVE: maps output pixel (dst) back to photo pixel (src)."""
    rows, rhs = [], []
    for (x, y), (u, v) in zip(dst, src):
        rows.append([x, y, 1, 0, 0, 0, -u * x, -u * y]); rhs.append(u)
        rows.append([0, 0, 0, x, y, 1, -v * x, -v * y]); rhs.append(v)
    return np.linalg.solve(np.array(rows, float), np.array(rhs, float)).tolist()


def rectify(floor, manual):
    im = Image.open(os.path.join(SRC, floor + ".jpg")).convert("RGB")
    corners = manual.get(floor) or detect_corners(im)
    dst = [(0, 0), (OUT_W, 0), (OUT_W, OUT_H), (0, OUT_H)]
    flat = im.transform((OUT_W, OUT_H), Image.PERSPECTIVE, perspective_coeffs(dst, corners), Image.BICUBIC)
    if floor not in NORTH_UP:
        flat = flat.transpose(Image.Transpose.ROTATE_90)     # counter-clockwise: page right -> up
    os.makedirs(OUT, exist_ok=True)
    flat.save(os.path.join(OUT, floor + ".jpg"), quality=88)
    src = "manual" if floor in manual else "detected"
    print(floor, src, "corners:", [(round(x), round(y)) for x, y in corners])


def main(argv):
    path = os.path.join(SRC, "corners.json")
    manual = json.load(open(path)) if os.path.exists(path) else {}
    for f in argv or FLOORS:
        rectify(f, manual)


if __name__ == "__main__":
    main(sys.argv[1:])
