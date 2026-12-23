"""Find areas of a model that may not print properly.

The model is cut into layers, and each layer is compared with the one below it. See docs/mcp.md for what this can't detect.
All positions are in plate coordinates (X0 Y0 is the plate's centre). Heights are measured from the bottom of the model.
"""

import math

import numpy as np
import shapely

PLATE = (252.0, 199.0, 148.0)
NOZZLE = 0.4
RAFT_MARGIN = 5.24  # how far the raft reaches beyond the model, measured in docs/slicer.md
RAFT_HEIGHT = 1.38
OVERHANG_ANGLE = 50  # degrees from vertical; 45 is the usual limit, the rest is tolerance
MIN_OVERHANG_AREA = 1.0  # mm2, summed over the layers of one overhang
MIN_CONTACT_AREA = 25.0  # mm2
MAX_SLENDERNESS = 10  # height divided by the square root of the contact area
MIN_THIN_LENGTH = 2.0  # mm; shorter thin pieces are the tips of sharp corners
MIN_THIN_HEIGHT = 0.6  # mm; lower thin pieces are the tops of ridges
SUPPORT_REACH = 2.5  # mm; support lines are 2 mm apart
MIN_ISLAND_AREA = 0.5  # mm2; smaller ones that join the model within MIN_THIN_HEIGHT are only the lowest tip of a curve
MAX_FINDINGS = 50


class Mesh:
    """Triangles with shared corners."""

    def __init__(self, corners):
        points = np.asarray(corners, dtype=np.float64).reshape(-1, 3)
        self.points, index = np.unique(points, axis=0, return_inverse=True)
        faces = index.reshape(-1, 3)
        distinct = (faces[:, 0] != faces[:, 1]) & (faces[:, 1] != faces[:, 2]) & (faces[:, 2] != faces[:, 0])
        self.faces = faces[distinct]
        self.low, self.high = self.points.min(axis=0), self.points.max(axis=0)
        z = self.points[:, 2][self.faces]
        self.bottom, self.top = z.min(axis=1), z.max(axis=1)

    def open_edges(self):
        """Count the edges that are not shared by an even number of triangles."""
        edges = np.sort(np.concatenate([self.faces[:, [0, 1]], self.faces[:, [1, 2]], self.faces[:, [2, 0]]]), axis=1)
        counts = np.unique(edges, axis=0, return_counts=True)[1]
        return int(np.count_nonzero(counts % 2))

    def section(self, z):
        """Return the solid area of the model at height z. Bodies may overlap or touch; cavities are left open."""
        faces = self.faces[(self.bottom < z) & (self.top >= z)]
        if not len(faces):
            return shapely.Polygon()
        starts, ends = faces, np.roll(faces, -1, axis=1)
        under = self.points[:, 2] < z
        # Each triangle has one edge going up through z and one going down. The cut runs from the first to the second, so
        # the solid is always on the same side of it.
        cut = np.stack([self._cross(starts[edge], ends[edge], z) for edge in
                        (under[starts] & ~under[ends], ~under[starts] & under[ends])], axis=1)
        cut = cut[np.any(cut[:, 0] != cut[:, 1], axis=1)]
        cells = shapely.get_parts(shapely.polygonize([shapely.union_all(shapely.linestrings(cut))]))
        if not len(cells):
            return shapely.Polygon()
        inside = shapely.get_coordinates(shapely.point_on_surface(cells))
        return shapely.union_all(cells[[self._winding(cut, x, y) != 0 for x, y in inside]])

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
        rest = part.difference(core.buffer(radius + 0.001, join_style="mitre"))
        pieces += [piece for piece in polygons(rest) if piece.length / 2 >= MIN_THIN_LENGTH]
    return pieces


def check(corners, layer_height, raft, supports=None):
    """Return (findings, notes) for a model that is already placed on the plate.

    supports: None for a print without supports, or a function that gives the support lines just below a height.
    """
    mesh = Mesh(corners)
    findings = outside_volume(mesh, raft)
    notes = []
    open_edges = mesh.open_edges()
    if open_edges:
        notes.append(f"The model is not watertight ({open_edges} open edges). The checks may miss or invent problems; repair it first.")

    height = float(mesh.high[2])
    count = max(1, math.ceil(height / layer_height - 0.5))
    if height > PLATE[2] * 2:
        notes.append("The model is far too high, so only its size was checked.")
        return findings, notes

    allowed = layer_height * math.tan(math.radians(OVERHANG_ANGLE))
    trails = {"steep_overhang": [], "unsupported_island": [], "thin_wall": []}
    active = {kind: [] for kind in trails}
    below = None
    for layer in range(count):
        area = mesh.section(min((layer + 0.5) * layer_height, height * (1 - 1e-6)))
        found = {"steep_overhang": [], "unsupported_island": [], "thin_wall": thin_pieces(area)}
        if below is None:
            findings += small_contact(area, height, raft)
        else:
            held = shapely.Polygon()
            if supports:
                lines = supports(layer * layer_height)
                held = shapely.union_all(shapely.buffer(lines, SUPPORT_REACH)) if len(lines) else held
            grown = below.buffer(allowed, join_style="mitre")
            for part in polygons(area):
                if not part.intersects(below):
                    if part.difference(held).area > 0.2 * part.area:
                        found["unsupported_island"].append(part)
                else:
                    found["steep_overhang"] += polygons(part.difference(grown).difference(held))
        for kind, pieces in found.items():
            active[kind] = follow(trails[kind], active[kind], layer, pieces, below)
        below = area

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
        notes.append(f"{len(findings)} findings; only the first {MAX_FINDINGS} are listed.")
    return findings[:MAX_FINDINGS], notes
