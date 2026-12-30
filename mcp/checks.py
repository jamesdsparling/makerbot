"""Find areas of a model that may not print properly.

The model is cut into layers, and each layer is compared with the one below it. See docs/mcp-server.md for what this can't detect.
All positions are in plate coordinates (X0 Y0 is the plate's centre). Heights are measured from the bottom of the model.
"""

import math
from collections import Counter

import numpy as np
import shapely

PLATE = (252.0, 199.0, 148.0)
NOZZLE = 0.4
RAFT_MARGIN = 5.24  # how far the raft reaches beyond the model, measured in docs/slicing.md
RAFT_HEIGHT = 1.38
OVERHANG_ANGLE = 50  # degrees from vertical; 45 is the usual limit, the rest is tolerance
MIN_OVERHANG_AREA = 1.0  # mm2, summed over the layers of one overhang
MIN_CONTACT_AREA = 25.0  # mm2
MAX_SLENDERNESS = 10  # height divided by the square root of the contact area
MIN_THIN_LENGTH = 2.0  # mm; shorter thin pieces are the tips of sharp corners
MIN_THIN_HEIGHT = 0.6  # mm; lower thin pieces are the tops of ridges
SUPPORT_REACH = 2.5  # mm; support lines are 2 mm apart
MIN_ISLAND_AREA = 0.5  # mm2; smaller ones that join the model within MIN_THIN_HEIGHT are only the lowest tip of a curve
GAP = 0.05  # mm; wider gaps in an outline are not closed
SHIFTS = (0, 0.01, -0.01)  # mm; heights to try, since a level surface exactly at the first one may be uneven
GRID = 0.0001  # mm; geometry is rounded to this, which keeps shapely from failing on nearly equal lines
MAX_FINDINGS = 50


class Mesh:
    """Triangles with shared corners."""

    def __init__(self, corners):
        points = np.asarray(corners, dtype=np.float64).reshape(-1, 3)
        self.low, self.high = points.min(axis=0), points.max(axis=0)
        self.points, index = np.unique(points, axis=0, return_inverse=True)
        faces = index.reshape(-1, 3)
        distinct = (faces[:, 0] != faces[:, 1]) & (faces[:, 1] != faces[:, 2]) & (faces[:, 2] != faces[:, 0])
        self.faces = faces[distinct]
        z = self.points[:, 2][self.faces]
        self.bottom, self.top = z.min(axis=1), z.max(axis=1)

    def section(self, z):
        """Return (area, fault): the solid area of the model at height z, and a point where it could not be read or None.

        The area is None when an outline is open. With a fault and an area, only a body at the fault is missing from the area.
        """
        first = None
        for shift in SHIFTS:
            result = self._section(z + shift)
            if result[1] is None:
                return result
            first = first or result
        return first

    def _section(self, z):
        """Read one exact height. Bodies may overlap or touch; cavities are left open."""
        faces = self.faces[(self.bottom < z) & (self.top >= z)]
        if not len(faces):
            return shapely.Polygon(), None
        starts, ends = faces, np.roll(faces, -1, axis=1)
        under = self.points[:, 2] < z
        # Each triangle has one edge going up through z and one going down. The cut runs from the first to the second, so
        # the solid is always on the same side of it.
        cut = np.stack([self._cross(starts[edge], ends[edge], z) for edge in
                        (under[starts] & ~under[ends], ~under[starts] & under[ends])], axis=1)
        bridges, fault = self._close(cut)
        if fault is not None:
            return None, fault
        area = self._solid(np.concatenate([cut, bridges]))
        # Every cut has to be in the area or on its edge. Otherwise a body was lost, for example one without thickness.
        middles = cut.mean(axis=1)
        lost = np.flatnonzero(~shapely.dwithin(shapely.points(middles), area, GAP))
        return area, middles[lost[0]] if len(lost) else None

    @staticmethod
    def _close(cut):
        """Return short lines that close the gaps in the outlines, and an end where a gap is too wide or None.

        The cuts themselves stay as they are, so closing a gap can't change or remove another outline.
        """
        ends, index = np.unique(cut.reshape(-1, 2), axis=0, return_inverse=True)
        start, end = index.reshape(-1, 2).T
        # In closed outlines as many cuts leave a point as arrive there.
        balance = np.bincount(end, minlength=len(ends)) - np.bincount(start, minlength=len(ends))
        stops = ends[np.repeat(np.arange(len(ends)), np.maximum(balance, 0))]
        goes_on = ends[np.repeat(np.arange(len(ends)), np.maximum(-balance, 0))]
        if not len(stops):
            return np.empty((0, 2, 2)), None
        tree = shapely.STRtree(shapely.points(goes_on))
        one, other = tree.query(shapely.points(stops), predicate="dwithin", distance=GAP)
        nearest_first = np.argsort(np.linalg.norm(stops[one] - goes_on[other], axis=1), kind="stable")
        partner, taken = {}, set()
        for i, j in zip(one[nearest_first].tolist(), other[nearest_first].tolist()):
            if i not in partner and j not in taken:
                partner[i] = j
                taken.add(j)
        for i, stop in enumerate(stops):
            if i not in partner:
                return np.empty((0, 2, 2)), stop
        return np.stack([stops, goes_on[[partner[i] for i in range(len(stops))]]], axis=1), None

    def _solid(self, cut):
        cells = shapely.get_parts(shapely.polygonize([shapely.union_all(shapely.linestrings(cut), grid_size=GRID)]))
        if not len(cells):
            return shapely.Polygon()
        inside = shapely.get_coordinates(shapely.point_on_surface(cells))
        return shapely.union_all(cells[[self._winding(cut, x, y) != 0 for x, y in inside]], grid_size=GRID)

    def _cross(self, start, end, z):
        # Every edge is taken in the same direction, so that neighbouring triangles get exactly the same point.
        a, b = self.points[np.minimum(start, end)], self.points[np.maximum(start, end)]
        return a[:, :2] + (b - a)[:, :2] * ((z - a[:, 2]) / (b[:, 2] - a[:, 2]))[:, None]

    @staticmethod
    def _winding(cut, x, y):
        """Count how often the cuts go around a point: 0 is outside the solid."""
        (x0, y0), (x1, y1) = cut[:, 0].T, cut[:, 1].T
        rows = np.flatnonzero((y0 <= y) != (y1 <= y))
        x0, y0, x1, y1 = x0[rows], y0[rows], x1[rows], y1[rows]
        right = x0 + (y - y0) / (y1 - y0) * (x1 - x0) > x
        return int(np.sum(np.where(y1 > y0, 1, -1)[right]))


