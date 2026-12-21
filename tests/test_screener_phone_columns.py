"""Discount % on the first phone screen (docs/projects/screener/index.html).

The list is ranked by Discount %, but at phone widths that column came after
Ticker, Company, Price and Intrinsic Value, so it started off screen. A table
cannot reorder its columns, so the column is in the page twice: after Intrinsic
Value, where wider screens show it, and beside the company, where phones show
it. CSS shows one of the two. These tests hold the copies together: one sort
key, one function for the cell, and never both on screen at one width. The
page's own function is pulled out of the HTML and run under Node.
"""
import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SCREENER = ROOT / "docs" / "projects" / "screener" / "index.html"

needs_node = pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")

PHONE, WIDE = "col-disc-phone", "col-disc-wide"


def _function(html, name):
    """One top-level function from the page's script, as source."""
    match = re.search(rf"^    function {name}\(.*?^    }}\n", html, re.S | re.M)
    assert match, f"{name} not found in the screener page"
    return match.group(0)


def _valuation_headers(html):
    """The valuation headers in page order, as (sort key, classes, label)."""
    head = re.search(r"<thead>(.*?)</thead>", html, re.S).group(1)
    cells = re.findall(r'<th data-col="([^"]+)"(?: class="([^"]*)")?>(.*?)</th>', head)
    return [(key, classes.split(), label) for key, classes, label in cells if "col-q" not in classes.split()]


def test_the_header_has_the_column_twice_under_one_sort_key():
    headers = _valuation_headers(SCREENER.read_text(encoding="utf-8"))
    order = [(PHONE if PHONE in classes else WIDE if WIDE in classes else key) for key, classes, _ in headers]
    assert order == ["ticker", "company_name", "sector", PHONE, "current_price", "intrinsic_value", WIDE,
                     "method", "valuation_label", "moat"], \
        "phones show Discount % beside the company; wider screens keep it after Intrinsic Value"
    copies = [(key, label) for key, classes, label in headers if PHONE in classes or WIDE in classes]
    assert copies == [("discount_pct", "Discount %")] * 2, "the two copies sort on the same key under the same name"
    # Both carry col-v, so switching to the quality columns hides them like any other valuation column
    assert all("col-v" in classes for _, classes, _ in headers if PHONE in classes or WIDE in classes)


def test_only_one_copy_is_shown_at_any_width():
    html = SCREENER.read_text(encoding="utf-8")
    style = re.search(r"<style>(.*?)</style>", html, re.S).group(1)
    style = re.sub(r"/\*.*?\*/", "", style, flags=re.S)   # the rules, without the comments that name them
    phone_block = style[style.rindex("@media (max-width: 640px)"):]
    wider = style[:style.rindex("@media (max-width: 640px)")]
    # Wider screens: the phone copy is hidden and nothing hides the other
    assert re.search(r"^    \.col-disc-phone \{ display: none; \}$", wider, re.M)
    assert WIDE not in wider
    # Phones: the two swap, and only while the valuation columns are the ones on show
    assert ".screener-table.cols-valuation .col-disc-phone { display: table-cell; }" in phone_block
    assert ".col-disc-wide { display: none; }" in phone_block


def test_a_row_carries_both_cells():
    row = _function(SCREENER.read_text(encoding="utf-8"), "renderTable")
    marks = [row.index("discountCell(stock, 'col-disc-phone')"), row.index("// Current Price"),
             row.index("// Intrinsic Value"), row.index("discountCell(stock, 'col-disc-wide')"),
             row.index("// Method")]
    assert marks == sorted(marks), "a row's cells must follow the header's order"
    # The quality columns leave the function before any valuation cell is built
    assert row.index("appendScoreCells(tr, stock)") < marks[0]


@needs_node
def test_both_cells_come_from_one_function_and_say_the_same():
    html = SCREENER.read_text(encoding="utf-8")
    script = (
        "const input = JSON.parse(require('fs').readFileSync(0, 'utf8'));\n"
        # A stand-in for the few DOM calls the function makes
        "function el(tag) { return { tag: tag, className: '', textContent: '', children: [], vars: {}, attrs: {},\n"
        "  appendChild(c) { this.children.push(c); }, setAttribute(k, v) { this.attrs[k] = v; },\n"
        "  style: { setProperty(k, v) { this.owner.vars[k] = v; } } }; }\n"
        "var document = { createElement(tag) { var e = el(tag); e.style.owner = e; return e; } };\n"
        + _function(html, "fmtDiscount") + _function(html, "discountCell") +
        "function flat(e) { return { tag: e.tag, cls: e.className, text: e.textContent, vars: e.vars,\n"
        "  hidden: e.attrs['aria-hidden'] || null, kids: e.children.map(flat) }; }\n"
        "console.log(JSON.stringify(input.map(function (s) {\n"
        "  return { phone: flat(discountCell(s, 'col-disc-phone')), wide: flat(discountCell(s, 'col-disc-wide')) };\n"
        "})));\n"
    )
    stocks = [{"discount_pct": 66.3}, {"discount_pct": -182.1}, {"discount_pct": None}, {"discount_pct": 0}]
    done = subprocess.run(["node", "-e", script], input=json.dumps(stocks), capture_output=True,
                          text=True, encoding="utf-8", check=True)
    cells = json.loads(done.stdout)

    for cell in cells:
        assert cell["phone"]["cls"] == "td-number td-discount col-disc-phone"
        assert cell["wide"]["cls"] == "td-number td-discount col-disc-wide"
        assert {**cell["phone"], "cls": ""} == {**cell["wide"], "cls": ""}, "the two copies must not drift apart"

    below, above, unrated, level = (cell["wide"] for cell in cells)
    bar = below["kids"][0]
    assert bar["cls"] == "disc-bar" and [kid["cls"] for kid in bar["kids"]] == ["disc-track", "disc-num"]
    assert bar["kids"][0]["vars"] == {"--w": "66.3%"} and bar["kids"][0]["hidden"] == "true"
    assert bar["kids"][1]["text"] == "66.3%"
    # Above intrinsic value: the hatched bar, capped at the full track, and a true minus sign
    assert above["kids"][0]["cls"] == "disc-bar over"
    assert above["kids"][0]["kids"][0]["vars"] == {"--w": "100%"}
    assert above["kids"][0]["kids"][1]["text"] == "\u2212182.1%"
    # No value: a dash and no bar. Zero is a value, not a gap
    assert unrated["text"] == "\u2014" and unrated["kids"] == []
    assert level["kids"][0]["kids"][1]["text"] == "0.0%"
