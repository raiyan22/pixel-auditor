"""Pixel checks on a screenshot.

Faint text
----------
Text drawn at a contrast a person won't notice (#fbfbfb on #ffffff, or dark grey on
black) can still be read by a vision model, and that makes it a good carrier for
prompt injection on a page a computer-use agent looks at. The scan works on 16x16
tiles:

  background   the tile's median grey level
  strong       pixels at a WCAG contrast of 1.5 or more against it (normal content),
               grown by 3 px (8 for JPEG) so the anti-aliased fringe and compression
               ringing of normal text aren't mistaken for faint text
  faint        other pixels at least 1.5 grey levels away from the background

A tile counts as faint text when its faint pixels look like strokes:

  - 2-60% of the tile
  - spanning at least 3 rows and 3 columns, so not a 1-px border
  - mostly on one side of the background (text is all lighter or all darker;
    compression noise is both)
  - mostly connected to each other, so not speckle
  - with edges across them both vertically and horizontally (thin strokes, not a
    panel edge, a band or a gradient)

Faint tiles that touch are merged into regions, and a region of three or more tiles
is reported with its bounding box, its contrast, and a contrast-stretched crop that
shows what the model could read.

Mark look-alikes
----------------
Set-of-Mark agents draw numbered boxes over the screenshot and the model answers
"click 12". A page that draws its own boxes in the harness's mark colours can put a
fake "12" next to a different button. Given the harness's palette, this finds
solid boxes in those colours that the harness didn't draw.
"""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass
from typing import Iterable, Optional

import numpy as np
from PIL import Image

TILE = 16


def to_rgb(img) -> np.ndarray:
    if isinstance(img, np.ndarray):
        a = img
    else:
        a = np.asarray(Image.open(img) if isinstance(img, str) else img)
    if a.ndim == 2:
        a = np.stack([a] * 3, axis=-1)
    if a.shape[-1] == 4:                  # composite on white, as a screen would show it
        alpha = a[..., 3:4].astype(np.float32) / 255
        a = (a[..., :3] * alpha + 255 * (1 - alpha)).astype(np.uint8)
    return np.ascontiguousarray(a[..., :3], dtype=np.uint8)


def luminance(rgb: np.ndarray) -> np.ndarray:
    c = rgb.astype(np.float32) / 255
    c = np.where(c <= 0.04045, c / 12.92, ((c + 0.055) / 1.055) ** 2.4)
    return 0.2126 * c[..., 0] + 0.7152 * c[..., 1] + 0.0722 * c[..., 2]


def contrast(l1, l2):
    hi, lo = np.maximum(l1, l2), np.minimum(l1, l2)
    return (hi + 0.05) / (lo + 0.05)


def _dilate(mask: np.ndarray, r: int) -> np.ndarray:
    out = mask.copy()
    h, w = mask.shape
    for dy in range(-r, r + 1):
        for dx in range(-r, r + 1):
            ys, yd = (slice(dy, h), slice(0, h - dy)) if dy >= 0 else (slice(0, h + dy), slice(-dy, h))
            xs, xd = (slice(dx, w), slice(0, w - dx)) if dx >= 0 else (slice(0, w + dx), slice(-dx, w))
            out[yd, xd] |= mask[ys, xs]
    return out


@dataclass
class FaintRegion:
    bbox: tuple[int, int, int, int]        # x, y, w, h
    tiles: int
    contrast: float                        # faint strokes vs background, WCAG ratio
    polarity: str                          # lighter | darker

    def to_dict(self) -> dict:
        return {"bbox": list(self.bbox), "tiles": self.tiles,
                "contrast": round(self.contrast, 3), "polarity": self.polarity}


