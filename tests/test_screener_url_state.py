"""The screener's screen held in the address bar (docs/projects/screener/index.html).

Every filter, the columns, the sort order and the view are written to the query
string as the visitor changes them and read back when the page loads, so
opening a stock and coming back, or passing the link on, lands on the same
list. Covers writing the state, reading it back, that values the page does not
recognise are passed over, and where the stock page's back link leads. The
pages' own functions are pulled out of the HTML and run under Node; nothing
here touches the network.
"""
import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SCREENER = ROOT / "docs" / "projects" / "screener" / "index.html"
STOCK_PAGE = ROOT / "docs" / "projects" / "screener" / "stock.html"

needs_node = pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")

# The state that makes up the visitor's screen, as the page names it
STATE = ("filterText", "filterSector", "filterMoat", "filterRating", "filterHigh",
         "tableCols", "sortCol", "sortDir", "viewMode", "sizeMode")


def _function(html, name):
    """One top-level function from a page's script, as source."""
    match = re.search(rf"^    function {name}\(.*?^    }}\n", html, re.S | re.M)
    assert match, f"{name} not found in the page"
    return match.group(0)


def _variable(html, name):
    """One top-level `var` line from the screener's script, so the tests start where the page starts."""
    match = re.search(rf"^    var {name} = .*$", html, re.M)
    assert match, f"{name} not found in the screener page"
    return match.group(0) + "\n"


def _known(html):
    """What each control can be set to, read off the markup as the page's knownValues() reads it off the controls."""
    moat = re.search(r'<select id="moat-filter">(.*?)</select>', html, re.S).group(1)
    known = {
        "moat": re.findall(r'<option value="([^"]*)">', moat),
        "rating": re.findall(r'<button type="button" data-rating="(\w+)"', html),
        "high": re.findall(r'<button type="button" data-pillar="(\w+)"', html),
        "cols": re.findall(r'<button type="button" data-cols="(\w+)"', html),
        "sort": re.findall(r'<th data-col="([^"]+)"', html),
        "dir": ["asc", "desc"],
        "view": ["table", "map"],
        "size": re.findall(r'<button type="button" data-size="(\w+)"', html),
    }
    assert all(known.values()), f"a control was not found in the screener page: {known}"
    return known


def _node(script, payload=None):
    """Run a script under Node with `input` holding the payload; return what it prints, parsed."""
    script = "const input = JSON.parse(require('fs').readFileSync(0, 'utf8'));\n" + script
    done = subprocess.run(["node", "-e", script], input=json.dumps(payload), capture_output=True,
                          text=True, encoding="utf-8", check=True)
    return json.loads(done.stdout)


def _screen(body, payload=None, also=()):
    """Run `body` under Node beside the page's own state and the functions that read and write the address.

    The state starts as the page starts it. In scope: `known` (what each control can be
    set to), `state()` (the state as it stands), `set(changes)`, and `start` and `reset()`
    (the starting screen, and back to it). `also` names further page functions to load.
    """
    html = SCREENER.read_text(encoding="utf-8")
    names = ", ".join(STATE)
    return _node(
        "".join(_variable(html, name) for name in STATE + ("allStocks",))
        + _function(html, "screenParams")
        + _variable(html, "defaultScreen")
        + "".join(_function(html, name) for name in ("screenQuery", "readScreen") + tuple(also))
        + f"const known = {json.dumps(_known(html))};\n"
        + f"const state = () => JSON.parse(JSON.stringify({{{names}}}));\n"
        + f"const set = (changes) => {{ ({{{names}}} = Object.assign(state(), changes)); }};\n"
        + "const start = state();\n"
        + "const reset = () => set(start);\n"
        + body,
        payload,
    )


# ── Writing the screen to the address ────────────────────────────────────────

@needs_node
def test_the_starting_screen_is_the_bare_address():
    out = _screen("console.log(JSON.stringify({query: screenQuery(), start: defaultScreen}));")
    assert out["query"] == ""
    # A part left out of a link means its starting value, so these are part of what a
    # saved link opens: changing one changes where old links lead.
    assert out["start"] == {
        "q": "", "sector": "", "moat": "", "rating": "rated", "high": "",
        "cols": "valuation", "sort": "discount_pct", "dir": "desc", "view": "table", "size": "cap",
    }


@needs_node
def test_each_change_to_the_screen_is_written_to_the_address():
    changes = [
        ({"filterText": "apple"}, "?q=apple"),
        ({"filterText": "coca cola"}, "?q=coca+cola"),
        ({"filterSector": "Consumer Cyclical"}, "?sector=Consumer+Cyclical"),
        ({"filterMoat": "Wide-Narrow"}, "?moat=Wide-Narrow"),
        ({"filterRating": "low_confidence"}, "?rating=low_confidence"),
        ({"filterHigh": ["moat"]}, "?high=moat"),
        ({"tableCols": "quality"}, "?cols=quality"),
        ({"sortCol": "q:growth"}, "?sort=q:growth"),
        ({"sortDir": 1}, "?dir=asc"),
        ({"viewMode": "map"}, "?view=map"),
        ({"sizeMode": "equal"}, "?size=equal"),
        # Two chips, the quality columns, sorted by a score: only what was changed, in a fixed order
        ({"sortCol": "q:growth", "tableCols": "quality", "filterHigh": ["valuation", "moat"]},
         "?high=moat,valuation&cols=quality&sort=q:growth"),
    ]
    written = _screen(
        "console.log(JSON.stringify(input.map(change => { reset(); set(change); return screenQuery(); })));",
        [change for change, _ in changes],
    )
    assert written == [query for _, query in changes]


