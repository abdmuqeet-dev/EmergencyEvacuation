# EvacPlan-CSUF

An emergency evacuation planner for the Education Classroom building at CSUF (7 levels: Lower, 1st-6th).
A classical planner (Fast Downward, PDDL) chooses routes for groups of people. An independent validator
(VAL) checks every plan. A Streamlit app lets you build a scenario by clicking the floor map, then step
through the evacuation, block a stair or corridor mid-run, and watch the affected groups re-plan.

Team: Abdul Muqeet Ahmed, Ammar Mohiuddin, Siddhi Mane.

## What it does

- **Emergencies:** fire (primary), earthquake (wait for the shaking to stop, avoid glass) and hazmat
  (shelter in place when no exit is safe).
- **Planning:** one group per room or zone. Groups walk, use stairs, use elevators only when responders
  authorise them, leave the building, or shelter in place and notify police when no route exists.
- **Crowding:** each stair segment carries at most K groups per wave. Groups wait a wave or take the
  other stair.
- **Re-planning:** the simulation is stepped. Block or unblock places between steps and the affected groups
  re-plan from where they stand. Every re-plan is VAL-checked.
- **UI:** set up the scenario by clicking the map (add groups, set the hazard, block places, remove), then
  Next step / Play / Run to end, timeline replay, a before/after re-route view, a whole-building overview
  and a presenter mode for a projector.
  - **Maps:** each floor is drawn on the building's own evacuation poster, north up, with a map key that
    uses the same icons as the map. A "Poster map" switch shows a plain map instead. The zoom you choose is
    kept as you click and step, and double-click shows the whole floor again.
  - **What has happened:** one tab per group with its own steps, re-routes and result, plus an Events tab
    for the earthquake and every block or unblock.
  - **Starting over:** Restart, New scenario (back to the setup you ran) and Clear.
  - **Planning progress:** Start and Restart show a loading screen with the group being planned, a progress
    bar and the time taken; a re-plan after Block / Unblock shows the same as a card over the map.

## Setup (Windows)

The project runs natively on Windows. Python 3.14 is used via `py`; `python` on this machine is the Windows
Store shortcut.

```powershell
py -m venv .venv
.venv\Scripts\pip install -r requirements.txt
```

Fast Downward comes from the `up-fast-downward` wheel, which bundles `downward.exe`. VAL has no release
binaries, so it is built from source:

1. Install the Visual Studio "Desktop development with C++" workload.
2. Clone KCL-Planning/VAL into `third_party\VAL` (gitignored).
3. Run `tools\build_val.bat`, then copy `third_party\VAL\build\bin\Validate2.exe` to `tools\bin\validate.exe`
   (also gitignored). The paths in `build_val.bat` are specific to this machine; edit them for yours.

Check the toolchain: `tools\check_toy.ps1` solves a toy problem with Fast Downward and validates the plan with VAL.

## Run it

Start the app:

```powershell
.venv\Scripts\python -m streamlit run src\app.py
```

(`.venv\Scripts\streamlit run src\app.py` does the same, but Windows Smart App Control may block that
unsigned launcher.)

1. Pick a preset scenario in the sidebar, or choose "(start blank)".
2. Adjust it. Choose a tool above the map (Add a group, Set hazard, Block a place, Remove) and click places
   on the floor map. Use the floor buttons to change floor; the caption under each shows how many groups
   are there. The sidebar controls (emergency type, elevators, crowding limit, groups) still work.
3. Press **Start** (above the map, or in the sidebar). Step or play the evacuation.
4. Click places on the map, or choose them by name, and press **Block** / **Unblock**. Drag the timeline
   to replay an earlier moment.
5. Read the **What has happened** tabs: pick a group to follow just its steps, or Events for blocks and
   building-wide events. The **Map key** under the map explains every symbol.
6. **Restart** runs the same scenario again. **New scenario** ends the run and goes back to the setup with
   the same groups and hazards (blocks you added during the run are dropped); press **Clear** there for a
   blank scenario. The sidebar setup is locked while a run is in progress.

On the map, scroll to zoom, drag to move and double-click to see the whole floor. The **Poster map** switch
(top right) turns the poster off, and **Presenter mode** hides the sidebar and enlarges everything for a
projector.

Plan a single scenario from the command line:

```powershell
.venv\Scripts\python src\run.py tests\scenarios\s1_fire_floor4_near_stair5.json
```

