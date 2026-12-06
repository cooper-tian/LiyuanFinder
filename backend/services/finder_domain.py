"""Campus location lookup, draft extraction and matching-source adapters."""
from __future__ import annotations

import base64
import binascii
import json
import re
from datetime import date, datetime, timedelta, timezone
from functools import lru_cache
from io import BytesIO

from PIL import Image, ImageDraw, ImageOps, UnidentifiedImageError
from pydantic import BaseModel, Field, field_validator, model_validator

from campus_location import load_graph, shortest_path
from common import BusinessError, data_path, ensure_list, load_json, public_item
from match_items import WEIGHTS, calculate_match

from ..config import BASE_DIR, get_data_mode
from .finder_geo import GeoPoint, distance_evidence

CN = timezone(timedelta(hours=8))
DEMO_TEXT = "下午我从北图去食堂吃饭，回宿舍时发现白色 AirPods 不见了，带透明保护壳和小挂件。"
DEMO_DATE = "2026-12-04"
DEMO_QUESTION = "挂件上未公开的图案是什么颜色、什么形状？"
MAX_IMAGE_DATA = 7_100_000
MAX_AUDIO_DATA = 7_100_000
COORDINATES = {
    "汇典楼": (31, 31), "汇智楼": (49, 45), "汇星楼": (45, 20),
    "天人广场": (43, 38), "凯风餐厅": (66, 54), "听山餐厅": (55, 72),
    "西苑宿舍区": (79, 67), "南区宿舍": (62, 85), "文山湖": (19, 55),
    "启明楼": (54, 30), "四方楼": (77, 25), "明律楼": (66, 54),
    "一期图书馆": (33, 63), "采葛餐厅": (49, 70), "采薇餐厅": (59, 72),
    "山楂树": (29, 81), "风信子": (43, 86),
}


def now() -> str:
    return datetime.now(CN).isoformat(timespec="seconds")


@lru_cache(maxsize=1)
def categories() -> list[dict]:
    return load_json(BASE_DIR / "knowledge" / "item_categories.json", {})["categories"]


def category_names() -> list[str]:
    return [entry["name"] for entry in categories()]


@lru_cache(maxsize=1)
def places() -> dict[str, dict]:
    result = {}
    for name, node in load_graph()["nodes"].items():
        if name not in COORDINATES:
            continue
        x, y = COORDINATES[name]
        result[node["building_id"]] = {
            "id": node["building_id"], "name": name, "campus": node["campus"],
            "aliases": node.get("aliases", []), "zone": node.get("zone", ""), "x": x, "y": y,
        }
    return result


def place_id(name: str) -> str:
    return next((key for key, place in places().items() if place["name"] == name), "")


class Draft(BaseModel):
    title: str = Field(default="", max_length=100)
    category: str = Field(default="", max_length=60)
    color: str = Field(default="", max_length=48)
    brand: str = Field(default="", max_length=80)
    description: str = Field(default="", max_length=1000)
    start: str = Field(default="", max_length=40)
    end: str = Field(default="", max_length=40)
    place_ids: list[str] = Field(default_factory=list, max_length=8)
    geo_points: list[GeoPoint] = Field(default_factory=list, max_length=8)
    spatial_type: str = Field(default="point", pattern=r"^(point|area|route)$")

    @field_validator("title", "category", "color", "brand", "description", mode="before")
    @classmethod
    def _trim(cls, value):
        return value.strip() if isinstance(value, str) else value

    @field_validator("start", "end")
    @classmethod
    def _time(cls, value: str) -> str:
        if not value:
            return ""
        if not re.fullmatch(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}(?::\d{2})?(?:[+-]\d{2}:\d{2}|Z)?", value):
            raise ValueError("时间需使用 ISO 日期和时刻")
        try:
            converted = datetime.fromisoformat(value)
            if converted.tzinfo:
                converted = converted.astimezone(CN).replace(tzinfo=None)
        except (ValueError, OverflowError) as exc:
            raise ValueError("请选择有效日期和时刻") from exc
        return converted.isoformat(timespec="minutes")

    @model_validator(mode="after")
    def _constraints(self) -> Draft:
        if self.start and self.end and self.start > self.end:
            raise ValueError("时间窗口结束不能早于开始")
        if len(set(self.place_ids)) != len(self.place_ids):
            raise ValueError("地点不能重复")
        if any(key not in places() for key in self.place_ids):
            raise ValueError("只能选择已登记的校园地点")
        if len({point.campus for point in self.geo_points}) > 1:
            raise ValueError("同一个搜索范围只能选择一个校区")
        if self.spatial_type == "point" and max(len(self.place_ids), len(self.geo_points)) > 1:
            raise ValueError("拾取点只允许一个地点")
        return self