def minus(area, other):
    return shapely.difference(area, other, grid_size=GRID)


def polygons(area):
    return [part for part in shapely.get_parts(shapely.get_parts(area)) if part.geom_type == "Polygon" and part.area > 1e-6]


class Trail:
    """Pieces of one kind that touch each other on consecutive layers."""

    def __init__(self):
        self.pieces = []  # (layer, polygon, below)

    def summary(self, layer_height):
        layers = [layer for layer, _, _ in self.pieces]
        bounds = [piece.bounds for _, piece, _ in self.pieces]
        low = [min(column) for column in zip(*bounds)]
        high = [max(column) for column in zip(*bounds)]
        _, piece, below = max(self.pieces, key=lambda item: item[1].area)
        spot = piece.representative_point()
        return {
            "x_mm": round(spot.x, 2),
            "y_mm": round(spot.y, 2),
            "height_mm": [round(min(layers) * layer_height, 2), round((max(layers) + 1) * layer_height, 2)],
            "area_x_mm": [round(low[0], 2), round(high[2], 2)],
            "area_y_mm": [round(low[1], 2), round(high[3], 2)],
        }, piece, below


def follow(trails, active, layer, pieces, below):
    """Add this layer's pieces to the trails they continue. Return the trails that can go on to the next layer."""
    continued = {}
    for piece in pieces:
        near = [trail for trail in active if any(piece.distance(old) < NOZZLE for n, old, _ in trail.pieces[-20:] if n == layer - 1)]
        trail = near[0] if near else Trail()
        if not near:
            trails.append(trail)
        for other in near[1:]:
            trail.pieces += other.pieces
            trail.pieces.sort(key=lambda item: item[0])
            active.remove(other)
            trails.remove(other)
            continued.pop(id(other), None)
        trail.pieces.append((layer, piece, below))
        continued[id(trail)] = trail
    return list(continued.values())


def lasting(place):
    low, high = place["height_mm"]
    return high - low > MIN_THIN_HEIGHT - 0.001