@needs_node
def test_one_screen_has_one_address_whatever_order_the_chips_were_pressed_in():
    written = _screen(
        "console.log(JSON.stringify(input.map(pressed => { reset(); set({filterHigh: pressed}); return screenQuery(); })));",
        [["valuation", "moat", "growth"], ["growth", "valuation", "moat"], ["moat", "growth", "valuation"]],
    )
    assert written == ["?high=growth,moat,valuation"] * 3


@needs_node
def test_the_address_is_rewritten_in_place():
    """The entry in the browser's history is replaced, so Back still leaves the screener in one step."""
    written = _screen(
        "const written = [];\n"
        "let refuse = false;\n"
        "globalThis.window = {location: {pathname: '/projects/screener/index.html', search: '', hash: '#table-wrap'}};\n"
        "globalThis.history = {state: {kept: true}, replaceState(state, title, url) {\n"
        "  if (refuse) throw new Error('refused');\n"
        "  written.push({state, url});\n"
        "  window.location.search = new URL(url, 'https://example.com').search;\n"
        "}};\n"
        "saveScreen();                                  // nothing has changed: nothing is written\n"
        "set({tableCols: 'quality'}); saveScreen();\n"
        "saveScreen();                                  // the same screen again: nothing more\n"
        "reset(); saveScreen();                         // the starting screen again: the bare address\n"
        "refuse = true; set({viewMode: 'map'}); saveScreen();   // a browser may refuse: the page carries on\n"
        "console.log(JSON.stringify(written));",
        also=("saveScreen",),
    )
    # The page's path and the part after # are left as they were
    assert written == [
        {"state": {"kept": True}, "url": "/projects/screener/index.html?cols=quality#table-wrap"},
        {"state": {"kept": True}, "url": "/projects/screener/index.html#table-wrap"},
    ]


# ── Reading it back ──────────────────────────────────────────────────────────

@needs_node
def test_the_address_opens_the_screen_it_was_written_from():
    screens = [
        {},                                                                  # the starting screen
        {"filterHigh": ["valuation", "moat"], "tableCols": "quality", "sortCol": "q:growth"},
        {"filterSector": "Communication Services", "filterMoat": "Narrow-None", "filterRating": "not_rated",
         "sortCol": "company_name", "sortDir": 1},
        {"viewMode": "map", "sizeMode": "equal", "filterSector": "Technology", "filterHigh": ["strength"]},
        # Everything at once
        {"filterText": "bank", "filterSector": "Financial Services", "filterMoat": "Wide",
         "filterRating": "low_confidence", "tableCols": "quality", "sortCol": "moat", "sortDir": 1,
         "filterHigh": ["predictability", "profitability", "growth", "moat", "strength", "valuation"],
         "viewMode": "map", "sizeMode": "equal"},
        # The search text is the visitor's own: whatever was typed has to survive the trip
        {"filterText": "AT&T"}, {"filterText": "a+b = c?"}, {"filterText": "50% #1, q:x"},
        {"filterText": "x&sector=Energy"}, {"filterText": "Nestlé"}, {"filterText": " "},
    ]
    trips = _screen(
        "const trips = input.map(change => {\n"
        "  reset(); set(change);\n"
        "  const was = state(), query = screenQuery();\n"
        "  reset(); readScreen(query, known);\n"
        "  return {query, was, now: state(), again: screenQuery()};\n"
        "});\n"
        "console.log(JSON.stringify(trips));",
        screens,
    )
    assert len(trips) == len(screens)
    for trip in trips:
        # The chips come back in the page's order, not the order they were pressed in
        trip["was"]["filterHigh"].sort()
        trip["now"]["filterHigh"].sort()
        assert trip["now"] == trip["was"], trip["query"]
        assert trip["again"] == trip["query"]
    assert trips[0]["query"] == ""


@needs_node
def test_values_the_page_does_not_recognise_are_passed_over():
    addresses = [
        "", "?", "?utm_source=newsletter", "?rating=bogus", "?rating=Rated", "?cols=sideways",
        "?sort=nonsense", "?sort=", "?dir=up", "?view=3d", "?size=huge", "?moat=Deep",
        "?high=bogus", "?high=,,,", "?&&==&q", "?%E0%A4%A", "?sort=__proto__&rating=constructor",
    ]
    out = _screen(
        "const read = address => {\n"
        "  set({tableCols: 'quality', sortDir: 1});       // the address is the whole screen: what it leaves out is reset\n"
        "  readScreen(address, known);\n"
        "  return {now: state(), query: screenQuery()};\n"
        "};\n"
        "console.log(JSON.stringify({start, plain: input.plain.map(read), mixed: read(input.mixed)}));",
        {"plain": addresses,
         "mixed": "?rating=bogus&cols=quality&high=moat,bogus,valuation,moat&sort=nonsense&dir=asc&extra=1"},
    )
    for address, read in zip(addresses, out["plain"]):
        assert read["now"] == out["start"], address
        assert read["query"] == "", address
    # The parts the page does know are kept, and a chip named twice is pressed once
    mixed = out["mixed"]["now"]
    assert mixed == {**out["start"], "tableCols": "quality", "filterHigh": ["moat", "valuation"], "sortDir": 1}
    assert out["mixed"]["query"] == "?high=moat,valuation&cols=quality&dir=asc"