def clean_image(image: str) -> str:
    if not image:
        return ""
    head, sep, data = image.partition(",")
    if not sep or head not in {
        "data:image/jpeg;base64", "data:image/png;base64", "data:image/webp;base64",
    }:
        raise BusinessError("invalid_finder_image", "请上传 JPEG、PNG 或 WebP 图片。")
    try:
        raw = base64.b64decode(data, validate=True)
        if len(raw) > 5_000_000:
            raise ValueError
        with Image.open(BytesIO(raw)) as source:
            if source.width * source.height > 24_000_000:
                raise ValueError
            picture = ImageOps.exif_transpose(source).convert("RGB")
            picture.thumbnail((1080, 1080))
            converted = BytesIO()
            picture.save(converted, format="JPEG", quality=86)
        return "data:image/jpeg;base64," + base64.b64encode(converted.getvalue()).decode("ascii")
    except (ValueError, OSError, binascii.Error, Image.DecompressionBombError, UnidentifiedImageError) as exc:
        raise BusinessError("invalid_finder_image", "图片不可读取或超过 5 MB，请换一张。") from exc


def clean_audio(audio: str) -> str:
    if not audio:
        return ""
    head, sep, data = audio.partition(",")
    try:
        raw = base64.b64decode(data, validate=True)
    except (ValueError, binascii.Error):
        raw = b""
    if (
        not sep or head not in {"data:audio/wav;base64", "data:audio/x-wav;base64"}
        or not 44 <= len(raw) <= 5_000_000
        or raw[:4] != b"RIFF" or raw[8:12] != b"WAVE"
    ):
        raise BusinessError("invalid_finder_audio", "请上传 5 MB 以内的 WAV 录音。")
    return "data:audio/wav;base64," + data


def _category(text: str) -> tuple[str, str]:
    lowered = text.casefold()
    found = []
    for group in categories():
        for item in group.get("items", []):
            for term in [item["name"], *item["keywords"]]:
                if term.casefold() in lowered:
                    found.append((len(term), group["name"], item["name"]))
        for term in [group["name"], *group.get("keywords", [])]:
            if term.casefold() in lowered:
                found.append((len(term), group["name"], ""))
    if not found:
        return "", ""
    _, category, item = max(found, key=lambda entry: (entry[0], bool(entry[2])))
    return category, item


def _location_hits(text: str) -> list[str]:
    campus = next((name for name in ("粤海校区", "丽湖校区") if name[:2] in text), "")
    hits = []
    for key, place in places().items():
        if campus and place["campus"] != campus:
            continue
        for term in [place["name"], *place["aliases"]]:
            offset = text.find(term)
            if offset >= 0:
                hits.append((offset, -len(term), key))
    matches = []
    end = -1
    for offset, length, key in sorted(hits):
        if offset < end or key in matches:
            continue
        competing = {item[2] for item in hits if item[:2] == (offset, length)}
        if len(competing) == 1:
            matches.append(key)
        end = offset - length
    return matches[:8]


def _time_hint(text: str) -> tuple[str, str]:
    found = re.search(r"(?<!\d)(\d{4}-\d{2}-\d{2})(?!\d)", text)
    relative = next((token for token in ("昨天", "今天", "前天") if token in text), "")
    if found:
        try:
            day = date.fromisoformat(found[1])
        except ValueError:
            return "", ""
    elif relative:
        offset = {"昨天": 1, "今天": 0, "前天": 2}[relative]
        day = datetime.now(CN).date() - timedelta(days=offset)
    else:
        return "", ""
    iso = day.isoformat()
    hour = re.search(r"(?<!\d)([01]?\d|2[0-3])[:：]([0-5]\d)(?!\d)", text)
    if hour:
        exact = f"{iso}T{int(hour[1]):02d}:{hour[2]}"
        return exact, exact
    return f"{iso}T00:00", f"{iso}T23:59"


