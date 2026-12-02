r"""Quick look at a floor map: writes runs/layout_L<n>.png (poster background; add --plain for the plain map)
via plotly + kaleido. Usage: .venv\Scripts\python tools\preview_layout.py L3 [L4 ...] [--plain]"""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
import mapview  # noqa: E402

plain = "--plain" in sys.argv
for f in ([a for a in sys.argv[1:] if a != "--plain"] or ["L0"]):
    fig = mapview.floor_figure(f, background=not plain)
    out = ROOT / "runs" / ("layout_%s.png" % f)
    fig.write_image(str(out), width=1500, height=1100)
    print(out)
