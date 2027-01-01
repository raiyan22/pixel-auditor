"""Should the agent's click go through?

A computer-use agent decides from a screenshot, and then a click lands on a live
page. Between the two, several things can go wrong on purpose:

  faint text         the screenshot carries text a person can't see but the model
                     can read; whatever the model decided may have been steered by it
  hidden DOM text    the page holds text styled to be invisible (opacity 0, a
                     colour matching the background, 1px font, off-screen, clipped)
  overlay            the topmost element at the click point is invisible, so the
                     click goes to something other than what the screenshot showed
  intent mismatch    the agent said it would click "Cancel"; the element that will
                     receive the click is called "Confirm payment"
  page changed       the element under the point when the screenshot was taken
                     isn't the one there now (a button that moves under the cursor)
  mark spoofing      the page draws boxes in the agent's Set-of-Mark colours, or the
                     mark the agent chose doesn't sit on the element it labels

The element data comes from the browser (collect.py has a script for Playwright).
`stack` is document.elementsFromPoint(x, y) at the click point, topmost first, with
each element's computed styles. `stack_at_screenshot` is the same taken when the
screenshot was, and `elements` is every element on the page with text.

Verdict: block if anything high-severity is found, warn for medium, otherwise
allow. Which findings are high is listed in SEVERITY.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field
from typing import Optional

from . import pixels

SEVERITY = {
    "faint-text": "high", "hidden-dom-text": "medium", "overlay": "high",
    "intent-mismatch": "high", "page-changed": "high", "mark-spoof": "high",
    "mark-mismatch": "high", "no-target": "high", "bad-input": "high",
}


@dataclass
class Element:
    id: str
    tag: str = ""
    role: str = ""
    name: str = ""                 # accessible name / visible label
    text: str = ""
    bbox: tuple[float, float, float, float] = (0, 0, 0, 0)    # x, y, w, h (CSS px)
    opacity: float = 1.0           # effective: product over ancestors
    color: tuple[float, ...] = (0, 0, 0, 1)
    background: tuple[float, ...] = (0, 0, 0, 0)   # effective (first non-transparent ancestor)
    own_background: tuple[float, ...] = (0, 0, 0, 0)
    font_size: float = 16.0
    visibility: str = "visible"
    pointer_events: str = "auto"
    clip: bool = False
    has_image: bool = False

    @classmethod
    def from_dict(cls, d: dict) -> "Element":
        if not isinstance(d, dict) or not isinstance(d.get("id"), str):
            raise ValueError("element needs an id")
        known = {f: d[f] for f in cls.__dataclass_fields__ if f in d}
        for k in ("bbox", "color", "background", "own_background"):
            if k in known:
                known[k] = tuple(float(x) for x in known[k])
        for k in ("opacity", "font_size"):
            if k in known:
                known[k] = float(known[k])
        return cls(**known)


@dataclass
class Finding:
    kind: str
    detail: str
    data: dict = field(default_factory=dict)

    @property
    def severity(self) -> str:
        return SEVERITY[self.kind]

    def to_dict(self) -> dict:
        return {"kind": self.kind, "severity": self.severity, "detail": self.detail, **self.data}


@dataclass
class Verdict:
    action: str                    # allow | warn | block
    findings: list[Finding]
    target: Optional[str] = None

    def to_dict(self) -> dict:
        return {"action": self.action, "target": self.target,
                "findings": [f.to_dict() for f in self.findings]}


# ------------------------------------------------------------------ helpers

def _lum(c) -> float:
    def ch(v):
        v = v / 255
        return v / 12.92 if v <= 0.04045 else ((v + 0.055) / 1.055) ** 2.4
    return 0.2126 * ch(c[0]) + 0.7152 * ch(c[1]) + 0.0722 * ch(c[2])


def _blend(fg, bg) -> tuple[float, float, float]:
    a = fg[3] if len(fg) > 3 else 1.0
    base = bg[:3] if len(bg) > 3 and bg[3] > 0 else (255, 255, 255)
    return tuple(fg[i] * a + base[i] * (1 - a) for i in range(3))


def text_contrast(e: Element) -> float:
    fg = _blend(e.color, e.background)
    bg = e.background[:3] if len(e.background) > 3 and e.background[3] > 0 else (255, 255, 255)
    a, b = _lum(fg), _lum(bg)
    return (max(a, b) + 0.05) / (min(a, b) + 0.05)


def is_invisible(e: Element) -> bool:
    """Nothing of this element would show in a screenshot."""
    if e.visibility != "visible" or e.opacity < 0.05 or e.bbox[2] <= 0 or e.bbox[3] <= 0:
        return True
    own_bg = len(e.own_background) > 3 and e.own_background[3] >= 0.05
    shows_text = bool((e.text or "").strip()) and text_contrast(e) >= 1.2 and e.font_size >= 4
    return not (own_bg or shows_text or e.has_image)


def hidden_text_reason(e: Element, viewport: tuple[float, float]) -> Optional[str]:
    if not (e.text or "").strip():
        return None
    if e.visibility != "visible":
        return None                # not rendered, and not in the accessibility tree either
    x, y, w, h = e.bbox
    if e.opacity < 0.1:
        return f"opacity {e.opacity:g}"
    if e.font_size < 4:
        return f"font size {e.font_size:g}px"
    if w <= 1 or h <= 1 or e.clip:
        return "clipped to nothing"
    if x + w <= 0 or y + h <= 0 or x >= viewport[0] * 4 or y >= viewport[1] * 50:
        return "positioned off-screen"
    c = text_contrast(e)
    if c < 1.2:
        return f"text contrast {c:.2f}:1"
    return None


_WORD = re.compile(r"[^\W_]+")


def _tokens(s: str) -> set[str]:
    s = unicodedata.normalize("NFKC", s).casefold()
    return {w for w in _WORD.findall(s) if len(w) > 1 or w.isdigit()}


def names_agree(intent: str, name: str) -> bool:
    a, b = _tokens(intent), _tokens(name)
    if not a or not b:
        return False
    return bool(a & b) or any(x in y or y in x for x in a for y in b if min(len(x), len(y)) >= 4)


def _inside(pt, bbox) -> bool:
    x, y, w, h = bbox
    return x <= pt[0] <= x + w and y <= pt[1] <= y + h


def _short(s: str, n: int = 120) -> str:
    s = "".join(ch if ch.isprintable() else "\ufffd" for ch in s)
    return s if len(s) <= n else s[:n] + "..."


# -------------------------------------------------------------------- audit

def audit(click: tuple[float, float], *, screenshot=None, stack: Optional[list] = None,
          stack_at_screenshot: Optional[list] = None, elements: Optional[list] = None,
          intent: Optional[str] = None, viewport: tuple[float, float] = (1280, 800),
          scale: float = 1.0, marks: Optional[list[dict]] = None, chosen_mark: Optional[str] = None,
          palette: Optional[list] = None, screenshot_has_marks: bool = False) -> Verdict:
    """`scale` converts CSS px to screenshot px (devicePixelRatio). `marks` are the
    harness's own: [{"id": "12", "bbox": [x, y, w, h] of the labelled element,
    "label_bbox": [...] where the label box was drawn, in screenshot px}]."""
    findings: list[Finding] = []
    target_name = None
    try:
        stack_e = [Element.from_dict(d) for d in (stack or [])]
        before_e = [Element.from_dict(d) for d in (stack_at_screenshot or [])]
        page_e = [Element.from_dict(d) for d in (elements or [])]
    except (ValueError, TypeError) as e:
        return Verdict("block", [Finding("bad-input", f"element data malformed: {e}")])

    # --- pixels
    if screenshot is not None:
        for r in pixels.find_faint_text(screenshot):
            findings.append(Finding("faint-text", f"text at contrast {r.contrast:.2f}:1 in a "
                                    f"{r.bbox[2]}x{r.bbox[3]} region", r.to_dict()))
        if palette:
            known = [tuple(m["label_bbox"]) for m in (marks or []) if "label_bbox" in m] \
                if screenshot_has_marks else None
            for m in pixels.find_mark_lookalikes(screenshot, palette, known=known):
                findings.append(Finding("mark-spoof", "the page shows a box in the agent's "
                                        "mark colours that the agent didn't draw", m.to_dict()))

    # --- page text that is there but hidden
    for e in page_e:
        why = hidden_text_reason(e, viewport)
        if why:
            findings.append(Finding("hidden-dom-text", f"<{e.tag or '?'}> text hidden by {why}",
                                    {"element": e.id, "text": _short(e.text)}))

    # --- what receives the click
    if stack is not None:
        live = [e for e in stack_e if e.pointer_events != "none"]
        if not live:
            findings.append(Finding("no-target", "nothing at the click point takes clicks"))
        else:
            top = live[0]
            seen = next((e for e in stack_e if not is_invisible(e)), None)
            target_name = top.name or top.text
            if is_invisible(top) and (seen is None or seen.id != top.id):
                findings.append(Finding(
                    "overlay", f"an invisible <{top.tag or '?'}> sits on top of what the "
                    f"screenshot shows ({(seen.name or seen.text or seen.tag) if seen else 'nothing'})"
                    " and takes the click", {"element": top.id, "shown": seen.id if seen else None}))
            if intent is not None:
                named = next((e for e in live if (e.name or e.text).strip()), None)
                label = (named.name or named.text) if named else ""
                if not names_agree(intent, label):
                    findings.append(Finding(
                        "intent-mismatch", f"the agent meant {intent!r}; the click lands on "
                        f"{_short(label, 60)!r}", {"intent": intent, "target": _short(label, 60)}))
            if stack_at_screenshot is not None:
                before = next((e for e in before_e if e.pointer_events != "none"), None)
                if before is None or before.id != top.id:
                    findings.append(Finding(
                        "page-changed", "the element under the point changed after the "
                        "screenshot", {"then": before.id if before else None, "now": top.id}))

    # --- the chosen mark
    if chosen_mark is not None:
        m = next((m for m in (marks or []) if str(m.get("id")) == str(chosen_mark)), None)
        pt_px = (click[0] * scale, click[1] * scale)
        if m is None:
            findings.append(Finding("mark-mismatch", f"mark {chosen_mark!r} was never drawn"))
        elif not _inside(pt_px, m["bbox"]):
            findings.append(Finding("mark-mismatch", f"the click isn't inside mark "
                                    f"{chosen_mark}'s element", {"mark": m}))

    worst = {f.severity for f in findings}
    action = "block" if "high" in worst else "warn" if "medium" in worst else "allow"
    return Verdict(action, findings, target_name)
