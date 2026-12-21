"""Less motion for visitors who ask their system for it (the pages under docs/).

A page answers `prefers-reduced-motion: reduce` in two places. Its stylesheet
turns off the transitions, animations and smooth scrolling it uses. And where
something is animated from script, which a stylesheet cannot stop, the script
asks too: the calculator counts its headline figure up, and the moat and stock
pages draw a verdict ring and a radar over 0.9 seconds. Those are run here
under Node with the pages' own code: with the setting on, the finished figure
or drawing must be there at once, and be the one the animation ends on.
"""
import json
import math
import re
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
DOCS = ROOT / "docs"
PAGES = [DOCS / "index.html"] + sorted(DOCS.glob("projects/*/*.html"))
CALCULATOR = DOCS / "projects" / "calculator" / "index.html"
MOAT = DOCS / "projects" / "moat" / "index.html"
STOCK = DOCS / "projects" / "screener" / "stock.html"

needs_node = pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")

REDUCED = "@media (prefers-reduced-motion: reduce)"
EVERYTHING = "*, *::before, *::after"


def _node(script, payload):
    """Run a script under Node with `input` holding the payload; return what it prints, parsed."""
    script = "const input = JSON.parse(require('fs').readFileSync(0, 'utf8'));\n" + script
    done = subprocess.run(["node", "-e", script], input=json.dumps(payload), capture_output=True,
                          text=True, encoding="utf-8", check=True)
    return json.loads(done.stdout)


# ── The stylesheets ──────────────────────────────────────────────────────────

def _styles(html):
    """A page's stylesheet as (the reduced-motion block, everything else), comments removed."""
    style = re.sub(r"/\*.*?\*/", "", "".join(re.findall(r"<style>(.*?)</style>", html, re.S)), flags=re.S)
    block = re.search(re.escape(REDUCED) + r"\s*\{((?:[^{}]|\{[^{}]*\})*)\}", style)
    if not block:
        return "", style
    return block.group(1), style.replace(block.group(0), "")


@pytest.mark.parametrize("page", PAGES, ids=lambda page: page.relative_to(DOCS).as_posix())
def test_a_page_turns_off_the_css_motion_it_uses(page):
    reduced, rest = _styles(page.read_text(encoding="utf-8"))
    uses = {
        "transition: none !important": re.search(r"(?<![-\w])transition\s*:", rest),
        "animation: none !important": re.search(r"(?<![-\w])animation\s*:|@keyframes", rest),
    }
    for off, used in uses.items():
        if used:
            assert re.search(re.escape(EVERYTHING) + r"\s*\{[^}]*" + re.escape(off), reduced), \
                f"{page.name} moves something in CSS and does not turn it off ({off})"
    if "scroll-behavior: smooth" in rest:
        assert re.search(r"html\s*\{\s*scroll-behavior: auto;", reduced), f"{page.name} still scrolls smoothly"


def test_the_rule_is_looking_at_real_motion():
    """Guards the test above: it must find motion on the pages that have it, and the block that answers it."""
    seen = {page.relative_to(DOCS).as_posix(): _styles(page.read_text(encoding="utf-8")) for page in PAGES}
    with_motion = [name for name, (reduced, rest) in seen.items() if re.search(r"(?<![-\w])transition\s*:", rest)]
    assert len(with_motion) >= 6, "the stylesheets were not read"
    assert all(seen[name][0] for name in with_motion), "a page with transitions has no reduced-motion block"


# ── Drawings animated from script: the verdict ring and the radar ────────────

def _function(html, name):
    """One top-level function from a page's script, as source."""
    match = re.search(rf"^    function {name}\(.*?^    }}\n", html, re.S | re.M)
    assert match, f"{name} not found in the page"
    return match.group(0)


# A stand-in browser: a canvas that records what each frame draws on it, frames that
# are run by hand 16 ms apart, and a system setting for motion that the test chooses.
# A call that puts ink down is recorded with the pen it used, since a canvas keeps
# its pen from one frame to the next and a single frame must not depend on that.
CANVAS = r"""
const FRESH = { strokeStyle: '#000000', fillStyle: '#000000', lineWidth: 1, lineCap: 'butt', globalAlpha: 1,
                font: '10px sans-serif', textAlign: 'start', textBaseline: 'alphabetic' };
const USES = { stroke: ['strokeStyle', 'lineWidth', 'lineCap', 'globalAlpha'], fill: ['fillStyle', 'globalAlpha'],
               fillText: ['fillStyle', 'font', 'textAlign', 'textBaseline', 'globalAlpha'] };
let frame = [];
let pen = Object.assign({}, FRESH);
const ctx = new Proxy({}, {
  get: (target, call) => (...args) => {
    const used = {};
    (USES[call] || []).forEach(key => { used[key] = pen[key]; });
    frame.push([call, args, used]);
  },
  set: (target, key, value) => { pen[key] = value; return true; },
});
const canvas = { style: {}, getContext: () => ctx };
const queue = [];
var requestAnimationFrame = fn => { queue.push(fn); };
var window = { devicePixelRatio: 1,
               matchMedia: q => ({ matches: input.reduced && /prefers-reduced-motion: reduce/.test(q) }) };
function run(start) {
  pen = Object.assign({}, FRESH);                    // setting a canvas's size gives it a fresh pen
  start();
  let frames = 0, clock = 1000, last = [];
  while (queue.length && frames < 1000) {
    frame = [];
    queue.shift()(clock);
    clock += 16; frames++; last = frame;
  }
  return { frames: frames, last: last };
}
"""