def reach(piece, below):
    """Return the largest distance from a point of the piece to the layer below."""
    points = shapely.points(shapely.get_coordinates(shapely.segmentize(piece, 0.5)))
    middle = shapely.get_point(shapely.maximum_inscribed_circle(piece, 0.05), 0)
    return float(max(shapely.distance(points, below).max(), shapely.distance(middle, below)))


def outside_volume(mesh, raft):
    findings = []
    margin = RAFT_MARGIN if raft else 0
    centre = [round(float(value), 2) for value in (mesh.low + mesh.high) / 2]
    note = " (raft included)" if raft else ""
    for axis, name in enumerate("XY"):
        limit = PLATE[axis] / 2
        low, high = mesh.low[axis] - margin, mesh.high[axis] + margin
        for over, edge in ((-limit - low, -limit), (high - limit, limit)):
            if over > 0.001:
                spot = list(centre)
                spot[axis] = edge
                findings.append({
                    "check": "outside_build_volume", "x_mm": spot[0], "y_mm": spot[1],
                    "height_mm": [0.0, round(float(mesh.high[2]), 2)],
                    "message": f"The print{note} goes {over:.2f} mm past the plate edge at {name} {edge:g}.",
                })
    top = mesh.high[2] + (RAFT_HEIGHT if raft else 0)
    if top > PLATE[2] + 0.001:
        findings.append({
            "check": "outside_build_volume", "x_mm": centre[0], "y_mm": centre[1],
            "height_mm": [PLATE[2] - (RAFT_HEIGHT if raft else 0), round(float(mesh.high[2]), 2)],
            "message": f"The print{note} is {top:.2f} mm high; the limit is {PLATE[2]:g} mm.",
        })
    return findings


def small_contact(first, height, raft):
    findings = []
    where = "raft" if raft else "plate"
    contacts = polygons(first)
    for part in contacts:
        if part.area < MIN_CONTACT_AREA:
            findings.append((part, f"Only {part.area:.1f} mm2 touches the {where} here; it may come loose."))
    total = sum(part.area for part in contacts)
    if contacts and not findings and height > MAX_SLENDERNESS * math.sqrt(total):
        findings.append((max(contacts, key=lambda part: part.area),
                         f"The model is {height:.1f} mm high on {total:.1f} mm2 of contact with the {where}; it may tip or come loose."))
    result = []
    for part, message in findings:
        spot, bounds = part.representative_point(), part.bounds
        result.append({
            "check": "small_first_layer_contact", "x_mm": round(spot.x, 2), "y_mm": round(spot.y, 2), "height_mm": [0.0, 0.0],
            "area_x_mm": [round(bounds[0], 2), round(bounds[2], 2)], "area_y_mm": [round(bounds[1], 2), round(bounds[3], 2)],
            "message": message,
        })
    return result


def thin_pieces(area):
    """Return the parts of a layer that are narrower than the nozzle."""
    radius = NOZZLE / 2 - 0.005
    pieces = []
    for part in polygons(area):
        core = part.buffer(-radius, join_style="mitre")
        if core.is_empty:
            pieces.append(part)
            continue
        rest = minus(part, core.buffer(radius + 0.005, join_style="mitre"))
        pieces += [piece for piece in polygons(rest) if piece.length / 2 >= MIN_THIN_LENGTH]
    return pieces


def compare(area, below, allowed, lines):
    """Return the pieces of a layer that are not held by the layer below or by support lines, and its thin pieces."""
    found = {"steep_overhang": [], "unsupported_island": [], "thin_wall": thin_pieces(area)}
    if below is None:
        return found
    held = shapely.union_all(shapely.buffer(lines, SUPPORT_REACH), grid_size=GRID)
    grown = below.buffer(allowed, join_style="mitre")
    for part in polygons(area):
        if part.intersects(below):
            found["steep_overhang"] += polygons(minus(minus(part, grown), held))
        elif minus(part, held).area > 0.2 * part.area:
            found["unsupported_island"].append(part)
    return found


def not_checked(unread, layer_height, count):
    """Turn the layers that could not be read into findings, one for each run of layers."""
    findings = []
    runs = []
    for layer, x, y, gap in unread:
        if runs and runs[-1]["last"] == layer - 1 and runs[-1]["gap"] == gap:
            runs[-1]["last"] = layer
        else:
            runs.append({"first": layer, "last": layer, "x": x, "y": y, "gap": gap})
    for run in runs:
        layers = f"{run['last'] - run['first'] + 1} of {count} layers"
        message = f"The model is empty here ({layers}): it has a gap, or its mesh is broken." if run["gap"] else \
            f"COULD NOT BE CHECKED ({layers}): the mesh is broken here, for example at this position. Problems at these heights " \
            "may be missing from this list. Repair the model and check again."
        findings.append({
            "check": "could_not_check", "x_mm": round(run["x"], 2), "y_mm": round(run["y"], 2),
            "height_mm": [round(run["first"] * layer_height, 2), round((run["last"] + 1) * layer_height, 2)], "message": message,
        })
    return findings