This writes `problem.pddl` and `plan.txt` to `runs\<scenario name>\`, validates the plan with VAL and prints
it with room names.

## Tests and results

```powershell
.venv\Scripts\python src\suite.py                         # all scenarios; writes a local report to docs\RESULTS.md
.venv\Scripts\python -m unittest tests.test_phase7 -v     # map and UI tests (52 tests, about 25 s)
.venv\Scripts\python -m unittest tests.test_phase2 tests.test_phase3 tests.test_phase4 tests.test_phase5 tests.test_phase6   # planner tests (65 tests, about 40 s)
.venv\Scripts\python tools\check_costs.py                 # checks evacuation costs stay below the shelter costs
```

The scenario suite runs every file in `tests\scenarios\` against its `expect` block. A plan that VAL
rejects is a hard failure. All 11 scenarios pass.
Rerun `tools\check_costs.py` after changing `data\building.json` or the action costs.

**Browser checks.** Some behaviour only shows in a real browser, so two scripts drive the app in Chrome.
They need `pip install playwright` and Chrome, and the app running on a spare port:

```powershell
.venv\Scripts\python -m streamlit run src\app.py --server.port 8765 --server.headless true     # one terminal
.venv\Scripts\python tools\e2e_check.py 8765         # the demo walk-through; screenshots go to runs\e2e\
.venv\Scripts\python tools\e2e_floor_check.py 8765   # floor, zoom and timeline stay put while the scenario changes
```

## Floor maps

The maps are the building's evacuation posters, photographed, straightened and turned north-up. The app only
needs the straightened images in `docs\maps\rectified\` (committed); the original photos are needed only to
make them again.

1. Put the full-resolution photos in `docs\maps\posters\` as `L0.jpg` (Lower) to `L6.jpg` (6th). They are
   gitignored.
2. Run `.venv\Scripts\python tools\rectify_posters.py`. It finds each poster's corners, corrects the camera
   angle, turns the 2nd to 6th floor posters (their north points right) and writes
   `docs\maps\rectified\<floor>.jpg`. If a poster's corners are found wrong, set them in
   `docs\maps\posters\corners.json` (see the script).
3. `data\map_positions.json` places every node of `building.json` on those images, in image pixels. If you
   retake a photo, check the positions still sit on their rooms; if you add a node, give it a position
   (`tests.test_phase7` fails until every node has one). To look at a floor without starting the app, run
   `.venv\Scripts\python tools\preview_layout.py L3 [--plain]` (needs `kaleido`).

If an image is missing, that floor falls back to the plain map.

### Notes for developers

- Streamlit remembers a radio, tab, select slider or selectbox choice by its **displayed text**, and a
  changed or repeated text makes the widget jump to its first option. Keep option and tab names fixed and
  unique; put changing numbers (group counts, status) in captions or inside the content.
- Streamlit rebuilds a Plotly chart whenever its figure changes, which loses the zoom. `keep_map_view` in
  `src\app.py` restores each floor's view in the browser (every map is tagged with `layout.meta.view`).
- The map key and the map share their colours and symbols through constants in `src\mapview.py`.

## Repository layout

| Path | Contents |
|---|---|
| `src/` | Graph loader, rule layer, problem generator, planner wrapper, crowding, stepped simulation, map positions (`layout.py`) and map drawing and key (`mapview.py`), UI sentences and per-group log (`viewmodel.py`), Streamlit app (`app.py`) |
| `pddl/` | `domain.pddl`, hand-written problems, the toy domain |
| `data/building.json` | The hand-built building graph: all 7 levels, rooms, stairs, elevators, exits |
| `data/map_positions.json` | Where each node sits on its floor's poster image |
| `tests/` | Per-phase tests and `scenarios/` (JSON scenario files with expectations) |
| `tools/` | Toolchain scripts (VAL build, Fast Downward runner), cost check, poster straightening (`rectify_posters.py`), floor preview, and the browser checks (`e2e_check.py`, `e2e_floor_check.py`) |
| `docs/` | `maps/` (the evacuation posters: a PDF of the first photos and the straightened images) |
| `llm/` | Reserved for the LLM layer (not started) |

## Status

Phases 0-7 are done: setup, building graph, PDDL domain, problem generator and rule layer, crowding,
validation and scenario suite, re-planning, and the Streamlit UI (including maps drawn on the real posters,
a per-group log and a map key). Phase 8 (LLM announcements and an
LLM-plan-versus-VAL comparison) and Phase 9 (report, demo script) are not started.

## Known limits and placeholders

- The assembly area (A1), stair capacities (A4) and group sizes (A5) are placeholders until real values are supplied.
- `building.json` was read from posted evacuation maps. It still needs on-site checks: the exterior stairs,
  the unnumbered 2nd-floor stair, the east edge of the 1st floor and the Lower-floor "east" arrow.
- Map positions were read by eye off the posters and checked by drawing them back onto the images; the
  posters do not show doors. Routes are straight lines between graph places, so on the open 2nd floor (modelled
  as 8 areas) a route can cross a drawn room.
- The glass location in the earthquake scenario is illustrative. Glass corridors are not on the maps.
- Plans with many groups can take 30 seconds or more (the 12-group crowding scenario takes about 36 s).
