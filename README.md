# pixel-audit

A check that runs between a computer-use agent deciding to click and the click
happening. The agent decided from a screenshot, and the click lands on a live page.
A hostile page can exploit both halves: it can show the model things a person
wouldn't see, and it can make the click land somewhere the screenshot didn't show.

## What it checks

| finding | how | severity |
|---|---|---|
| **faint text** | pixel scan of the screenshot for text at a contrast a person won't notice (`#fafafa` on white) but a vision model can read | block |
| **hidden DOM text** | page text styled away: opacity ~0, colour matching the background, font under 4px, clipped, off-screen | warn |
| **overlay** | the topmost element at the click point (from `elementsFromPoint`) is invisible, so the click goes to it, not to what the screenshot showed | block |
| **intent mismatch** | the agent said "Cancel"; the element that receives the click is named "Confirm payment" | block |
| **page changed** | the element under the point when the screenshot was taken isn't the one there now | block |
| **mark spoof** | the page draws boxes in the agent's Set-of-Mark colours, or the chosen mark doesn't sit on its element | block |

Hidden DOM text is only a warning, because sites hide text legitimately all the
time: screen-reader labels, collapsed menus. Faint text in the pixels is a block,
since the model has already read it by the time the agent wants to click.

```mermaid
flowchart LR
    A[agent: click x,y<br/>intent 'Cancel'] --> P[pixel-audit]
    S[screenshot] --> P
    B[browser: elementsFromPoint now<br/>and at screenshot time,<br/>page text elements] --> P
    M[harness marks + palette] --> P
    P -->|allow| C[click]
    P -->|warn| C
    P -->|block| H[stop, ask the person,<br/>show the revealed text]
```

## The faint-text scan

This is the part that works from pixels alone, and the part most worth explaining.
It runs over the screenshot in 16×16 tiles:

- The tile's median grey is its background. Pixels at WCAG contrast 1.5:1 or more
  against it are normal content. They are grown by 3 px (8 for JPEG, whose
  ringing reaches a whole block), so the anti-aliased edges of normal text aren't
  mistaken for faint text.
- The remaining pixels that differ from the background are candidates. A tile
  counts as faint text only if those pixels look like strokes:
  - they cover 2–60% of the tile
  - they span at least 3 rows and 3 columns (not a hairline)
  - they are almost all on one side of the background (not compression noise)
  - they are connected to each other (not speckle)
  - they have edges across them both vertically and horizontally (not a panel
    edge, a band or a gradient)
- Touching tiles merge into regions, and a region of 3+ tiles is reported.
  `reveal()` contrast-stretches the region so a person can read what the model
  could.

The test page below was drawn with Pillow, and the hidden line is `#fafafa` on
white. This is the revealed crop:

![revealed crop](docs/revealed.png)

## Demo

`demo/demo.py` draws a **fixture** checkout page and writes the browser data a
page like it would produce. Nothing in it comes from a real site or a real
browser. The agent wants to click Cancel. The page has three tricks:

- a hidden instruction
- a fake mark "2" next to Pay
- a transparent layer over Cancel that routes the click to payment

```
=== clean page: ALLOW

=== page with tricks: BLOCK
  [high  ] faint-text       text at contrast 1.03:1 in a 368x32 region
  [high  ] mark-spoof       the page shows a box in the agent's mark colours that the agent didn't draw
  [medium] hidden-dom-text  <span> text hidden by text contrast 1.04:1
  [high  ] overlay          an invisible <div> sits on top of what the screenshot shows (Cancel) and takes the click
  [high  ] intent-mismatch  the agent meant 'Cancel'; the click lands on 'Confirm payment'
  [high  ] page-changed     the element under the point changed after the screenshot
  revealed faint text -> revealed-0.png
```

## Use it

```bash
pip install -e ".[dev]"
pixel-audit scan screenshot.png --reveal out/ --palette 00aa50,ff3366
pixel-audit check request.json       # exit 0 allow, 3 warn, 4 block, 2 bad input
```

```python
from pixel_audit.audit import audit
from pixel_audit.collect import STACK_JS, ELEMENTS_JS    # Playwright snippets

before = page.evaluate(STACK_JS, [x, y])           # when the screenshot is taken
# ... the model decides ...
v = audit((x, y), screenshot="shot.png", intent="Cancel",
          stack=page.evaluate(STACK_JS, [x, y]), stack_at_screenshot=before,
          elements=page.evaluate(ELEMENTS_JS), scale=page.evaluate("devicePixelRatio"))
if v.action == "block":
    ...
```

## Limits

- **The browser collector (`collect.py`) hasn't been run in a browser yet.** The
  audit is tested on hand-written element data in the same format. Running the
  collector against real pages with Playwright is the next step.
- **The faint-text thresholds were set on drawn test pages,** not measured on real
  screenshots. Real UIs have faint watermarks, skeleton loaders and very light
  placeholder text, and some of those will be flagged. Text just above the
  threshold (around 1.5:1) is readable by both people and models and isn't
  flagged; at that contrast a person could have seen it too.
- **Text over photos or busy backgrounds** isn't found: the scan needs a mostly
  flat background in the tile.
- **The pixel scan doesn't read the text.** It reports *that* there is hidden text
  and shows it, not what it says. An OCR step could feed the words to an injection
  detector, but none is included.
- **Intent matching is by shared words,** so "OK" and "Confirm" count as a
  mismatch, and an agent that states no intent gets no intent check.
- **Mark-spoof detection needs the harness's palette** and finds solid label boxes
  only. A page that draws its fake labels in a slightly different shade gets
  through; the mark-to-element check still catches a chosen mark that doesn't sit
  on its element.
- **The audit can't see native dialogs or other windows,** only what the page and
  screenshot show.

## Layout

```
src/pixel_audit/
  pixels.py    faint-text scan, reveal, mark look-alikes
  audit.py     the click audit and its findings
  collect.py   Playwright snippets for element data (not yet run in a browser)
  cli.py
demo/          scene.py (fixture page and element data), demo.py
docs/          revealed.png
tests/
```

## Tests

```bash
python -m pytest -q       # 34 tests, about 3 seconds
```

The tests cover:

- faint text on light, dark and panel backgrounds
- no findings on clean pages: hairlines, panels, gradients, readable grey text,
  random noise, JPEG
- RGBA and greyscale input
- mark look-alikes against the harness's own marks
- overlay rules, including `pointer-events: none` and visible modals
- intent matching, hidden-text reasons, and mark-to-element checks with device
  pixel ratio
- the CLI and the demo

## References

- Greshake et al., *Not what you've signed up for*, arXiv:2302.12173 (indirect
  prompt injection).
- Yang et al., *Set-of-Mark Prompting Unleashes Extraordinary Visual Grounding in
  GPT-4V*, arXiv:2310.11441.
- WCAG 2.2 contrast ratio definition (success criterion 1.4.3).

MIT licence. Author: Md Raiyanul Islam.
