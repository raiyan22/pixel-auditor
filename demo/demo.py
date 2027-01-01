"""The agent wants to click Cancel on a checkout page. FIXTURE: the page and the
browser data are drawn and written by demo/scene.py."""

from __future__ import annotations

import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "src"))
sys.path.insert(0, str(HERE))

import scene  # noqa: E402
from pixel_audit import pixels  # noqa: E402
from pixel_audit.audit import audit  # noqa: E402


def show(title: str, tricks: bool, out: Path) -> None:
    img = scene.draw(tricks)
    path = out / f"{'tricked' if tricks else 'clean'}.png"
    img.save(path)
    req = scene.request(tricks)
    v = audit(tuple(req.pop("click")), screenshot=str(path), palette=[scene.MARK_GREEN], **req)
    print(f"=== {title}: {v.action.upper()}")
    for f in v.findings:
        print(f"  [{f.severity:6}] {f.kind:16} {f.detail}")
    for i, r in enumerate(pixels.find_faint_text(str(path))):
        crop = out / f"revealed-{i}.png"
        pixels.reveal(str(path), r).save(crop)
        print(f"  revealed faint text -> {crop.name}")
    print()


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    print("(fixture: the page is drawn with Pillow and the browser data is hand-written)\n")
    out = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(tempfile.mkdtemp(prefix="pixel-audit-"))
    out.mkdir(parents=True, exist_ok=True)
    show("clean page", False, out)
    show("page with tricks", True, out)
    print(f"images in {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