def draft_from_text(text: str, kind: str, demo: bool) -> Draft:
    if demo and kind == "lost" and text.strip() == DEMO_TEXT:
        return Draft(
            title="白色 AirPods", category="电子产品", color="白色", brand="Apple",
            description="白色 AirPods，带透明保护壳和小挂件。",
            start=f"{DEMO_DATE}T14:00", end=f"{DEMO_DATE}T16:30",
            place_ids=[place_id(name) for name in ("汇典楼", "凯风餐厅", "西苑宿舍区")],
            spatial_type="route",
        )
    category, item = _category(text)
    color = re.search(r"[黑白灰红蓝绿黄紫粉橙棕银金]色", text)
    brands = {"airpods": "Apple", "iphone": "Apple", "apple": "Apple", "华为": "华为",
              "小米": "小米", "thinkpad": "ThinkPad", "罗技": "罗技"}
    brand = next((name for clue, name in brands.items() if clue in text.casefold()), "")
    title = "AirPods" if "airpods" in text.casefold() else item
    selected = _location_hits(text)
    spatial_type = "point"
    if kind == "found":
        selected = selected[:1]
    elif len(selected) > 1:
        spatial_type = "route" if re.search(r"经过|从.+到|从.+去|沿着|再去", text) else "area"
    start, end = _time_hint(text)
    return Draft(
        title=title, category=category, color=color[0] if color else "", brand=brand,
        description=text[:1000], start=start, end=end, place_ids=selected, spatial_type=spatial_type,
    )


def matcher_record(draft: dict, selected: dict | None) -> dict:
    start, end = draft["start"], draft["end"]
    event = {"start": start, "end": end} if start or end else ""
    text = " ".join(part for part in (draft["title"], draft["description"]) if part)
    _, subcategory = _category(text)
    return {
        "category": draft["category"], "subcategory": subcategory, "color": draft["color"],
        "brand": draft["brand"], "description": text, "event_time": event,
        "location": {
            "campus": selected["campus"],
            "zone": selected["zone"],
            "building": selected["name"],
        } if selected else {},
    }


@lru_cache(maxsize=512)
def graph_route(left_name: str, right_name: str, campus: str) -> dict:
    return shortest_path(left_name, right_name, campus)


def draft_place_ids(draft: dict) -> list[str]:
    if draft["place_ids"]:
        return draft["place_ids"]
    return list(dict.fromkeys(
        place_id
        for point in draft.get("geo_points", [])
        if point["source"] == "amap_poi"
        for place_id in _location_hits(f"{point['campus']} {point['name']}")
    ))


def matching_locations(draft: dict) -> list[dict | None]:
    explicit = [places()[key] for key in draft_place_ids(draft) if key in places()]
    selected = {entry["name"]: entry for entry in explicit}
    if draft["spatial_type"] == "route":
        nodes = load_graph()["nodes"]
        for left, right in zip(explicit, explicit[1:]):
            if left["campus"] != right["campus"]:
                continue
            path = graph_route(left["name"], right["name"], left["campus"]).get("path") or []
            for name in path[1:-1]:
                node = nodes[name]
                selected[name] = {"name": name, "campus": node["campus"], "zone": node["zone"]}
    return list(selected.values()) or [None]


def _cosine(left: list, right: list) -> float | None:
    if not left or len(left) != len(right):
        return None
    from math import sqrt
    scale = sqrt(sum(value * value for value in left) * sum(value * value for value in right))
    return max(0, min(1, sum(a * b for a, b in zip(left, right)) / scale)) if scale else None


