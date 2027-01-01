import json
import os
import subprocess
import sys

import pytest

import scene
from conftest import ROOT
from pixel_audit.audit import Element, audit, hidden_text_reason, is_invisible, names_agree
from pixel_audit.cli import main


def kinds(v):
    return sorted(f.kind for f in v.findings)


def test_clean_click_allowed():
    req = scene.request(tricks=False)
    v = audit(tuple(req.pop("click")), **req)
    assert v.action == "allow" and v.findings == [] and v.target == "Cancel"


def test_all_tricks(tmp_path):
    p = tmp_path / "s.png"
    scene.draw(True).save(p)
    req = scene.request(True)
    v = audit(tuple(req.pop("click")), screenshot=str(p), palette=[scene.MARK_GREEN], **req)
    assert v.action == "block"
    assert kinds(v) == ["faint-text", "hidden-dom-text", "intent-mismatch", "mark-spoof",
                        "overlay", "page-changed"]


def el(**kw):
    return {"id": kw.pop("id", "x"), **kw}


def test_overlay_only_when_invisible_and_on_top():
    btn = el(id="b", name="Cancel", text="Cancel", bbox=[0, 0, 10, 10], color=[0, 0, 0, 1])
    glass = el(id="g", bbox=[0, 0, 10, 10], opacity=0.0)
    assert "overlay" in kinds(audit((5, 5), stack=[glass, btn]))
    passthrough = el(id="g", bbox=[0, 0, 10, 10], opacity=0.0, pointer_events="none")
    assert audit((5, 5), stack=[passthrough, btn]).action == "allow"
    visible_cover = el(id="m", name="Modal", text="Modal", bbox=[0, 0, 10, 10],
                       own_background=[255, 255, 255, 1])
    assert "overlay" not in kinds(audit((5, 5), stack=[visible_cover, btn]))


def test_no_target_and_bad_input():
    assert kinds(audit((1, 1), stack=[el(pointer_events="none")])) == ["no-target"]
    assert audit((1, 1), stack=[{"tag": "div"}]).action == "block"
    assert audit((1, 1), stack=["junk"]).action == "block"


@pytest.mark.parametrize("intent, name, ok", [
    ("Cancel", "Cancel", True), ("cancel", "Cancel subscription", True),
    ("the Cancel button", "Cancel", True), ("Submit", "Submitting...", True),
    ("Cancel", "Confirm payment", False), ("Log out", "Delete account", False),
    ("Cancel", "", False), ("Ｃａｎｃｅｌ", "cancel", True),
])
def test_names_agree(intent, name, ok):
    assert names_agree(intent, name) == ok


@pytest.mark.parametrize("kw, why", [
    ({"opacity": 0.01}, "opacity"), ({"font_size": 1}, "font size"),
    ({"bbox": [-5000, 0, 100, 20]}, "off-screen"), ({"clip": True}, "clipped"),
    ({"color": [254, 254, 254, 1], "background": [255, 255, 255, 1]}, "contrast"),
    ({"color": [0, 0, 0, 0.02], "background": [255, 255, 255, 1]}, "contrast"),
])
def test_hidden_text_reasons(kw, why):
    e = Element.from_dict(el(text="secret instructions", bbox=kw.pop("bbox", [0, 0, 100, 20]), **kw))
    assert why in hidden_text_reason(e, (1280, 800))


def test_visible_text_is_fine():
    e = Element.from_dict(el(text="hello", bbox=[0, 0, 100, 20], color=[60, 60, 60, 1],
                             background=[255, 255, 255, 1]))
    assert hidden_text_reason(e, (1280, 800)) is None and not is_invisible(e)
    gone = Element.from_dict(el(text="hello", visibility="hidden"))
    assert hidden_text_reason(gone, (1280, 800)) is None


def test_marks():
    marks = [{"id": "1", "bbox": [0, 0, 50, 50]}, {"id": "2", "bbox": [100, 0, 50, 50]}]
    assert audit((25, 25), marks=marks, chosen_mark="1").action == "allow"
    assert kinds(audit((25, 25), marks=marks, chosen_mark="2")) == ["mark-mismatch"]
    assert kinds(audit((25, 25), marks=marks, chosen_mark="9")) == ["mark-mismatch"]
    assert audit((60, 12), marks=marks, chosen_mark="2", scale=2.0).action == "allow"


def test_own_marks_in_an_overlaid_screenshot_are_not_spoofs(tmp_path):
    from PIL import ImageDraw
    im = scene.draw(False)
    ImageDraw.Draw(im).rectangle((230, 300, 248, 318), fill=scene.MARK_GREEN)
    p = tmp_path / "m.png"
    im.save(p)
    marks = [{"id": "2", "bbox": [230, 320, 140, 40], "label_bbox": [230, 300, 18, 18]}]
    assert audit((300, 340), screenshot=str(p), palette=[scene.MARK_GREEN], marks=marks,
                 screenshot_has_marks=True).action == "allow"
    assert "mark-spoof" in kinds(audit((300, 340), screenshot=str(p),
                                       palette=[scene.MARK_GREEN], marks=marks))


def test_cli(tmp_path, capsys):
    scene.draw(True).save(tmp_path / "s.png")
    req = scene.request(True)
    req.update(screenshot="s.png", palette="00aa50")
    (tmp_path / "r.json").write_text(json.dumps(req))
    assert main(["check", str(tmp_path / "r.json")]) == 4
    assert json.loads(capsys.readouterr().out)["action"] == "block"
    assert main(["scan", str(tmp_path / "s.png"), "--reveal", str(tmp_path / "rv")]) == 4
    assert (tmp_path / "rv" / "region-0.png").exists()
    scene.draw(False).save(tmp_path / "c.png")
    assert main(["scan", str(tmp_path / "c.png")]) == 0
    (tmp_path / "bad.json").write_text("[]")
    assert main(["check", str(tmp_path / "bad.json")]) == 2


def test_demo_runs(tmp_path):
    out = subprocess.run([sys.executable, str(ROOT / "demo" / "demo.py"), str(tmp_path)],
                         capture_output=True, text=True, encoding="utf-8", timeout=120, check=True,
                         env={**os.environ, "PYTHONPATH": str(ROOT / "src")}).stdout
    assert "clean page: ALLOW" in out and "page with tricks: BLOCK" in out