def _drawings(page, reduced):
    """The page's ring and radar, drawn with the visitor's motion setting on or off."""
    html = page.read_text(encoding="utf-8")
    labels = re.search(r"^\s*var (?:SPIDER_)?LABELS = \[.*?\];", html, re.S | re.M)
    assert labels, "the radar's labels were not found"
    count = len(re.findall(r"'[^']*'", labels.group(0)))
    scores = [8, 6.5, None, 3, 9, 5][:count] if count == 6 else [8, 6.5, 7, 3, 9][:count]
    script = (CANVAS + labels.group(0) + "\n"
              + "".join(_function(html, name) for name in ("reducedMotion", "drawVerdictRing", "drawRadar"))
              + "console.log(JSON.stringify({\n"
                "  ring: run(() => drawVerdictRing(canvas, input.score, '#0d5c63', 110)),\n"
                "  radar: run(() => drawRadar(canvas, input.scores, input.scores.map(() => '#0d5c63'))),\n"
                "}));\n")
    return _node(script, {"reduced": reduced, "score": 8.1, "scores": scores})


@needs_node
@pytest.mark.parametrize("page", [MOAT, STOCK], ids=["moat", "stock"])
def test_the_ring_and_the_radar_are_drawn_finished_at_once(page):
    moving, still = _drawings(page, reduced=False), _drawings(page, reduced=True)
    for drawing in ("ring", "radar"):
        assert moving[drawing]["frames"] > 30, f"the {drawing} is expected to animate for a visitor who has not asked"
        assert still[drawing]["frames"] == 1, f"the {drawing} kept animating with reduced motion on"
        assert still[drawing]["last"] == moving[drawing]["last"], \
            f"with reduced motion on, the {drawing} is not the drawing the animation ends on"

    # The ring is finished, not merely alike: its arc runs to the score, 8.1 of 10 around three quarters of a turn
    arcs = [args for call, args, pen in still["ring"]["last"] if call == "arc"]
    start, end = arcs[-1][3], arcs[-1][4]
    assert start == pytest.approx(-0.75 * math.pi) and end - start == pytest.approx(0.81 * 1.5 * math.pi)
    # The radar's score labels fade in last, so a finished radar has them at full strength
    labels = [(args[0], pen.get("globalAlpha")) for call, args, pen in still["radar"]["last"]
              if call == "fillText" and re.fullmatch(r"\d+\.\d", str(args[0]))]
    assert labels and all(alpha == pytest.approx(1) for text, alpha in labels)


# ── The calculator's headline figure ─────────────────────────────────────────

def _count_up(reduced, value=960.47):
    html = CALCULATOR.read_text(encoding="utf-8")
    fmt = re.search(r"^function fmt\(.*?^}\n", html, re.S | re.M)
    block = re.search(r"^  // Animate IV hero number counting up.*?^  \}\)\(\);\n", html, re.S | re.M)
    assert fmt and block, "the count-up was not found in the calculator"
    script = (fmt.group(0) + r"""
const el = { textContent: fmt(input.value) };        // the markup is written with the finished figure in it
const queue = [], seen = [];
(function (document, window, performance, requestAnimationFrame, ivFinal) {
""" + block.group(0) + r"""
})({ getElementById: id => (id === 'ivHeroNum' ? el : null) },
   { matchMedia: q => ({ matches: input.reduced && /prefers-reduced-motion: reduce/.test(q) }) },
   { now: () => 0 }, fn => { queue.push(fn); }, input.value);
let clock = 0;
while (queue.length && seen.length < 1000) { clock += 16; queue.shift()(clock); seen.push(el.textContent); }
console.log(JSON.stringify({ frames: seen.length, first: seen[0] || null, shown: el.textContent }));
""")
    return _node(script, {"reduced": reduced, "value": value})


@needs_node
def test_the_calculator_keeps_the_finished_figure():
    moving, still = _count_up(reduced=False), _count_up(reduced=True)
    # Counting up: the first frame shows a smaller figure, the last one the value
    assert moving["frames"] > 30 and moving["first"] != "960.47" and moving["shown"] == "960.47"
    # Reduced motion: no frame is asked for, and the figure the markup was written with stays
    assert still == {"frames": 0, "first": None, "shown": "960.47"}