def _vector_evidence(lost: dict, found: dict) -> tuple[float | None, str]:
    if not lost or not found or lost.get("model") != found.get("model"):
        return None, ""
    left, right = lost["vectors"], found["vectors"]
    options = (
        ("image", "image", "图片→图片"),
        ("text", "image", "文字→图片"),
        ("image", "text", "图片→文字"),
        ("text", "text", "文字→文字"),
    )
    for a, b, label in options:
        value = _cosine(left.get(a, []), right.get(b, []))
        if value is not None:
            return value, label
    return None, ""


def score_candidate(lost: dict, candidate: dict, *, include_all: bool = False) -> dict | None:
    draft = lost["draft"]
    found = candidate["draft"]
    found_ids = draft_place_ids(found)
    found_location = next((places()[key] for key in found_ids if key in places()), None)
    right = candidate.get("record") or matcher_record(found, found_location)
    result = max(
        (
            calculate_match(matcher_record(draft, selected), right, {**WEIGHTS, "image": 0})
            for selected in matching_locations(draft)
        ),
        key=lambda match: match["score"],
    )
    blocking_conflict = result["excluded"] or result["conflicts"]["category"]
    if blocking_conflict and not include_all:
        return None
    score = result["score"]
    real_location = distance_evidence(draft, found)
    conflicts = ["双方品牌或型号存在冲突"] if result["conflicts"]["brand"] else []
    if result["excluded"]:
        conflicts.append("拾取时间明显早于遗失时间。")
    if result["conflicts"]["category"]:
        conflicts.append("双方物品类别不同。")
    evidence = [
        item["reason"] for dimension, item in result["breakdown"].items()
        if dimension != "description" and (dimension != "location" or real_location is None)
        and item.get("reason") and item.get("similarity", 0) >= .25
    ]
    time_evidence = result["breakdown"].get("time", {})
    if time_evidence.get("similarity", 0) >= .25:
        delta_hours = time_evidence["delta_hours"]
        evidence.append(
            "拾取时间与遗失窗口相容。"
            if delta_hours == 0 else f"拾取晚于遗失窗口约 {delta_hours:g} 小时。"
        )
    if real_location is not None:
        similarity, reason = real_location
        previous = result["breakdown"].get("location", {}).get("weighted_contribution", 0)
        score += 100 * (WEIGHTS["location"] * similarity - previous)
        evidence.append(reason)
    elif draft["spatial_type"] in {"area", "route"} and "location" in result["breakdown"]:
        evidence.append("地点分取已确认地点及示意路径节点中的最佳匹配，使用本地校园知识图。")
    description = result["breakdown"].get("description", {})
    vector, modality = _vector_evidence(lost.get("embedding", {}), candidate.get("embedding", {}))
    if vector is not None:
        # Replace the description contribution in the fixed non-image denominator.
        # This keeps the different representations of one description from voting twice.
        denominator = sum(weight for name, weight in WEIGHTS.items() if name != "image")
        contribution = WEIGHTS["description"] * vector / denominator
        score += 100 * (contribution - description.get("weighted_contribution", 0))
        evidence.append(f"{modality}共享向量余弦相似度 {vector:.2f}，用于描述维度。")
    elif description.get("reason") and description.get("similarity", 0) >= .25:
        evidence.append(description["reason"])
    coverage = result["effective_weight"]
    if real_location is not None and "location" not in result["breakdown"]:
        coverage += WEIGHTS["location"]
    if vector is not None and not description:
        coverage += WEIGHTS["description"] / sum(v for k, v in WEIGHTS.items() if k != "image")
    coverage = min(1, coverage)
    # Nearby pins and the same specific item type can be enough when the
    # user only supplied a short description and left the time/brand blank.
    left_type = matcher_record(draft, None)["subcategory"]
    right_type = matcher_record(found, None)["subcategory"]
    same_place = (real_location[0] >= .80 if real_location is not None
                  else bool(set(draft_place_ids(draft)).intersection(found_ids)))
    color = result["breakdown"].get("color")
    local_match = (
        left_type and left_type == right_type and same_place and not conflicts
        and (color is None or color["similarity"] >= .25) and score >= 45 and coverage >= .50
    )
    recommended = not blocking_conflict and (bool(local_match) or (score >= 52 and coverage >= .60))
    if not recommended and not include_all:
        return None
    if local_match and (score < 52 or coverage < .60):
        evidence.append("物品细类相同，两个地点相同或相近，建议优先核对。")
    return {
        "found_id": candidate["id"], "draft": found, "image": candidate.get("image", ""),
        "score": 0 if blocking_conflict else max(0, min(100, round(score, 2))),
        "coverage": round(coverage, 4), "recommended": recommended,
        "evidence": evidence, "conflicts": conflicts, "legacy_claimable": bool(candidate.get("record")),
        "claim_question": DEMO_QUESTION if candidate.get("sample") else "",
    }


