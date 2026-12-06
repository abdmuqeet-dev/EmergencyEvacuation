"""EvacPlan-CSUF: interactive demo.  Run from the project root:

    .venv\\Scripts\\streamlit run src\\app.py

Pick a scenario (or build one), press Start, then step or play the evacuation. Click places on the
floor map (or choose them by name) and press Block / Unblock: the groups that are affected re-plan
from where they stand, and every new plan is checked by the VAL validator. Drag the timeline to
replay any earlier moment. The Presenter switch hides the sidebar for a projector.
"""
import copy
import json
import sys
import threading
import time
from pathlib import Path

import streamlit as st

sys.path.insert(0, str(Path(__file__).resolve().parent))
import graph  # noqa: E402
import mapview  # noqa: E402
import planner  # noqa: E402
import run  # noqa: E402
import simulation  # noqa: E402
import viewmodel  # noqa: E402

ROOT = graph.ROOT
SCENARIOS = ROOT / "tests" / "scenarios"
FLOORS = graph.FLOOR_ORDER
FLOOR_TAG = {"L0": "Lower", "L1": "1st", "L2": "2nd", "L3": "3rd", "L4": "4th", "L5": "5th", "L6": "6th"}
EMERGENCIES = ["fire", "earthquake", "hazmat"]
STATUS_TEXT = {"walking": "evacuating", "out": "out of the building", "sheltered": "sheltering", "stuck": "STUCK - no way out"}
SPEEDS = [0.5, 1, 2, 4]


@st.cache_resource
def building():
    return graph.Building()


def presets():
    out = {}
    for p in sorted(SCENARIOS.glob("*.json")):
        d = json.loads(p.read_text())
        out[d.get("name", p.stem)] = d
    return out


def node_choices(b, kinds):
    ids = [i for i in b.nodes if b.nodes[i]["type"] in kinds and b.nodes[i].get("floor")]
    ids.sort(key=lambda i: (graph.FLOOR_ORDER.index(b.nodes[i]["floor"]), b.nodes[i]["type"] != "room", i))
    return ids


def fmt(b):
    return lambda i: "%s | %s" % (FLOOR_TAG[b.nodes[i]["floor"]] if b.nodes[i].get("floor") else "-", b.label(i))


BLANK = "(start blank)"

# Streamlit remembers a radio / select slider / selectbox choice by its DISPLAYED TEXT, and the browser
# sends that text back on every rerun. If the text of the chosen option changes between reruns (a count
# in a floor name, say) or two options share a text, the choice no longer matches and the widget jumps
# to its first option. So every option text must be fixed and unique: changing numbers go in captions.


def floor_picker(key, counts):
    """The floor radio with fixed names; groups per floor go in the caption under each name."""
    caps = ["%d group%s" % (counts[f], "" if counts[f] == 1 else "s") if counts.get(f) else " " for f in FLOORS]
    return st.radio("Floor", FLOORS, horizontal=True, key=key, format_func=lambda f: FLOOR_TAG[f], captions=caps)


# Streamlit rebuilds a Plotly chart whenever its figure changes (the chart's identity includes the whole
# figure), so the user's zoom and pan were lost on every click or step. This script, loaded once into the
# page, remembers the view of each floor map (layout.meta.view = floor) whenever the user zooms or pans,
# and puts it back on any freshly built map of the same floor. Double-click on a map resets its view.
KEEP_VIEW_JS = """
export default function () {
    if (window.__evacViewKeeper) return;
    window.__evacViewKeeper = true;
    const views = (window.__evacViews = {});
    const viewKey = (gd) => gd.layout && gd.layout.meta && gd.layout.meta.view;
    const scan = () => {
        if (!window.Plotly) return;
        document.querySelectorAll('.js-plotly-plot').forEach((gd) => {
            const key = viewKey(gd);
            if (!gd._fullLayout || !key) return;
            if (!gd.__evacListening) {
                gd.__evacListening = true;
                gd.on('plotly_relayout', () => {
                    const k = viewKey(gd), f = gd._fullLayout;
                    if (k && f && f.xaxis && f.yaxis)
                        views[k] = {'xaxis.range': f.xaxis.range.slice(), 'yaxis.range': f.yaxis.range.slice()};
                });
            }
            if (gd.__evacLayout === gd.layout) return;   // this drawing was handled already
            gd.__evacLayout = gd.layout;                  // a new figure (new chart or redraw) gets a new layout object
            if (views[key]) window.Plotly.relayout(gd, views[key]);
        });
    };
    setInterval(scan, 100);
}
"""