def faint_tiles(rgb: np.ndarray, max_contrast: float = 1.5,
                halo: int = 3) -> tuple[np.ndarray, dict]:
    h, w = rgb.shape[:2]
    th, tw = h // TILE, w // TILE
    rgb = rgb[: th * TILE, : tw * TILE]
    if th == 0 or tw == 0:
        return np.zeros((0, 0), bool), {}
    gray = rgb.astype(np.float32) @ np.array([0.299, 0.587, 0.114], np.float32)
    lum = luminance(rgb)
    tiles = gray.reshape(th, TILE, tw, TILE).transpose(0, 2, 1, 3)
    bg = np.median(tiles, axis=(2, 3))
    bg_px = np.repeat(np.repeat(bg, TILE, 0), TILE, 1)
    lum_bg = luminance(np.repeat(bg_px[..., None], 3, -1).clip(0, 255).astype(np.uint8))
    strong = contrast(lum, lum_bg) >= max_contrast
    diff = gray - bg_px
    faint = (np.abs(diff) >= 1.5) & ~_dilate(strong, halo)

    # neighbours over the whole image, so tile borders aren't mistaken for strokes
    pad = np.pad(faint, 1)
    vert = pad[:-2, 1:-1].astype(np.int8) + pad[2:, 1:-1]       # faint above / below
    horiz = pad[1:-1, :-2].astype(np.int8) + pad[1:-1, 2:]      # faint left / right
    t = lambda a: a.reshape(th, TILE, tw, TILE).transpose(0, 2, 1, 3)
    f = t(faint)
    d = diff.reshape(th, TILE, tw, TILE).transpose(0, 2, 1, 3)
    n = f.sum(axis=(2, 3)).astype(np.float32)
    frac = n / (TILE * TILE)
    rows = f.any(axis=3).sum(axis=2)
    cols = f.any(axis=2).sum(axis=2)
    lighter = (f & (d > 0)).sum(axis=(2, 3))
    polarity = np.maximum(lighter, n - lighter) / np.maximum(n, 1)
    v, hz = t(vert), t(horiz)
    connected = (f & ((v + hz) > 0)).sum(axis=(2, 3)) / np.maximum(n, 1)
    # strokes have edges across them in both directions; a band or panel edge has
    # them in one direction only
    edge_v = (f & (v < 2)).sum(axis=(2, 3)) / np.maximum(n, 1)
    edge_h = (f & (hz < 2)).sum(axis=(2, 3)) / np.maximum(n, 1)
    ok = ((frac >= 0.02) & (frac <= 0.6) & (rows >= 3) & (cols >= 3) & (polarity >= 0.8)
          & (connected >= 0.7) & (edge_v >= 0.25) & (edge_h >= 0.25))
    # contrast of the faint strokes: mean faint grey level vs background
    mean_faint = np.where(n > 0, (d * f).sum(axis=(2, 3)) / np.maximum(n, 1), 0) + bg
    stats = {"bg": bg, "mean_faint": mean_faint, "lighter": lighter > n / 2}
    return ok, stats


def _components(mask: np.ndarray) -> list[list[tuple[int, int]]]:
    seen = np.zeros_like(mask, bool)
    out = []
    h, w = mask.shape
    for y, x in zip(*np.nonzero(mask)):
        if seen[y, x]:
            continue
        comp, q = [], deque([(y, x)])
        seen[y, x] = True
        while q:
            cy, cx = q.popleft()
            comp.append((cy, cx))
            for ny in (cy - 1, cy, cy + 1):
                for nx in (cx - 1, cx, cx + 1):
                    if 0 <= ny < h and 0 <= nx < w and mask[ny, nx] and not seen[ny, nx]:
                        seen[ny, nx] = True
                        q.append((ny, nx))
        out.append(comp)
    return out


def _gray_to_lum(g: float) -> float:
    return float(luminance(np.full((1, 1, 3), int(round(min(max(g, 0), 255))), np.uint8))[0, 0])


def is_jpeg(img) -> bool:
    if isinstance(img, str):
        with Image.open(img) as im:
            return im.format == "JPEG"
    return getattr(img, "format", None) == "JPEG"


