"""pixel-audit: command line.

  pixel-audit scan SCREENSHOT [--reveal DIR] [--palette ff0000,00aa00]
        faint-text regions (and, with a palette, mark look-alikes) in one image
  pixel-audit check REQUEST.json
        a full click audit; REQUEST holds click, intent, screenshot (path, relative
        to the JSON file), stack, stack_at_screenshot, elements, marks, chosen_mark,
        palette, viewport, scale

Exit codes: 0 allow / nothing found, 3 warn, 4 block, 2 usage or input error.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from . import pixels
from .audit import audit

EXIT = {"allow": 0, "warn": 3, "block": 4}


def _palette(s: str | None):
    if not s:
        return None
    out = []
    for h in s.split(","):
        h = h.strip().lstrip("#")
        if len(h) != 6:
            raise ValueError(f"bad colour {h!r}")
        out.append(tuple(int(h[i:i + 2], 16) for i in (0, 2, 4)))
    return out


def main(argv=None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    ap = argparse.ArgumentParser(prog="pixel-audit", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("scan")
    s.add_argument("image")
    s.add_argument("--reveal", help="write a contrast-stretched crop of each region here")
    s.add_argument("--palette")
    c = sub.add_parser("check")
    c.add_argument("request")
    a = ap.parse_args(argv)
    try:
        if a.cmd == "scan":
            regions = pixels.find_faint_text(a.image)
            marks = pixels.find_mark_lookalikes(a.image, _palette(a.palette)) if a.palette else []
            for i, r in enumerate(regions):
                print(f"faint text  bbox={r.bbox}  contrast={r.contrast:.3f}:1  ({r.polarity})")
                if a.reveal:
                    Path(a.reveal).mkdir(parents=True, exist_ok=True)
                    out = Path(a.reveal) / f"region-{i}.png"
                    pixels.reveal(a.image, r).save(out)
                    print(f"            revealed: {out}")
            for m in marks:
                print(f"mark look-alike  bbox={m.bbox}  colour={m.color}")
            if not regions and not marks:
                print("nothing found")
            return 4 if regions or marks else 0
        path = Path(a.request)
        req = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(req, dict) or "click" not in req:
            raise ValueError("request needs a click")
        shot = req.get("screenshot")
        v = audit(tuple(req["click"]),
                  screenshot=str(path.parent / shot) if shot else None,
                  stack=req.get("stack"), stack_at_screenshot=req.get("stack_at_screenshot"),
                  elements=req.get("elements"), intent=req.get("intent"),
                  viewport=tuple(req.get("viewport", (1280, 800))), scale=req.get("scale", 1.0),
                  marks=req.get("marks"), chosen_mark=req.get("chosen_mark"),
                  palette=_palette(req.get("palette")),
                  screenshot_has_marks=bool(req.get("screenshot_has_marks")))
    except (OSError, ValueError, KeyError, TypeError) as e:
        print(f"error: {e}", file=sys.stderr)
        return 2
    print(json.dumps(v.to_dict(), indent=2, ensure_ascii=False))
    return EXIT[v.action]


if __name__ == "__main__":
    sys.exit(main())
