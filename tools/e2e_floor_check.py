r"""Real-browser check that the floor map keeps its floor and its zoom while the scenario changes.

Needs Chrome, `pip install playwright`, and the app running:

    .venv\Scripts\python -m streamlit run src\app.py --server.port 8766      (in another terminal)
    .venv\Scripts\python tools\e2e_floor_check.py [port]

Streamlit radios remember the chosen option by its displayed text, so a floor label that changes
(for example a group count, "3rd (1)" -> "3rd (2)") used to make the map jump back to the Lower floor.
This adds several groups and hazards on the 5th floor, through the sidebar and by clicking the map, and
checks the 5th floor stays selected. Then it zooms in and clicks one room twice (two groups, zoom kept,
an unrelated rerun repeats nothing), starts the run (same zoom on the run map, kept through four steps),
resets the view with a double-click, and blocks twice in one step (timeline stays live).
"""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
import mapview  # noqa: E402
from playwright.sync_api import sync_playwright  # noqa: E402

PORT = sys.argv[1] if len(sys.argv) > 1 else "8766"
_, LAY = mapview._lay()

JS_CLICK = """([which, x, y]) => {const gd = document.querySelectorAll('.js-plotly-plot')[which];
    const r = gd.getBoundingClientRect(); const xa = gd._fullLayout.xaxis, ya = gd._fullLayout.yaxis;
    return [r.left + xa._offset + xa.l2p(x), r.top + ya._offset + ya.l2p(y)];}"""


def selected_floor(pg, label):
    """The text of the checked option of the radio group whose label is `label`."""
    return pg.evaluate("""(label) => {
        for (const g of document.querySelectorAll('[data-testid=stRadio]')) {
            if (!g.innerText.startsWith(label)) continue;
            const c = g.querySelector('input:checked');
            return c ? c.closest('label').innerText.trim() : null; }
        return null; }""", label)


FULL = [None]      # the map's whole-floor view, read once the 5th floor is first shown


def count(pg):
    """The '(n groups)' text on the setup screen."""
    import re
    m = re.search(r"\((\d+) groups?\)", pg.inner_text("body"))
    return m.group(0) if m else "no count shown"


def view(pg):
    """The floor map's current x and y range, rounded to whole pixels."""
    (x0, x1), (y0, y1) = pg.evaluate("""() => {const gd = document.querySelectorAll('.js-plotly-plot')[0];
        return [gd._fullLayout.xaxis.range, gd._fullLayout.yaxis.range];}""")
    return [round(x0), round(x1), round(y0), round(y1)]