@st.cache_resource
def _view_keeper():
    return st.components.v2.component("evac_keep_map_view", js=KEEP_VIEW_JS)


def keep_map_view():
    _view_keeper()(key="keep_map_view", height=1)


def unique_labels(labels):
    """Make repeated labels distinct without changing earlier ones: a, b, a -> a, b, a (2)."""
    seen, out = {}, []
    for t in labels:
        seen[t] = seen.get(t, 0) + 1
        out.append(t if seen[t] == 1 else "%s (%d)" % (t, seen[t]))
    return out


def blank_draft():
    return {"name": "my_scenario", "emergency": "fire", "groups": [], "description": ""}


def init_state():
    ss = st.session_state
    ss.setdefault("draft", copy.deepcopy({k: v for k, v in presets()["s1_fire_floor4_near_stair5"].items()
                                           if k not in ("expect", "script")}))
    ss.setdefault("sim", None)
    ss.setdefault("picked", [])
    ss.setdefault("last_sel", [])
    ss.setdefault("floor_radio", "L3")
    ss.setdefault("message", None)
    ss.setdefault("playing", False)
    ss.setdefault("speed", 1)
    ss.setdefault("tl", 0)
    ss.setdefault("follow", True)
    ss.setdefault("presenter", False)
    ss.setdefault("poster_bg", True)
    ss.setdefault("scenario_choice", "s1_fire_floor4_near_stair5")
    ss.setdefault("start_error", None)


def run_planning(work, crowded=False, full=True, title="Planning routes"):
    """Run work(progress) on a background thread behind a loading screen that shows what it is doing, and
    return its result (or raise its error). full: a blank screen over the whole page; otherwise a card in
    the middle, the page (and the map) still visible behind it. Either way nothing else can be clicked, which
    would restart the page and abandon the planning. The thread makes no Streamlit calls."""
    state, result = viewmodel.loading_state(), {}

    def progress(stage, done, total, gid):
        state.update(stage=stage, done=done, total=total, gid=gid)

    def target():
        try:
            result["value"] = work(progress)
        except BaseException as e:         # handed back to the page below
            result["error"] = e

    screen, text = st.empty(), st.empty()
    screen.markdown(viewmodel.LOADING_CSS + (viewmodel.FULL_SCREEN if full else viewmodel.CARD), unsafe_allow_html=True)
    t0, shown = time.time(), None
    worker = threading.Thread(target=target, daemon=True)
    worker.start()
    while True:
        html = viewmodel.loading_html(state, time.time() - t0, crowded, title)
        if html != shown:
            text.markdown(html, unsafe_allow_html=True)
            shown = html
        if not worker.is_alive():
            break
        worker.join(0.2)
    screen.empty()
    text.empty()
    if "error" in result:
        raise result["error"]
    return result["value"]


def new_simulation(b, scn_name=None):
    ss = st.session_state
    scn = {k: v for k, v in ss.draft.items() if k != "description"}
    scn["name"] = scn_name or ss.draft.get("name", "scenario")
    ss.sim = run_planning(
        lambda progress: simulation.Simulation(scn, building=b, workdir=ROOT / "runs" / "app" / scn["name"],
                                               progress=progress),
        crowded=bool(scn.get("crowding")))
    ss.picked, ss.last_sel, ss.message = [], [], None
    ss.playing, ss.tl, ss.follow = False, 0, True
    counts = {f: sum(1 for g in ss.sim.groups.values() if b.floor(g["location"]) == f) for f in FLOORS}
    ss.floor_radio = max(FLOORS, key=lambda f: counts[f])


