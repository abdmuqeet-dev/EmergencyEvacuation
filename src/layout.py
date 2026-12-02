"""Floor layouts: an (x, y) position for every node of data/building.json, north up, read off the posters.

Every position comes from data/map_positions.json, in pixels of the straightened, north-up poster
image docs/maps/rectified/<floor>.jpg (made by tools/rectify_posters.py from the poster photos).
Rooms sit on their room number, corridors on the corridor's centre line, stairs, elevators and exits
on their symbol. The map can therefore be drawn on top of the poster image.

Frame: one unit is one image pixel; x grows east (image right), y grows north, so y = -(image row).
The image's top-left corner is (0, 0) and it spans x 0..width, y -height..0.

Node ids on L2-L6 keep the poster's page directions (see docs/PROJECT_PLAN.md, Phase 1): on L3-L6
c_n_* is the WEST corridor, c_e_* the NORTH one, c_s_* the EAST one and c_w_* the SOUTH one. The
coordinates are compass coordinates, so every floor is drawn north-up.

Room boxes (for the plain map without the poster) are sized so that no two overlap and none covers
a stair, elevator or exit. The assembly node is not placed (the exits lead out of the building).
"""
import json
import os

import graph

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
POSITIONS = os.path.join(ROOT, "data", "map_positions.json")
IMAGE_DIR = os.path.join(ROOT, "docs", "maps", "rectified")
ROOM_W, ROOM_H = 96, 64          # largest room box, in image pixels
MIN_SIDE = 18                    # smallest room box side
FIXED = ("stair", "elevator", "exit")


def image_path(floor):
    return os.path.join(IMAGE_DIR, floor + ".jpg")


class Layout:
    def __init__(self, building=None, positions=POSITIONS):
        self.b = building or graph.Building()
        with open(positions, encoding="utf-8") as fh:
            raw = json.load(fh)
        self.floors = list(graph.FLOOR_ORDER)
        self.pos = {}
        for f in self.floors:
            for i, (px, py) in raw.get(f, {}).items():
                if i in self.b.nodes:
                    self.pos[i] = (float(px), -float(py))
        self.sizes = {}          # room id -> (w, h) of the box drawn for it
        for f in self.floors:
            self._size_rooms(f)

    def _nodes_of(self, floor):
        return [i for i, n in self.b.nodes.items() if n.get("floor") == floor]

    def _size_rooms(self, floor):
        """Largest boxes up to ROOM_W x ROOM_H that keep rooms apart from each other and off stairs/exits.
        Two boxes overlap only if they overlap on both axes, so each conflict is settled by shrinking the
        axis on which the two centres are further apart (relative to the box size)."""
        ids = [i for i in self._nodes_of(floor) if i in self.pos]
        rooms = sorted(i for i in ids if self.b.nodes[i]["type"] in ("room", "restroom"))
        points = [self.pos[i] for i in ids if self.b.nodes[i]["type"] in FIXED]
        hw = {r: ROOM_W / 2 for r in rooms}
        hh = {r: ROOM_H / 2 for r in rooms}

        def settle(dx, dy, wsum, hsum):
            """Which axis to shrink, and the half-size limit on it; None if the boxes do not overlap."""
            if dx >= wsum or dy >= hsum:
                return None
            return ("w", dx) if dx / wsum >= dy / hsum else ("h", dy)

        for _ in range(4):           # shrinking only ever helps, a few passes settle every pair
            changed = False
            for k, a in enumerate(rooms):
                ax, ay = self.pos[a]
                for c in rooms[k + 1:]:
                    cx, cy = self.pos[c]
                    s = settle(abs(ax - cx), abs(ay - cy), hw[a] + hw[c], hh[a] + hh[c])
                    if s:
                        lim = max(s[1] / 2 - 1, MIN_SIDE / 2)
                        side = hw if s[0] == "w" else hh
                        side[a], side[c] = min(side[a], lim), min(side[c], lim)
                        changed = True
                for px, py in points:
                    s = settle(abs(ax - px), abs(ay - py), hw[a], hh[a])
                    if s:
                        side = hw if s[0] == "w" else hh
                        side[a] = min(side[a], max(s[1] - 1, MIN_SIDE / 2))
                        changed = True
            if not changed:
                break
        for r in rooms:
            self.sizes[r] = (2 * hw[r], 2 * hh[r])

    def bounds(self, floor, pad=90):
        """x0, x1, y0, y1 around every node on the floor."""
        pts = [self.pos[i] for i in self._nodes_of(floor) if i in self.pos]
        xs, ys = [p[0] for p in pts], [p[1] for p in pts]
        return min(xs) - pad, max(xs) + pad, min(ys) - pad, max(ys) + pad
