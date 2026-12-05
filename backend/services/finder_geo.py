"""Campus search bounds and GCJ-02 spatial evidence, separate from the schematic map."""
from __future__ import annotations

import math
from functools import lru_cache
from typing import Literal

from pydantic import BaseModel, Field, model_validator

from . import finder_providers as providers

# GCJ-02 POI centres returned by AMap for 深圳大学(粤海校区) and 深圳大学(丽湖校区).
CENTRES = {"粤海校区": (113.936577, 22.532641), "丽湖校区": (113.992239, 22.598417)}
SEARCH_RADIUS_M = 2100
SPATIAL_DECAY_M = 300


def relative_m(point: tuple[float, float], origin: tuple[float, float]) -> tuple[float, float]:
    scale = math.pi * 6371000 / 180
    return (
        (point[0] - origin[0]) * scale * math.cos(math.radians(origin[1])),
        (point[1] - origin[1]) * scale,
    )


class GeoPoint(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    campus: Literal["粤海校区", "丽湖校区"]
    lng: float = Field(ge=113.7, le=114.8, allow_inf_nan=False)
    lat: float = Field(ge=22.3, le=23.0, allow_inf_nan=False)
    source: Literal["amap_poi", "amap_click"]
    crs: Literal["GCJ-02"] = "GCJ-02"

    @model_validator(mode="after")
    def check_distance(self):
        if not self.name.strip() or math.hypot(*relative_m((self.lng, self.lat), CENTRES[self.campus])) > SEARCH_RADIUS_M:
            raise ValueError("标点超出当前校区及周边搜索范围")
        return self


def _point(location: str) -> tuple[float, float] | None:
    coordinate = providers._coordinate(location)
    if not coordinate:
        return None
    lng, lat = map(float, coordinate.split(","))
    return lng, lat


@lru_cache(maxsize=128)
def search_pois(campus: str, keyword: str) -> tuple[dict, ...]:
    lng, lat = CENTRES[campus]
    result = providers._amap(
        "/v5/place/around", keywords=keyword, location=f"{lng},{lat}",
        radius=str(SEARCH_RADIUS_M), page_size="12", sortrule="distance",
    )
    hits = []
    for entry in result.get("pois") or []:
        if not isinstance(entry, dict):
            continue
        coord = _point(entry.get("location"))
        name = entry.get("name")
        if not coord or not isinstance(name, str) or not name.strip():
            continue
        if math.hypot(*relative_m(coord, (lng, lat))) > SEARCH_RADIUS_M:
            continue
        address = entry.get("address")
        hits.append({
            "name": name[:100], "campus": campus, "lng": coord[0], "lat": coord[1],
            "source": "amap_poi", "crs": "GCJ-02",
            "address": address[:200] if isinstance(address, str) else "",
        })
    # Prefer verified campus names and relevant POI names, retaining nearby results
    # when the query did not name a campus building.
    hits.sort(key=lambda point: (keyword not in point["name"], "深圳大学" not in point["name"]))
    return tuple(hits)


def _segment_distance(left: tuple[float, float], right: tuple[float, float]) -> float:
    dx, dy = right[0] - left[0], right[1] - left[1]
    norm = dx * dx + dy * dy
    if norm == 0:
        return math.hypot(*left)
    ratio = max(0, min(1, -(left[0] * dx + left[1] * dy) / norm))
    return math.hypot(left[0] + ratio * dx, left[1] + ratio * dy)


def _inside(vertices: list[tuple[float, float]]) -> bool:
    inside = False
    for (a, b), (c, d) in zip(vertices, vertices[1:] + vertices[:1]):
        if (b > 0) != (d > 0) and a - b * (c - a) / (d - b) > 0:
            inside = not inside
    return inside


def distance_evidence(draft: dict, found: dict) -> tuple[float, str] | None:
    region = draft.get("geo_points") or []
    candidates = found.get("geo_points") or []
    if not region or not candidates:
        return None
    point = candidates[0]
    if point["campus"] != region[0]["campus"]:
        return 0.0, "真实标点位于不同校区，空间相似度为 0。"
    origin = (point["lng"], point["lat"])
    vertices = [relative_m((stop["lng"], stop["lat"]), origin) for stop in region]
    area = draft["spatial_type"] == "area" and len(vertices) >= 3
    route = draft["spatial_type"] == "route" and len(vertices) >= 2
    if area and _inside(vertices):
        distance = 0.0
    elif area or route:
        ends = vertices[1:] + (vertices[:1] if area else [])
        distance = min(_segment_distance(a, b) for a, b in zip(vertices, ends))
    else:
        distance = min(math.hypot(*vertex) for vertex in vertices)
    label = "所圈区域" if area else "所选途经点连线" if route else "所选地点"
    score = math.exp(-distance / SPATIAL_DECAY_M)
    return score, f"拾物点距{label}约 {distance:.0f} 米（GCJ-02 几何距离，空间相似度 {score:.2f}）。"