# ---------------------------------------------------------------------------------------------------
def sidebar(b):
    ss = st.session_state
    d = ss.draft
    locked = ss.sim is not None          # the setup is fixed while a run exists; "New scenario" unlocks it
    st.sidebar.title("EvacPlan-CSUF")
    st.sidebar.caption("Education Classroom building, 7 levels. A planner (Fast Downward) chooses routes; "
                       "a validator (VAL) checks every plan.")
    if locked:
        st.sidebar.info("A run is in progress, so the setup is locked. Press **New scenario** above the map "
                        "to change it or try another one.")
    names = list(presets())
    choice = st.sidebar.selectbox("Scenario", [BLANK] + names, key="scenario_choice", disabled=locked)
    if choice != ss.get("loaded_choice"):
        ss.loaded_choice = choice
        ss.draft = (blank_draft() if choice == BLANK else
                    copy.deepcopy({k: v for k, v in presets()[choice].items() if k not in ("expect", "script")}))
        ss.sim, ss.picked, ss.last_sel, ss.playing = None, [], [], False
        st.rerun()
    if d.get("description"):
        st.sidebar.caption(d["description"])

    d.setdefault("blocked", [])
    if d["blocked"]:
        st.sidebar.caption("Blocked from the start: " + ", ".join(b.label(i) for i in d["blocked"]))
    d["emergency"] = st.sidebar.selectbox("Emergency", EMERGENCIES, index=EMERGENCIES.index(d.get("emergency", "fire")),
                                          disabled=locked)
    d["directed_by_responders"] = st.sidebar.checkbox("Responders authorise elevators", bool(d.get("directed_by_responders")),
                                                      disabled=locked)
    if d["emergency"] == "hazmat":
        d["outdoor_release"] = st.sidebar.checkbox("Release is outside (all exits blocked)", bool(d.get("outdoor_release")),
                                                   disabled=locked)
    haz = node_choices(b, ("corridor", "zone", "stair", "room", "elevator"))
    d["hazard_locations"] = st.sidebar.multiselect(
        "Hazard at (fire / smoke / indoor release)", haz, default=[h for h in d.get("hazard_locations", []) if h in haz],
        format_func=fmt(b), disabled=locked)
    if d["hazard_locations"]:
        d["hazard_radius"] = st.sidebar.slider("Hazard spreads (steps along the corridor)", 0, 4, int(d.get("hazard_radius", 0)),
                                               disabled=locked)
    crowd = st.sidebar.checkbox("Limit people on the stairs", bool(d.get("crowding")), disabled=locked)
    if crowd:
        cap = st.sidebar.number_input("Groups per stair per wave (placeholder value)", 1, 10,
                                      int((d.get("crowding") or {}).get("stair_capacity", 2)), disabled=locked)
        d["crowding"] = {"stair_capacity": int(cap)}
    else:
        d.pop("crowding", None)

    st.sidebar.subheader("Groups")
    for k, g in enumerate(list(d["groups"])):
        c1, c2 = st.sidebar.columns([5, 1])
        c1.write("**%s** %s%s" % (g["id"], b.label(g["location"]), " (wheelchair)" if g.get("mobility_impaired") else ""))
        if c2.button("x", key="rm%d" % k, help="remove this group", disabled=locked):
            d["groups"].pop(k)
            st.rerun()
    if locked:
        return
    with st.sidebar.expander("Add a group", expanded=not d["groups"]):
        fl = st.selectbox("Floor", FLOORS, index=3, format_func=lambda f: FLOOR_TAG[f], key="addfloor")
        rooms = [i for i in node_choices(b, ("room", "restroom", "corridor", "zone")) if b.nodes[i]["floor"] == fl]
        loc = st.selectbox("Where", rooms, format_func=lambda i: b.label(i), key="addloc")
        mob = st.checkbox("Wheelchair / cannot use stairs", key="addmob")
        size = st.number_input("People", 1, 200, 20, key="addsize")
        if st.button("Add group", key="addbtn"):
            n = 1
            used = {g["id"] for g in d["groups"]}
            while "g%d" % n in used:
                n += 1
            d["groups"].append({"id": "g%d" % n, "location": loc, "mobility_impaired": bool(mob), "size": int(size)})
            st.rerun()
    if st.sidebar.button("Start", type="primary", disabled=not d["groups"], width="stretch", key="start_sidebar"):
        start()