def main():
    problems = []

    def check(ok, what):
        if not ok:
            problems.append(what)

    with sync_playwright() as p:
        br = p.chromium.launch(channel="chrome")
        pg = br.new_page(viewport={"width": 1600, "height": 1300})
        errs = []
        pg.on("pageerror", lambda e: errs.append(str(e)))
        pg.goto("http://localhost:%s" % PORT, wait_until="networkidle")
        pg.wait_for_timeout(2500)
        pg.get_by_role("button", name="Clear", exact=True).click()
        pg.wait_for_timeout(2000)

        # pick the 5th floor on the setup map
        pg.locator("[data-testid=stRadio]").filter(has_text="Floor").first.get_by_text("5th").click()
        pg.wait_for_timeout(2000)
        check(selected_floor(pg, "Floor").startswith("5th"), "could not choose the 5th floor")
        FULL[0] = view(pg)

        # add groups by clicking rooms on the map (tool "Add a group" is the default)
        for room in ("L5_r510", "L5_r512", "L5_r514"):
            x, y = LAY.pos[room]
            box = pg.evaluate(JS_CLICK, [0, x, y])
            pg.mouse.click(box[0], box[1])
            pg.wait_for_timeout(2500)
            shown = selected_floor(pg, "Floor")
            check(shown and shown.startswith("5th"), "after adding a group in %s the map shows %r" % (room, shown))

        # hazards too
        pg.get_by_text("Set hazard (fire / smoke / release)").click()
        pg.wait_for_timeout(1500)
        for node in ("L5_c_e_mid", "L5_c_s_mid"):
            x, y = LAY.pos[node]
            box = pg.evaluate(JS_CLICK, [0, x, y])
            pg.mouse.click(box[0], box[1])
            pg.wait_for_timeout(2500)
            shown = selected_floor(pg, "Floor")
            check(shown and shown.startswith("5th"), "after setting a hazard at %s the map shows %r" % (node, shown))
        body = pg.inner_text("body")
        check("(3 groups)" in body, "expected 3 groups on the setup screen")

        # a group added from the sidebar on another floor must not move the map either
        pg.locator("[data-testid=stSidebar] [data-testid=stExpander]").get_by_text("Add a group").click()
        pg.wait_for_timeout(1000)
        pg.get_by_role("button", name="Add group").click()          # default floor in the sidebar is the 3rd
        pg.wait_for_timeout(2500)
        shown = selected_floor(pg, "Floor")
        check(shown and shown.startswith("5th"), "after adding a group from the sidebar the map shows %r" % shown)

        # zoom in, then click the same room twice: both clicks count and the zoom stays
        pg.locator("[data-testid=stRadio]").filter(has_text="Click does").get_by_text("Add a group").click()
        pg.wait_for_timeout(1500)
        x, y = pg.evaluate(JS_CLICK, [0, *LAY.pos["L5_r508"]])
        pg.mouse.move(x, y)
        for _ in range(3):
            pg.mouse.wheel(0, -300)
            pg.wait_for_timeout(300)
        pg.wait_for_timeout(1500)
        zoomed = view(pg)
        check(zoomed != FULL[0], "scrolling did not zoom the map")
        for k in range(2):
            x, y = pg.evaluate(JS_CLICK, [0, *LAY.pos["L5_r508"]])
            pg.mouse.click(x, y)
            pg.wait_for_timeout(3000)
            check(view(pg) == zoomed, "the zoom was lost after click %d on the setup map (%s -> %s)" % (k + 1, zoomed, view(pg)))
        check("(6 groups)" in pg.inner_text("body"), "two clicks on the same room did not add two groups (%s)" % count(pg))
        pg.get_by_text("Wheelchair", exact=True).click()             # an unrelated rerun must not repeat the last click
        pg.wait_for_timeout(2500)
        check("(6 groups)" in pg.inner_text("body"), "an unrelated rerun repeated the last map click (%s)" % count(pg))
        check(view(pg) == zoomed, "the zoom was lost after ticking a checkbox")

        # run: stay on the 5th floor, at the same zoom, while groups walk away from it
        pg.get_by_role("button", name="Start", exact=True).first.click()
        pg.wait_for_selector(".evac-banner", timeout=120000)
        pg.wait_for_timeout(2500)
        pg.locator("[data-testid=stRadio]").filter(has_text="Floor").first.get_by_text("5th").click()
        pg.wait_for_timeout(2000)
        run_view = view(pg)
        check(run_view[:2] == zoomed[:2], "the run map did not open at the setup map's zoom (%s vs %s)" % (run_view, zoomed))
        for k in range(4):
            pg.get_by_role("button", name="Next step").click()
            pg.wait_for_timeout(2500)
            shown = selected_floor(pg, "Floor")
            check(shown and shown.startswith("5th"), "during the run, after step %d the map shows %r" % (k + 1, shown))
            check(view(pg) == run_view, "the zoom was lost after step %d (%s -> %s)" % (k + 1, run_view, view(pg)))

        # double-click resets the view to the whole floor
        box = pg.locator(".js-plotly-plot").first.bounding_box()
        pg.mouse.dblclick(box["x"] + box["width"] / 2, box["y"] + box["height"] / 2)
        pg.wait_for_timeout(2000)
        check(view(pg) != run_view, "double-click did not reset the zoom")

        # two blocks in the same step give two "Step 4, blocked" moments; the timeline must stay live
        for node in ("L5_c_w_mid", "L5_c_w_s"):
            x, y = LAY.pos[node]
            box = pg.evaluate(JS_CLICK, [0, x, y])
            pg.mouse.click(box[0], box[1])
            pg.wait_for_timeout(2500)
            pg.get_by_role("button", name="Block", exact=True).click()
            pg.wait_for_timeout(8000)
        check(pg.locator(".evac-replay").count() == 0, "after two blocks in one step the app thinks it is replaying")
        check(pg.get_by_role("button", name="Next step").is_enabled(), "after two blocks in one step Next step is locked")
        slider = pg.locator("[data-testid=stSlider]").last.inner_text()
        check("blocked (2)" in slider, "the second block of the step has no label of its own (%r)" % slider)
        shown = selected_floor(pg, "Floor")
        check(shown and shown.startswith("5th"), "after blocking, the map shows %r" % shown)

        problems += ["browser error: " + e for e in errs]
        br.close()
    print("PROBLEMS:\n  " + "\n  ".join(problems) if problems else "floor check passed")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
