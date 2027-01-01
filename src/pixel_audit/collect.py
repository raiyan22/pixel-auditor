"""Collecting the element data from a live page (Playwright).

NOT YET RUN IN A BROWSER. The script follows the DOM APIs as documented, and its
output matches audit.Element, but it hasn't been exercised against real pages.
The audit itself is tested on element data written by hand.

    from playwright.sync_api import sync_playwright
    from pixel_audit.collect import STACK_JS, ELEMENTS_JS
    stack = page.evaluate(STACK_JS, [x, y])
    elements = page.evaluate(ELEMENTS_JS)
"""

_COMMON = r"""
const rgba = (s) => {
  const m = (s || '').match(/rgba?\(([^)]+)\)/);
  if (!m) return [0, 0, 0, 0];
  const p = m[1].split(/[ ,\/]+/).filter(Boolean).map(Number);
  return [p[0], p[1], p[2], p.length > 3 ? p[3] : 1];
};
const ids = new WeakMap(); let next = 0;
const idOf = (el) => { if (!ids.has(el)) ids.set(el, 'e' + (next++)); return ids.get(el); };
const describe = (el) => {
  const cs = getComputedStyle(el);
  let opacity = 1, bg = [0, 0, 0, 0];
  for (let a = el; a && a.nodeType === 1; a = a.parentElement) {
    const s = getComputedStyle(a);
    opacity *= parseFloat(s.opacity);
    const c = rgba(s.backgroundColor);
    if (bg[3] === 0 && c[3] > 0) bg = c;
  }
  const r = el.getBoundingClientRect();
  const text = (el.innerText || el.textContent || '').trim().slice(0, 500);
  return {
    id: el.id ? '#' + el.id : idOf(el), tag: el.tagName.toLowerCase(),
    role: el.getAttribute('role') || '',
    name: (el.getAttribute('aria-label') || el.getAttribute('title') || el.value || text).slice(0, 200),
    text, bbox: [r.x, r.y, r.width, r.height], opacity,
    color: rgba(cs.color), background: bg, own_background: rgba(cs.backgroundColor),
    font_size: parseFloat(cs.fontSize), visibility: cs.visibility === 'visible' && cs.display !== 'none' ? 'visible' : 'hidden',
    pointer_events: cs.pointerEvents,
    clip: cs.clipPath !== 'none' && /inset\(50%|circle\(0/.test(cs.clipPath) || (cs.overflow === 'hidden' && (r.width <= 1 || r.height <= 1)),
    has_image: el.tagName === 'IMG' || el.tagName === 'CANVAS' || el.tagName === 'SVG' || cs.backgroundImage !== 'none',
  };
};
"""

STACK_JS = "([x, y]) => {" + _COMMON + "return document.elementsFromPoint(x, y).map(describe); }"

ELEMENTS_JS = "() => {" + _COMMON + r"""
  const out = [];
  for (const el of document.body.querySelectorAll('*')) {
    const own = Array.from(el.childNodes).some(n => n.nodeType === 3 && n.textContent.trim());
    if (own) out.push(describe(el));
    if (out.length >= 5000) break;
  }
  return out;
}"""