def start(scn_name=None):
    """Start (or restart) a run: only note it and rerun, so plan_pending() can draw the loading screen
    before anything else is on the page."""
    st.session_state.pending = {"name": scn_name}
    st.rerun()


# Widgets that are not drawn during the loading run would be forgotten by Streamlit; writing their values
# back keeps them (display switches, speed, the chosen scenario and the setup tools).
KEEP_WHILE_PLANNING = ("presenter", "poster_bg", "speed", "scenario_choice", "setup_tool", "setup_mob",
                       "setup_size", "setup_floor")


def plan_pending(b):
    """Plan the run asked for by start(). A planning error is kept in start_error and shown on the setup screen."""
    ss = st.session_state
    request = ss.pop("pending", None)
    if request is None:
        return
    for key in KEEP_WHILE_PLANNING:
        if key in ss:
            ss[key] = ss[key]
    ss.start_error = None
    try:
        new_simulation(b, request["name"])
    except (ValueError, run.PlanInvalid, planner.PlannerError) as e:
        ss.sim = None
        ss.start_error = str(e)
    st.rerun()


def end_run():
    """Button callback for "New scenario": drop the run and go back to the setup, keeping the setup itself
    (groups, emergency, hazards, blocked-from-the-start places). Blocks added during the run lived only in
    the simulation, so they are not carried over. Display switches (poster map, presenter mode, speed) stay."""
    ss = st.session_state
    viewed = ss.get("floor_radio", "L3")
    ss.sim = None
    ss.playing, ss.message = False, None
    ss.tl, ss.follow = 0, True
    ss.picked, ss.last_sel = [], []
    ss.floor_radio = "L3"
    ss.setup_floor = viewed                 # set up on the floor you were just looking at
    ss.setup_msg, ss.start_error = "", None


def clear_setup():
    """Button callback for "Clear": an empty setup, and the sidebar's scenario list shows "(start blank)"."""
    ss = st.session_state
    ss.draft = blank_draft()
    ss.scenario_choice = ss.loaded_choice = BLANK
    ss.setup_msg, ss.start_error = "", None


# ---------------------------------------------------------------------------------------------------
def markers(view):
    """Group markers for the drawings, from one simulation frame (live or replayed)."""
    return [{"id": gid, "location": g["location"], "status": g["status"], "color": mapview.group_color(k),
             "trail": g["trail"], "route": g["route"]} for k, (gid, g) in enumerate(view["groups"].items())]


def banner(sim, view, live):
    s = viewmodel.stats(view, replans=sim.replans - 1, valid=sim.all_valid)
    where = "%s emergency" % sim.scn.get("emergency", "").capitalize()
    st.markdown(viewmodel.banner_html(s, where, replay=not live), unsafe_allow_html=True)


def _go_live():
    ss = st.session_state
    ss.tl = len(ss.sim.frames) - 1
    ss.follow = True


