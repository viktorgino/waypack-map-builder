"""Areas and positions of the relations of OpenStreetMap, from the lines that extract.py has collected

Everything is in the Mercator projection of projection.py.
"""

from collections import defaultdict

import numpy
import shapely

from waypack.projection import metres, project, project_line, scale, unproject


class Relations:
    """
    :param objects: what extract.py wrote
    """

    def __init__(self, objects):
        self._ways = objects["ways"]
        self._nodes = objects["nodes"]

    def area(self, relation, gap=0, missing_part=0):
        """
        The area inside of the lines of a relation

        :param gap: Metres. If lines are missing at the edge of the extract, holes up to this size are closed
        :param missing_part: How many of the lines may be missing for that, from 0 to 1
        :return: `None` if it isn't complete
        """
        lines, missing, count = [], 0, 0
        for kind, ref, _ in relation["members"]:
            if kind != "w":
                continue
            count += 1
            way = self._ways.get(ref)
            if way and way[3]:
                lines.append((way[0], way[1], project_line(way[2])))
            else:
                missing += 1
        rings, loose = self._connect(lines)
        if loose or missing:
            if not gap or missing > count * missing_part:
                return None
            if not self._close_gaps(rings, loose, gap):
                return None
        if not rings:
            return None
        # An area inside of another one is a hole. A line may touch or cross itself, that needs a point there first.
        area = shapely.build_area(shapely.node(shapely.multilinestrings([shapely.linestrings(ring) for ring in rings])))
        return None if shapely.is_empty(area) else area

    @staticmethod
    def _connect(lines):
        """Puts lines together that have the same node at their ends. Returns the closed ones and the others."""
        ends = defaultdict(list)
        for i, line in enumerate(lines):
            ends[line[0]].append(i)
            ends[line[1]].append(i)
        used, rings, loose = set(), [], []
        for i, (first, last, points) in enumerate(lines):
            if i in used:
                continue
            used.add(i)
            parts = [points]
            while first != last:
                j = next((j for j in ends[last] if j not in used), None)
                if j is None:
                    break
                used.add(j)
                if lines[j][0] == last:
                    parts.append(lines[j][2][1:])
                    last = lines[j][1]
                else:
                    parts.append(lines[j][2][-2::-1])
                    last = lines[j][0]
            line = numpy.concatenate(parts)
            if first == last and len(line) > 3:
                rings.append(line)
            else:
                loose.append(line)
        return rings, loose

    @staticmethod
    def _close_gaps(rings, loose, gap):
        """Connects each end with the nearest one, but only over short distances"""
        loose = list(loose)
        while loose:
            line = loose.pop(0)
            end = line[-1]
            choices = [(numpy.hypot(*(end - line[0])), -1, 0)]
            for i, other in enumerate(loose):
                choices += [(numpy.hypot(*(end - other[0])), i, 1), (numpy.hypot(*(end - other[-1])), i, -1)]
            distance, i, direction = min(choices)
            if distance * scale(unproject(*end)) > gap:
                return False
            if i < 0:
                if len(line) > 2:
                    rings.append(numpy.concatenate((line, line[:1])))
            else:
                loose[i] = numpy.concatenate((line, loose[i][::direction]))
        return True

    def position(self, relation):
        """What the mapper marked, a point in the main part of the area, or the member in the middle of a group"""
        for wanted in ("label", "admin_centre", "main_entrance", "entrance"):
            for kind, ref, role in relation["members"]:
                if kind == "n" and role == wanted and ref in self._nodes:
                    return self._nodes[ref]
        if relation["type"] not in ("site", "junction"):
            area = self.area(relation)
            if area is not None:
                return inner_point(main_part(area))
            ways = [self._ways.get(ref) for kind, ref, _ in relation["members"] if kind == "w"]
            if not all(way and way[3] for way in ways):
                return None  # the edge of the extract cuts it
            # everything is there, but the lines aren't closed. It is a thing of the map all the same.
        points = [self._nodes[ref] for kind, ref, _ in relation["members"] if kind == "n" and ref in self._nodes]
        for kind, ref, _ in relation["members"]:
            way = self._ways.get(ref) if kind == "w" else None
            if way:
                line = project_line(way[2])
                if way[0] == way[1] and len(line) > 3:
                    points.append(inner_point(shapely.make_valid(shapely.polygons(line))))
                else:
                    points.append(unproject(*line[len(line) // 2]))
        return nearest_to_middle(points)


def nearest_to_middle(points):
    if not points:
        return None
    middle = sum(p[0] for p in points) // len(points), sum(p[1] for p in points) // len(points)
    return min(points, key=lambda p: (metres(p, middle), p))


def inner_point(area):
    """The centre of an area if it lies inside, otherwise a point that does"""
    centre = shapely.centroid(area)
    if shapely.is_empty(centre):
        centre = shapely.points(shapely.get_coordinates(area)[0])
    elif not shapely.intersects(area, centre):
        centre = shapely.point_on_surface(area)
    return unproject(shapely.get_x(centre), shapely.get_y(centre))


def main_part(area):
    """The largest part, but one that is near to the others: a university has a field far outside"""
    parts = shapely.get_parts(area)
    if len(parts) == 1:
        return parts[0]
    centres, weights = shapely.centroid(parts), numpy.sqrt(shapely.area(parts))
    distances = [(weights * shapely.distance(centres, centre)).sum() for centre in centres]
    return min(zip(distances, -weights, range(len(parts)), parts))[3]


def mercator_area(area):
    """An area of GeoJSON, with straight lines between its points like there"""
    return shapely.transform(area, lambda c: numpy.array([project((y * 1e6, x * 1e6)) for x, y in c]))