def check(corners, layer_height, raft, supports=None):
    """Return (findings, notes) for a model that is already placed on the plate.

    supports: None for a print without supports, or a function that gives the support lines just below a height.
    """
    mesh = Mesh(corners)
    findings = outside_volume(mesh, raft)
    notes = []

    height = float(mesh.high[2])
    count = max(1, math.ceil(height / layer_height - 0.5))
    if height > PLATE[2] * 2:
        notes.append("The model is far too high, so only its size was checked.")
        return findings, notes

    allowed = layer_height * math.tan(math.radians(OVERHANG_ANGLE))
    trails = {"steep_overhang": [], "unsupported_island": [], "thin_wall": []}
    active = {kind: [] for kind in trails}
    middle = (mesh.low + mesh.high)[:2] / 2
    below = None  # the layer below, if it could be read
    unread = []  # (layer, x, y, whether it is a gap)
    broken = None  # where the layer below could not be read
    for layer in range(count):
        try:
            area, fault = mesh.section(min((layer + 0.5) * layer_height, height * (1 - 1e-6)))
            if area is not None:
                found = compare(area, below, allowed, supports(layer * layer_height) if supports else [])
        except shapely.errors.GEOSException:  # raised for outlines that are too tangled
            area, fault = None, middle
        if fault is not None:
            unread.append((layer, *fault.tolist(), False))
        if area is None:
            active = {kind: [] for kind in trails}
            below, broken = None, fault
            continue
        if broken is not None and fault is None:
            # Nothing to compare this layer with, so its overhangs and islands are unknown.
            unread.append((layer, *broken.tolist(), False))
        broken = None
        if area.is_empty and fault is None and layer < count - 1:
            unread.append((layer, *middle.tolist(), True))
        if layer == 0:
            findings += small_contact(area, height, raft)
        for kind, pieces in found.items():
            active[kind] = follow(trails[kind], active[kind], layer, pieces, below)
        below = area

    findings = not_checked(unread, layer_height, count) + findings
    unheld = " and the slicer put no support there" if supports else ""
    for trail in trails["unsupported_island"]:
        place, piece, _ = trail.summary(layer_height)
        if piece.area < MIN_ISLAND_AREA and not lasting(place):
            continue
        findings.append({"check": "unsupported_island", **place,
                         "message": f"A separate part of {piece.area:.1f} mm2 starts in the air{unheld}."})
    overhangs = [(sum(piece.area for _, piece, _ in trail.pieces), trail) for trail in trails["steep_overhang"]]
    for area, trail in sorted(overhangs, key=lambda item: -item[0]):  # largest first
        if area < MIN_OVERHANG_AREA:
            break
        place, piece, under = trail.summary(layer_height)
        out = reach(piece, under)
        angle = math.degrees(math.atan2(out, layer_height))
        shape = f"A flat underside reaches {out:.1f} mm past the layer below" if angle > 80 \
            else f"The surface leans out about {angle:.0f} degrees from vertical"
        findings.append({"check": "steep_overhang", **place, "reach_mm": round(out, 2), "unsupported_area_mm2": round(area, 1),
                         "message": shape + unheld + "."})
    for trail in trails["thin_wall"]:
        place, piece, _ = trail.summary(layer_height)
        if not lasting(place):
            continue
        width = 2 * shapely.length(shapely.maximum_inscribed_circle(piece, 0.005))
        findings.append({"check": "thin_wall", **place, "width_mm": round(float(width), 2),
                         "message": f"About {width:.2f} mm wide; the nozzle is {NOZZLE} mm. The slicer prints it as one line: thicker than designed, and weak."})
    if len(findings) > MAX_FINDINGS:
        counts = Counter(item["check"] for item in findings)
        total = ", ".join(f"{number} {name}" for name, number in counts.items())
        notes.append(f"Only the first {MAX_FINDINGS} of {len(findings)} findings are listed. All: {total}.")
    return findings[:MAX_FINDINGS], notes