def controls(sim, b, live):
    ss = st.session_state
    c = st.columns([1.1, 1.1, 1.5, 1.1, 1, 1.25, 1.3])
    if c[0].button("Next step", type="primary", disabled=sim.done or not live, width="stretch"):
        ss.playing, ss.message = False, None
        sim.step()
        st.rerun()
    if c[1].button("Pause" if ss.playing else "Play", disabled=sim.done or not live, width="stretch"):
        ss.playing = not ss.playing
        st.rerun()
    c[2].select_slider("Speed (steps per second)", options=SPEEDS, key="speed")
    if c[3].button("Run to end", disabled=sim.done or not live, width="stretch"):
        ss.playing = False
        with st.spinner("Running..."):
            while not sim.done and sim.step_no < simulation.MAX_STEPS:
                sim.step()
        st.rerun()
    if c[4].button("Restart", width="stretch", help="Run the same scenario again from the start"):
        start(ss.sim.scn.get("name"))
    c[5].button("New scenario", on_click=end_run, width="stretch", key="new_scenario",
                help="End this run and go back to the setup to change it or build another one")
    if not live:
        c[6].button("Back to live", on_click=_go_live, type="primary", width="stretch")
    elif sim.done:
        if any(g["status"] == "stuck" for g in sim.groups.values()):
            c[6].error("Some groups are stuck.")
        else:
            c[6].success("Finished.")


def _on_timeline():
    """Only a drag by the user lands here (not the app's own updates), so it decides whether we follow live."""
    ss = st.session_state
    ss.follow = ss.tl >= len(ss.sim.frames) - 1


def timeline(sim):
    ss = st.session_state
    n = len(sim.frames)
    if n > 1:
        labels = unique_labels([f["label"] for f in sim.frames])
        st.select_slider("Timeline (drag back to replay an earlier moment)", options=list(range(n)), key="tl",
                         format_func=lambda i: labels[i], on_change=_on_timeline)


def block_panel(sim, b, live):
    ss = st.session_state
    st.markdown("**Change the situation**")
    options = node_choices(b, ("corridor", "zone", "stair", "elevator", "exit", "room", "restroom"))
    st.multiselect("Places to block / unblock (click the map or choose by name)", options, format_func=fmt(b), key="picked")
    blocked_now = sorted(sim.manual)
    c = st.columns([1, 1, 1])
    if c[0].button("Block", disabled=not ss.picked or not live, width="stretch"):
        _apply(sim, block=ss.picked)
    if c[1].button("Unblock", disabled=not live or not any(p in sim.manual for p in ss.picked), width="stretch"):
        _apply(sim, unblock=[p for p in ss.picked if p in sim.manual])
    if c[2].button("Clear selection", disabled=not ss.picked, width="stretch"):
        ss.clear_picks = True
        st.rerun()
    if blocked_now:
        st.caption("Blocked by you: " + ", ".join(b.label(i) for i in blocked_now))
    if sim.base_blocked:
        st.caption("Blocked by the emergency itself: %d place(s) (cannot be unblocked)" % len(sim.base_blocked))


def _apply(sim, block=(), unblock=()):
    ss = st.session_state
    ss.playing = False

    def work(progress):
        sim.progress = progress
        try:
            return sim.update(block=block, unblock=unblock)
        finally:
            sim.progress = None

    try:
        ev = run_planning(work, crowded=sim.crowded, full=False, title="Re-planning")
    except (ValueError, run.PlanInvalid, planner.PlannerError) as e:
        ss.message = "Could not apply: %s" % e
        st.rerun()
    sentences = viewmodel.change_sentences(ev)
    if ev["replanned"]:
        head = "<b>Re-planned in %.1f s, new plan verified.</b>" % ev["seconds"]
        ss.message = head + "<br>" + "<br>".join(sentences or ["Nobody's route actually changed."])
    else:
        ss.message = "Nobody's route was affected, so nobody re-planned."
    if ev["stuck"]:
        ss.message += "<br>No way out for: %s." % ", ".join(ev["stuck"])
    ss.clear_picks = True      # a widget's value can only be reset before it is drawn: do it at the next run
    st.rerun()