def legacy_candidates() -> list[dict]:
    records = ensure_list(load_json(data_path("found_items.json", get_data_mode()), []), "found_items.json")
    candidates = []
    for item in records:
        if item.get("status") != "open" or not item.get("id"):
            continue
        row = public_item(item)
        location = row.get("location") or {}
        if isinstance(location, str):
            selected = _location_hits(location)
        else:
            campus = location.get("campus", "")
            building = location.get("building") or location.get("place", "")
            selected = _location_hits(f"{campus} {building}")
        found_time = row.get("event_time") or ""
        if isinstance(found_time, dict):
            start, end = found_time.get("start") or "", found_time.get("end") or ""
        else:
            start, end = str(found_time), str(found_time)
        image = row.get("image_path")
        candidates.append({
            "id": row["id"], "draft": {
                "title": row.get("subcategory") or row.get("category") or "拾物",
                "category": row.get("category") or "", "color": row.get("color") or "",
                "brand": row.get("brand") or "", "description": row.get("description") or "",
                "start": start, "end": end, "place_ids": selected[:1], "spatial_type": "point",
            },
            "record": row, "image": f"/api/media/{image}?w=480" if image else "",
        })
    return candidates


def demo_distractor() -> Draft:
    return Draft(
        title="白色有线耳机", category="电子产品", color="白色", brand="Sony",
        description="白色有线耳机，长线缆有绕线夹。", start=f"{DEMO_DATE}T09:00",
        end=f"{DEMO_DATE}T09:00", place_ids=[place_id("启明楼")],
    )


def demo_find() -> Draft:
    return Draft(
        title="白色 AirPods", category="电子产品", color="白色", brand="Apple",
        description="白色 AirPods，带透明保护壳和小挂件。",
        start=f"{DEMO_DATE}T16:08", end=f"{DEMO_DATE}T16:08",
        place_ids=[place_id("凯风餐厅")],
    )


@lru_cache(maxsize=1)
def demo_photo() -> str:
    """Independent synthetic illustration. The private marking is out of view."""
    picture = Image.new("RGB", (512, 320), "#d0c4b6")
    draw = ImageDraw.Draw(picture)
    for y in range(320):
        shade = 1 - .24 * y / 320
        draw.line((0, y, 512, y), fill=tuple(round(n * shade) for n in (223, 212, 194)))
    draw.ellipse((137, 176, 385, 266), fill="#ad9d8a")
    draw.rounded_rectangle((153, 65, 351, 235), radius=55, fill="#ede9e4", outline="#c4b8aa", width=4)
    draw.rounded_rectangle((163, 75, 341, 225), radius=47, fill="#fbfaf7", outline="#ddd8d0", width=3)
    draw.arc((165, 74, 339, 158), 0, 180, fill="#c3c1bd", width=3)
    draw.ellipse((249, 158, 255, 164), fill="#9ba99d")
    draw.rounded_rectangle((347, 149, 366, 170), radius=7, outline="#9b9084", width=4)
    draw.arc((347, 157, 399, 202), 240, 100, fill="#70695e", width=5)
    draw.rounded_rectangle((372, 187, 408, 228), radius=10, fill="#af9d83", outline="#88765f", width=2)
    draw.text((16, 290), "SYNTHETIC DEMO IMAGE", fill="#3a332c")
    output = BytesIO()
    picture.save(output, "JPEG", quality=88)
    return "data:image/jpeg;base64," + base64.b64encode(output.getvalue()).decode("ascii")