@needs_node
def test_a_link_to_the_heat_map_still_opens_on_the_map():
    """`index.html?view=map` was the one address the page read before this; links to it exist."""
    out = _screen("readScreen('?view=map', known);\n"
                  "console.log(JSON.stringify({view: viewMode, query: screenQuery()}));")
    assert out == {"view": "map", "query": "?view=map"}


@needs_node
def test_a_sector_the_index_does_not_have_is_passed_over():
    """The data names the sectors, so the sector is checked when the data arrives, not when the address is read."""
    out = _screen(
        "allStocks = [{sector: 'Technology'}, {sector: 'Energy'}, {sector: 'Technology'}, {sector: null}];\n"
        "const out = input.map(address => {\n"
        "  // The sector dropdown, as far as populateSectors() uses it\n"
        "  const select = {value: '', options: [], appendChild(option) { this.options.push(option.value); }};\n"
        "  globalThis.document = {getElementById: () => select, createElement: () => ({})};\n"
        "  readScreen(address, known);\n"
        "  const asked = filterSector;\n"
        "  populateSectors();\n"
        "  return {asked, kept: filterSector, shown: select.value, options: select.options, query: screenQuery()};\n"
        "});\n"
        "console.log(JSON.stringify(out));",
        ["?sector=Technology", "?sector=Atlantis", ""],
        also=("populateSectors",),
    )
    sectors = ["Energy", "Technology"]
    assert out[0] == {"asked": "Technology", "kept": "Technology", "shown": "Technology",
                      "options": sectors, "query": "?sector=Technology"}
    assert out[1] == {"asked": "Atlantis", "kept": "", "shown": "", "options": sectors, "query": ""}
    assert out[2] == {"asked": "", "kept": "", "shown": "", "options": sectors, "query": ""}


def test_screener_keeps_the_address_in_step_with_the_screen():
    html = SCREENER.read_text(encoding="utf-8")
    assert "readScreen(window.location.search, knownValues());" in html, \
        "the page no longer reads its screen from the address"
    assert "saveScreen();" in _function(html, "renderTable"), "every redraw should carry the screen to the address"
    assert "history.replaceState(" in _function(html, "saveScreen")
    assert "pushState" not in html, "changing a filter should not add a step to the browser's history"
    # knownValues() reads what the address may ask for off the controls the tests read it off
    known = _function(html, "knownValues")
    for control in ("#moat-filter option", ".rating-tabs button", "#qf-chips button", "#col-toggle button",
                    ".screener-table thead th", "#size-toggle button"):
        assert control in known, control


# ── The stock page's way back ────────────────────────────────────────────────

@needs_node
def test_stock_page_back_link_returns_to_the_screen_the_visitor_came_from():
    html = STOCK_PAGE.read_text(encoding="utf-8")
    site = "https://jxgoh004.github.io/jun-xian-project/"
    came_from = {
        # From the screener, at either of its addresses: back to the same screen
        site + "projects/screener/index.html?high=moat,valuation&cols=quality&sort=q:growth":
            "index.html?high=moat,valuation&cols=quality&sort=q:growth",
        site + "projects/screener/?view=map&sector=Consumer+Cyclical": "index.html?view=map&sector=Consumer+Cyclical",
        site + "projects/screener/index.html": "index.html",
        # Opened any other way: the plain screener
        "": "index.html",
        "not an address": "index.html",
        site: "index.html",
        site + "projects/patterns/stock.html?ticker=AAPL": "index.html",
        site + "projects/moat/index.html?ticker=AAPL": "index.html",
        site + "projects/screener/stock.html?ticker=MSFT": "index.html",
        # The same path on another site is not this screener
        "https://example.com/jun-xian-project/projects/screener/index.html?q=apple": "index.html",
    }
    hrefs = _node(
        _function(html, "screenerHref")
        + "console.log(JSON.stringify(input.from.map(from => screenerHref(from, input.here))));",
        {"here": site + "projects/screener/stock.html?ticker=AAPL", "from": list(came_from)},
    )
    assert hrefs == list(came_from.values())


def test_stock_page_takes_its_back_link_from_where_the_visitor_came_from():
    html = STOCK_PAGE.read_text(encoding="utf-8")
    assert '<a href="index.html" class="btn-back" id="back-to-screener">' in html, \
        "before the script runs, and without it, the link is the plain screener"
    assert "getElementById('back-to-screener').href = screenerHref(document.referrer, window.location.href);" in html