def overview_panel(sim, view, b):
    ss = st.session_state
    st.markdown("**The whole building** (click a level to open it)")
    fig = mapview.building_figure(b, markers(view), view["blocked"], floor=ss.floor_radio,
                                  height=520 if ss.presenter else 440)
    event = st.plotly_chart(fig, key="overview", on_select="rerun", selection_mode="points", width="stretch",
                            config={"displayModeBar": False})
    f = mapview.picked_floor(getattr(event, "selection", None) or {})
    if f and f != ss.get("ov_last"):
        ss.ov_last = f
        if f != ss.floor_radio:
            ss.floor_radio = f
            st.rerun()
    elif not f:
        ss.ov_last = None


def map_panel(sim, view, b):
    ss = st.session_state
    gm = markers(view)
    per_floor = {f: sum(1 for g in view["groups"].values() if b.floor(g["location"]) == f and g["status"] != "out") for f in FLOORS}
    floor = floor_picker("floor_radio", per_floor)
    ghosts = [{"route": r} for r in view["ghost"].values()]
    fig = mapview.floor_figure(floor, b, blocked=view["blocked"], groups=gm, picked=ss.picked, ghosts=ghosts,
                               height=860 if ss.presenter else 760, background=ss.poster_bg)
    event = st.plotly_chart(fig, key="map_%s" % floor, on_select="rerun", selection_mode="points",
                            width="stretch", config={"displaylogo": False, "scrollZoom": True})
    sel = mapview.picked_nodes(getattr(event, "selection", None) or {}, floor, b)
    fresh = [n for n in sel if n not in ss.last_sel]
    ss.last_sel = sel
    if fresh:
        ss.picked = ss.picked + [n for n in fresh if n not in ss.picked]
        st.rerun()
    st.markdown(mapview.legend_html(poster=ss.poster_bg), unsafe_allow_html=True)


SETUP_TOOLS = ["Add a group", "Set hazard (fire / smoke / release)", "Block a place", "Remove"]
GROUP_KINDS = ("room", "restroom", "corridor", "zone")
HAZARD_KINDS = ("corridor", "zone", "stair", "room", "elevator")
BLOCK_KINDS = ("corridor", "zone", "stair", "elevator", "exit", "room", "restroom")


def _toggle(lst, node):
    if node in lst:
        lst.remove(node)
        return False
    lst.append(node)
    return True


def apply_setup_click(b, d, tool, node):
    """Change the scenario draft for one click on the setup map. Returns a message for the user."""
    kind, name = b.nodes[node]["type"], b.label(node)
    if tool == SETUP_TOOLS[0]:
        if kind not in GROUP_KINDS:
            return "Groups start in a room or corridor, not at %s." % name
        used = {g["id"] for g in d["groups"]}
        n = 1
        while "g%d" % n in used:
            n += 1
        ss = st.session_state
        d["groups"].append({"id": "g%d" % n, "location": node, "mobility_impaired": bool(ss.get("setup_mob")),
                            "size": int(ss.get("setup_size", 20))})
        return "Added group g%d at %s." % (n, name)
    if tool == SETUP_TOOLS[1]:
        if kind not in HAZARD_KINDS:
            return "The hazard can't be placed at %s." % name
        hz = d.setdefault("hazard_locations", [])
        on = _toggle(hz, node)
        return "%s the hazard at %s." % ("Set" if on else "Cleared", name)
    if tool == SETUP_TOOLS[2]:
        if kind not in BLOCK_KINDS:
            return "%s can't be blocked." % name
        on = _toggle(d.setdefault("blocked", []), node)
        return "%s %s." % ("Blocked" if on else "Unblocked", name)
    here = [g for g in d["groups"] if g["location"] == node]
    out = []
    if here:
        d["groups"].remove(here[-1])
        out.append("group %s" % here[-1]["id"])
    for key, what in (("hazard_locations", "hazard"), ("blocked", "block")):
        if node in d.get(key, []):
            d[key].remove(node)
            out.append(what)
    return ("Removed %s at %s." % (" and ".join(out), name)) if out else "Nothing to remove at %s." % name


