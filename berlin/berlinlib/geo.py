"""Layer 2: the little geometry the use cases need from Berlin's WFS services.

Only two operations are required -- where a polygon's centre is, and how far the nearest point
of a set is -- so they are computed here instead of pulling in a geometry stack. Both Berlin
services used deliver EPSG:25833 (ETRS89 / UTM zone 33N), whose units are metres, so a plane
distance is a distance in metres; nothing is reprojected.

Geometry never enters the statistics. It only produces *slices* and *features*: which planning
room sits at the city's edge, how far it is from the nearest fire station. Those are the
properties a verdict is then reported for.
"""
from __future__ import annotations

import json
import math
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from .cache import Cache
from .errors import DataProblem

GDI = "https://gdi.berlin.de/services/wfs"

#: WFS 2.0 GetFeature, GeoJSON, every feature of one type.
_GET_FEATURE = ("{base}/{service}?service=WFS&version=2.0.0&request=GetFeature"
                "&typenames={service}:{typename}&outputFormat=application/json")

Point = tuple[float, float]


@dataclass(frozen=True)
class FeatureSet:
    """The features of one WFS layer: properties and a representative point each."""
    typename: str
    features: tuple
    crs: str

    def __len__(self) -> int:
        return len(self.features)


@dataclass(frozen=True)
class GeoFeature:
    properties: Mapping[str, Any]
    point: Point | None

    def get(self, key: str, default: Any = None) -> Any:
        return self.properties.get(key, default)


def fetch_layer(cache: Cache, service: str, typename: str, *, refresh: bool = False) -> FeatureSet:
    """Every feature of a Berlin WFS layer, with each feature's representative point.

    The answer is cached as GeoJSON under `wfs/<service>_<typename>.geojson`, so the provenance
    manifest records the exact request.
    """
    url = _GET_FEATURE.format(base=GDI, service=service, typename=typename)
    path = cache.fetch(url, f"wfs/{service}_{typename}.geojson", expect="json", refresh=refresh)
    payload = json.loads(path.read_text(encoding="utf-8"))
    if payload.get("type") != "FeatureCollection":
        raise DataProblem([f"{url}: the answer is not a GeoJSON FeatureCollection"])
    crs = str((payload.get("crs") or {}).get("properties", {}).get("name", "unknown"))
    features = tuple(GeoFeature(properties=dict(f.get("properties") or {}),
                                point=representative_point(f.get("geometry")))
                     for f in payload.get("features", ()))
    if not features:
        raise DataProblem([f"{url}: the layer holds no feature"])
    return FeatureSet(typename=f"{service}:{typename}", features=features, crs=crs)


def representative_point(geometry: Mapping[str, Any] | None) -> Point | None:
    """A point standing for `geometry`: the point itself, or the area-weighted centroid of a
    (multi-)polygon's outer rings. None for a geometry with no usable coordinates.

    Holes are ignored: these are administrative areas, where a hole shifts the centre by far
    less than the kilometre scale the distances are read at.
    """
    if not geometry:
        return None
    kind, coordinates = geometry.get("type"), geometry.get("coordinates")
    if kind == "Point" and coordinates:
        return float(coordinates[0]), float(coordinates[1])
    rings: list[Sequence] = []
    if kind == "Polygon" and coordinates:
        rings = [coordinates[0]]
    elif kind == "MultiPolygon" and coordinates:
        rings = [polygon[0] for polygon in coordinates if polygon]
    if not rings:
        return None
    total, cx, cy = 0.0, 0.0, 0.0
    for ring in rings:
        area, (x, y) = _ring_centroid(ring)
        total += area
        cx += area * x
        cy += area * y
    if total == 0.0:
        flat = [p for ring in rings for p in ring]
        return (sum(p[0] for p in flat) / len(flat), sum(p[1] for p in flat) / len(flat))
    return cx / total, cy / total


def _ring_centroid(ring: Sequence) -> tuple[float, Point]:
    """(absolute area, centroid) of a closed ring by the shoelace formula."""
    twice_area = 0.0
    cx = cy = 0.0
    for (x0, y0), (x1, y1) in zip(ring, [*ring[1:], ring[0]], strict=True):
        cross = x0 * y1 - x1 * y0
        twice_area += cross
        cx += (x0 + x1) * cross
        cy += (y0 + y1) * cross
    if twice_area == 0.0:
        return 0.0, (float(ring[0][0]), float(ring[0][1]))
    return abs(twice_area) / 2.0, (cx / (3.0 * twice_area), cy / (3.0 * twice_area))


def nearest_distance(point: Point, others: Iterable[Point]) -> float:
    """The distance in metres from `point` to the nearest of `others`; inf if there are none."""
    best = math.inf
    for x, y in others:
        best = min(best, math.hypot(point[0] - x, point[1] - y))
    return best