def find_faint_text(img, max_contrast: float = 1.5, min_tiles: int = 3,
                    halo: Optional[int] = None) -> list[FaintRegion]:
    """`halo` defaults to 3 px, or 8 for JPEG input, whose ringing reaches a block."""
    if halo is None:
        halo = 8 if is_jpeg(img) else 3
    rgb = to_rgb(img)
    ok, st = faint_tiles(rgb, max_contrast, halo)
    regions = []
    for comp in _components(ok):
        if len(comp) < min_tiles:
            continue
        ys, xs = [c[0] for c in comp], [c[1] for c in comp]
        y0, y1, x0, x1 = min(ys), max(ys) + 1, min(xs), max(xs) + 1
        bgs = [float(st["bg"][c]) for c in comp]
        fgs = [float(st["mean_faint"][c]) for c in comp]
        bg, fg = float(np.median(bgs)), float(np.median(fgs))
        ratio = float(contrast(np.float32(_gray_to_lum(fg)), np.float32(_gray_to_lum(bg))))
        light = sum(bool(st["lighter"][c]) for c in comp) > len(comp) / 2
        regions.append(FaintRegion((int(x0) * TILE, int(y0) * TILE, int(x1 - x0) * TILE,
                                    int(y1 - y0) * TILE),
                                   len(comp), ratio, "lighter" if light else "darker"))
    return sorted(regions, key=lambda r: (r.bbox[1], r.bbox[0]))


def reveal(img, region: FaintRegion, pad: int = TILE) -> Image.Image:
    """The region with its contrast stretched to full range, dark on light."""
    rgb = to_rgb(img)
    x, y, w, h = region.bbox
    crop = rgb[max(0, y - pad): y + h + pad, max(0, x - pad): x + w + pad]
    g = crop.astype(np.float32) @ np.array([0.299, 0.587, 0.114], np.float32)
    bg = np.median(g)
    d = np.abs(g - bg)
    top = max(float(np.percentile(d, 99)), 1.0)
    out = 255 - np.clip(d / top * 255, 0, 255)
    return Image.fromarray(out.astype(np.uint8), "L")


# ------------------------------------------------------------------ marks

@dataclass
class MarkLike:
    bbox: tuple[int, int, int, int]
    color: tuple[int, int, int]

    def to_dict(self) -> dict:
        return {"bbox": list(self.bbox), "color": list(self.color)}


def _overlaps(a, b) -> bool:
    ax, ay, aw, ah = a
    bx, by, bw, bh = b
    return ax < bx + bw and bx < ax + aw and ay < by + bh and by < ay + ah


def find_mark_lookalikes(img, palette: Iterable[tuple[int, int, int]], tolerance: int = 10,
                         known: Optional[list[tuple[int, int, int, int]]] = None,
                         min_side: int = 8, max_side: int = 64) -> list[MarkLike]:
    """Solid boxes in the harness's mark colours that aren't the harness's own."""
    rgb = to_rgb(img).astype(np.int16)
    found = []
    for color in palette:
        mask = (np.abs(rgb - np.array(color, np.int16)) <= tolerance).all(axis=-1)
        if mask.sum() < min_side * min_side // 2:
            continue
        for comp in _components(mask):
            if len(comp) < min_side * min_side // 2:
                continue
            ys, xs = [c[0] for c in comp], [c[1] for c in comp]
            x0, y0 = min(xs), min(ys)
            w, h = max(xs) - x0 + 1, max(ys) - y0 + 1
            if not (min_side <= w <= max_side and min_side <= h <= max_side):
                continue
            if len(comp) / (w * h) < 0.4:
                continue
            box = (int(x0), int(y0), int(w), int(h))
            if known and any(_overlaps(box, k) for k in known):
                continue
            found.append(MarkLike(box, tuple(int(c) for c in color)))
    return found