def setup_panel(b):
    """Scenario setup on the map: pick a tool, click places. Runs while no simulation exists."""
    ss = st.session_state
    d = ss.draft
    ss.setdefault("setup_floor", "L3")
    ss.setdefault("setup_nonce", 0)
    ss.setdefault("setup_msg", "")
    ss.setdefault("setup_tool", SETUP_TOOLS[0])
    top = st.columns([4.2, 1.1, 1.1])
    n = len(d["groups"])
    top[0].markdown("**Set up the scenario on the map** (%d group%s)" % (n, "" if n == 1 else "s"))
    top[1].button("Clear", on_click=clear_setup, width="stretch", key="clear_setup",
                  help="Remove every group, hazard and blocked place and start from a blank scenario")
    if top[2].button("Start", type="primary", disabled=not n, width="stretch", key="start_main"):
        start()
    if ss.start_error:
        st.error("Could not start: %s" % ss.start_error)
    c = st.columns([3.2, 1.1, 1.1])
    c[0].radio("Click does", SETUP_TOOLS, horizontal=True, key="setup_tool")
    c[1].checkbox("Wheelchair", key="setup_mob", help="New groups cannot use stairs")
    c[2].number_input("People", 1, 200, 20, key="setup_size")
    counts = {f: sum(1 for g in d["groups"] if b.floor(g["location"]) == f) for f in FLOORS}
    floor = floor_picker("setup_floor", counts)
    gm = [{"id": g["id"], "location": g["location"], "status": "walking", "color": mapview.group_color(k),
           "trail": [], "route": []} for k, g in enumerate(d["groups"])]
    shown_blocked = set(d.get("blocked", [])) | set(d.get("hazard_locations", []))
    fig = mapview.floor_figure(floor, b, blocked=shown_blocked, groups=gm, height=800 if ss.presenter else 720,
                               background=ss.poster_bg)
    event = st.plotly_chart(fig, key="setup_%s_%d" % (floor, ss.setup_nonce), on_select="rerun",
                            selection_mode="points", width="stretch", config={"displaylogo": False, "scrollZoom": True})
    sel = mapview.picked_nodes(getattr(event, "selection", None) or {}, floor, b)
    if sel:
        ss.setup_msg = " ".join(apply_setup_click(b, d, ss.setup_tool, n) for n in sel)
        ss.setup_nonce += 1            # a fresh chart has no selection, so the same place can be clicked again
        st.rerun()                     # (the browser puts the zoom back on the fresh chart: see keep_map_view)
    if ss.setup_msg:
        st.info(ss.setup_msg)
    st.markdown(mapview.legend_html(poster=ss.poster_bg, setup=True), unsafe_allow_html=True)
    st.caption("Press Start when the scenario looks right.")


def groups_panel(sim, view, b, live):
    st.markdown("**Groups**")
    for k, (gid, g) in enumerate(view["groups"].items()):
        color = mapview.group_color(k)
        nxt = ""
        live_g = sim.groups[gid]
        if live and g["status"] == "walking" and live_g["queue"]:
            nxt = " | next: " + simulation.describe(sim, live_g["queue"][0])
        st.markdown("<span style='color:%s;font-weight:700'>%s</span> &nbsp; %s &nbsp;|&nbsp; at %s%s" % (
            color, gid, STATUS_TEXT[g["status"]] + (" (%s)" % g["kind"] if g["kind"] else ""),
            b.label(g["location"]) + (" on " + FLOOR_TAG[b.floor(g["location"])] if b.floor(g["location"]) else ""), nxt),
            unsafe_allow_html=True)
        if live and g["status"] == "walking" and live_g["queue"]:
            with st.expander("Remaining plan for %s (%d actions)" % (gid, len(live_g["queue"]))):
                for i, a in enumerate(live_g["queue"], 1):
                    st.text("%2d. %s" % (i, simulation.describe(sim, a)))


def log_panel(sim, b):
    """One tab per group with its own story, oldest first, and an Events tab for what applies to everyone.
    Tab names never change (the selected tab is remembered by its name), so a group's state is the first
    line inside its tab, not part of the name."""
    st.markdown("**What has happened**")
    gids = list(sim.groups)
    where = lambda i: "%s on %s" % (b.label(i), FLOOR_TAG[b.floor(i)]) if b.floor(i) else b.label(i)  # noqa: E731
    stories, events = viewmodel.group_logs(
        sim.log, gids, b.label, lambda a: simulation.describe(sim, a),
        outcome={g: (sim.groups[g]["status"], where(sim.groups[g]["location"])) for g in gids})
    start = {g["id"]: g["location"] for g in sim.scn.get("groups", [])}
    tabs = st.tabs(gids + ["Events"], key="log_tabs")
    for k, gid in enumerate(gids):
        with tabs[k]:
            g = sim.groups[gid]
            st.markdown("<span style='color:%s;font-weight:700'>&#9679; %s</span> &nbsp;started in %s &nbsp;|&nbsp; "
                        "now %s, at %s" % (mapview.group_color(k), gid, where(start.get(gid, g["location"])),
                                           STATUS_TEXT[g["status"]], where(g["location"])), unsafe_allow_html=True)
            with st.container(height=260):
                for ln in stories[gid]:
                    st.text(ln)
                if not stories[gid]:
                    st.caption("Nothing yet. Press Next step or Play.")
    with tabs[-1]:
        with st.container(height=260):
            for ln in events:
                st.text(ln)
            if not events:
                st.caption("No blocks or building-wide events yet.")


def main():
    st.set_page_config(page_title="EvacPlan-CSUF", layout="wide")
    keep_map_view()
    b = building()
    init_state()
    ss = st.session_state
    if ss.pop("clear_picks", False):
        ss.picked = []
        ss.last_sel = []
    plan_pending(b)
    sidebar(b)
    st.markdown(viewmodel.CSS + (viewmodel.PRESENTER_CSS if ss.presenter else ""), unsafe_allow_html=True)
    head = st.columns([5, 1.4, 1.4])
    head[0].markdown("### Emergency evacuation planner")
    head[1].toggle("Poster map", key="poster_bg", help="Draw the floor maps on the building's evacuation posters; "
                   "off shows a plain map with the same positions")
    head[2].toggle("Presenter mode", key="presenter", help="Hide the sidebar and enlarge everything for a projector")
    sim = ss.sim
    if sim is None:
        st.write("Choose a scenario in the sidebar, or build one by clicking the map below, then press **Start**. "
                 "Routes come from an automated planner, and every plan is verified by an independent validator.")
        setup_panel(b)
        st.caption("Tip: after starting, press Play to watch groups walk, then block a stair or corridor on the route "
                   "and watch the plan change. Drag the timeline to replay.")
        return
    n = len(sim.frames)
    if ss.follow or ss.tl > n - 1:               # watching live: always show the newest frame
        ss.tl = n - 1
    view = sim.frames[ss.tl]
    live = ss.tl == n - 1
    banner(sim, view, live)
    if ss.message:                         # what the last Block / Unblock did, right under the banner where it is seen
        st.markdown("<div class='evac-card'>%s</div>" % ss.message, unsafe_allow_html=True)
    controls(sim, b, live)
    timeline(sim)
    left, right = st.columns([3, 1.25] if ss.presenter else [3, 1.6])
    with right:
        overview_panel(sim, view, b)       # a click here changes the floor, so it runs before the floor radio
    with left:
        map_panel(sim, view, b)            # a click here picks places, so it runs before the selection box
    with right:
        block_panel(sim, b, live)
        if ss.presenter:
            with st.expander("Groups and log"):
                groups_panel(sim, view, b, live)
                log_panel(sim, b)
        else:
            st.divider()
            groups_panel(sim, view, b, live)
            st.divider()
            log_panel(sim, b)
    if ss.playing:                         # autoplay: one step per refresh
        if sim.done or not live:
            ss.playing = False
        else:
            time.sleep(1.0 / float(ss.speed))
            ss.message = None
            sim.step()
            st.rerun()


main()
