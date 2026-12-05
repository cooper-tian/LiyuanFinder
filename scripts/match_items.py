"""多维度加权匹配，只生成候选线索，不判定物品归属。

算法说明（当前实现为确定性规则算法，不是真正的 Embedding 语义模型）：
1. 物品类别相似度：基于 knowledge/item_categories.json 的类别与同义词映射，
   子类别完全一致记 1.0，同大类不同子类记 0.5，仅大类一致记 0.7，否则 0。
2. 颜色相似度：颜色词标准化（别名归一、深/浅等修饰词剥离）+ 相近色对（灰≈银等）。
3. 地点相似度：校区 0.40 / 区域 0.20 / 建筑 0.30 / 楼层 0.10 分项加权并归一化，
   跨校区直接记 0；建筑名支持知识库别名（如 北馆≈汇典楼、中央图书馆≈启明楼）。
4. 时间相似度：指数衰减 exp(-Δt/72)，Δt 为拾取晚于丢失的小时数；
   拾取时间明确早于丢失时间（超过 2 小时容差）时排除该候选；
   时间为模糊范围（区间）时按区间相容性判断；仅含日期的时间按当天整天区间处理，不补造钟点，
   其日期早于丢失日期（前一日或更早）时仍判为时间冲突。
5. 品牌及描述相似度：品牌同义词归一 + 一致性判定 + 描述字符级相似度
   （Jaccard 二元组 + 最长公共子序列比率），属字符匹配而非语义向量模型。

综合权重：类别 0.30 / 颜色 0.15 / 地点 0.20 / 时间 0.15 / 品牌及描述 0.20；
双方均有图片时额外加入 CLIP 图片相似度 0.10（总权重 1.10 归一化），
任一方缺图时图片维度不参与且不降低其他维度的有效权重。
非图片维度固定使用全部非图片权重作分母；证据覆盖率低于 0.60 时标记信息不足，
不推荐判定为高度匹配。另附基准关键词匹配算法（baseline）供对比实验。
"""
from __future__ import annotations

import math
import re
import unicodedata
from datetime import datetime, timedelta
from difflib import SequenceMatcher

try:
    from .common import (
        BASE_DIR, BusinessError, data_path, ensure_list, get_record, load_json,
        normalize_floor, normalize_text, parse_datetime, public_item,
        resolve_campus, resolve_category_text, resolve_place, run_cli,
        text_similarity, text_tokens,
    )
    from .text_embedding import embedding_status, similarity as semantic_similarity
    try:
        from . import image_matching as image_backend
    except Exception:  # noqa: BLE001 - 视觉依赖缺失时图片维度降级为不可用
        image_backend = None
    try:
        from .campus_location import location_similarity as spatial_location_similarity
    except Exception:  # noqa: BLE001 - 空间图缺失时地点维度回退层级规则
        spatial_location_similarity = None
except ImportError:
    from common import (
        BASE_DIR, BusinessError, data_path, ensure_list, get_record, load_json,
        normalize_floor, normalize_text, parse_datetime, public_item,
        resolve_campus, resolve_category_text, resolve_place, run_cli,
        text_similarity, text_tokens,
    )
    from text_embedding import embedding_status, similarity as semantic_similarity
    try:
        import image_matching as image_backend
    except Exception:  # noqa: BLE001 - 视觉依赖缺失时图片维度降级为不可用
        image_backend = None
    try:
        from campus_location import location_similarity as spatial_location_similarity
    except Exception:  # noqa: BLE001 - 空间图缺失时地点维度回退层级规则
        spatial_location_similarity = None

WEIGHTS = {
    "category": 0.30,
    "color": 0.15,
    "location": 0.20,
    "time": 0.15,
    "brand": 0.10,
    "description": 0.10,
    # 图片为附加维度：双方都有图片时额外参与，并按 1.10 总权重归一化；
    # 任一方缺图时该项不计入分母，不因缺图降低其他维度的有效权重。
    "image": 0.10,
}
WEIGHT_GROUPS = {
    "物品类别": 0.30,
    "颜色": 0.15,
    "地点": 0.20,
    "时间": 0.15,
    "品牌及外观描述": 0.20,
    "图片相似度": 0.10,
}
DIMENSION_LABELS = {
    "category": "物品类别",
    "color": "颜色",
    "location": "地点",
    "time": "时间",
    "brand": "品牌",
    "description": "描述",
    "image": "图片",
}
MIN_EFFECTIVE_WEIGHT = 0.60
TIME_DECAY_HOURS = 72.0
TIME_CONFLICT_HOURS = 2.0
LOCATION_SUBWEIGHTS = {"campus": 0.40, "zone": 0.20, "building": 0.30, "floor": 0.10}
ALGORITHMS = {"weighted", "baseline", "both"}
WEIGHT_MODES = {"fixed", "adaptive"}
SEMANTIC_MODEL_NOTE = "描述维度优先使用 Embedding 语义模型（BAAI/bge-small-zh-v1.5）；模型不可用时回退字符级相似度"

# 匹配因素全集（图片维度在双方均有有效图片时参与评分）
MATCH_FACTORS = ("category", "color", "location", "time", "brand", "description", "image")

# ---------------------------------------------------------------------------
# 自适应权重：knowledge/matching_weights.json 按物品类别配置差异化权重
# ---------------------------------------------------------------------------

_weight_knowledge_cache: dict | None = None


def load_weight_knowledge() -> dict:
    """加载自适应权重知识库（带进程内缓存）。"""
    global _weight_knowledge_cache
    if _weight_knowledge_cache is None:
        _weight_knowledge_cache = load_json(
            BASE_DIR / "knowledge" / "matching_weights.json", {}
        )
    return _weight_knowledge_cache


def resolve_weight_config(category: str, subcategory: str = "") -> dict:
    """根据物品类别（含子类覆盖）选择权重配置。

    返回 {"key": 配置键, "weights": {...}, "reason": "...", "source": "subcategory"/"category"/"default"}。
    找不到对应类别时回退到 default（其他物品）。
    """
    knowledge = load_weight_knowledge()
    categories = knowledge.get("categories", {})
    overrides = knowledge.get("subcategory_overrides", {})
    default_key = knowledge.get("default", "其他物品")

    key = None
    source = None
    # 1) 子类覆盖优先（如「雨伞」「教材」有专项权重）
    if subcategory:
        override = overrides.get(str(subcategory).strip())
        if override and override in categories:
            key, source = override, "subcategory"
    # 2) 顶层类别
    if key is None and category:
        normalized = str(category).strip()
        if normalized in categories:
            key, source = normalized, "category"
    # 3) 兜底
    if key is None:
        key, source = default_key, "default"

    config = categories.get(key, categories.get(default_key, {}))
    return {
        "key": key,
        "weights": dict(config.get("weights", {})),
        "reason": config.get("reason", ""),
        "source": source,
    }


def image_similarity_available() -> bool:
    """图片相似度是否可用：知识库已启用且 CLIP 依赖可导入。"""
    knowledge = load_weight_knowledge()
    if not knowledge.get("image_available", False) or image_backend is None:
        return False
    try:
        return bool(image_backend.backend_status().get("available", False))
    except Exception:  # noqa: BLE001 - 依赖异常视为不可用
        return False

# ---------------------------------------------------------------------------
# 1. 物品类别相似度：类别 + 同义词映射（知识库：knowledge/item_categories.json）
# ---------------------------------------------------------------------------


def _resolve_category(record: dict) -> tuple[str, str]:
    """把记录的 category/subcategory 归一到知识库标准名；缺失时从描述推断。"""
    return resolve_category_text(
        record.get("category"), record.get("subcategory"), record.get("description")
    )


def _category_similarity(lost: dict, found: dict):
    """返回 (相似度或 None, 详情, 理由)；None 表示该维度信息缺失。"""
    lost_category, lost_sub = _resolve_category(lost)
    found_category, found_sub = _resolve_category(found)
    if not (lost_sub or lost_category) or not (found_sub or found_category):
        return None, {}, "维度缺失：无法解析物品类别"
    details = {
        "lost_category": lost_category,
        "lost_subcategory": lost_sub,
        "found_category": found_category,
        "found_subcategory": found_sub,
    }
    if lost_sub and found_sub:
        if lost_sub == found_sub:
            return 1.0, details, f"物品类别一致：{lost_category}/{lost_sub}"
        if lost_category and lost_category == found_category:
            return 0.5, details, f"同类不同物：{lost_category} 下 {lost_sub} vs {found_sub}"
        return 0.0, details, f"物品类别不一致：{lost_sub} vs {found_sub}"
    if lost_category and lost_category == found_category:
        return 0.7, details, f"大类一致：{lost_category}（子类别不完整）"
    return 0.0, details, f"物品类别不一致：{lost_category or lost_sub} vs {found_category or found_sub}"


# ---------------------------------------------------------------------------
# 2. 颜色相似度：标准化 + 相近色
# ---------------------------------------------------------------------------

_COLOR_LOOKUP = {
    "黑": "黑", "黑色": "黑", "black": "黑",
    "白": "白", "白色": "白", "white": "白",
    "灰": "灰", "灰色": "灰", "grey": "灰", "gray": "灰",
    "银": "银", "银色": "银", "silver": "银",
    "蓝": "蓝", "蓝色": "蓝", "blue": "蓝",
    "红": "红", "红色": "红", "red": "红",
    "绿": "绿", "绿色": "绿", "green": "绿",
    "黄": "黄", "黄色": "黄", "yellow": "黄",
    "粉": "粉", "粉色": "粉", "粉红": "粉", "pink": "粉",
    "紫": "紫", "紫色": "紫", "purple": "紫",
    "棕": "棕", "棕色": "棕", "褐": "棕", "褐色": "棕", "brown": "棕", "咖啡": "棕", "咖啡色": "棕",
    "橙": "橙", "橙色": "橙", "orange": "橙",
    "金": "金", "金色": "金", "gold": "金",
    "透明": "透明", "transparent": "透明", "clear": "透明",
}
_COLOR_DISPLAY = {
    "黑": "黑色", "白": "白色", "灰": "灰色", "银": "银色", "蓝": "蓝色", "红": "红色",
    "绿": "绿色", "黄": "黄色", "粉": "粉色", "紫": "紫色", "棕": "棕色", "橙": "橙色",
    "金": "金色", "透明": "透明",
}
_COLOR_MODIFIERS = ("深", "浅", "亮", "暗", "墨", "藏", "酒", "奶", "米", "果", "烟", "正", "纯", "天", "湖", "草", "玫", "藕", "嫩")
_SIMILAR_COLOR_PAIRS = {
    frozenset({"灰", "银"}): 0.6,
    frozenset({"灰", "白"}): 0.4,
    frozenset({"蓝", "紫"}): 0.5,
    frozenset({"红", "橙"}): 0.5,
    frozenset({"粉", "红"}): 0.6,
    frozenset({"黄", "橙"}): 0.5,
    frozenset({"金", "黄"}): 0.5,
    frozenset({"黑", "棕"}): 0.4,
    frozenset({"绿", "蓝"}): 0.4,
}


def _color_info(value) -> tuple[str, bool] | None:
    """颜色标准化：返回 (核心色, 是否带修饰词)；无法识别返回 None。"""
    text = unicodedata.normalize("NFKC", str(value or "")).strip().casefold()
    if not text:
        return None
    if text in _COLOR_LOOKUP:
        return (_COLOR_LOOKUP[text], False)
    stripped, modified, changed = text, False, True
    while changed:
        changed = False
        for modifier in _COLOR_MODIFIERS:
            if stripped.startswith(modifier) and len(stripped) > 1:
                stripped = stripped[1:]
                modified, changed = True, True
                break
    if stripped.endswith("色") and len(stripped) > 1:
        stripped = stripped[:-1]
    if stripped in _COLOR_LOOKUP:
        return (_COLOR_LOOKUP[stripped], modified)
    return None


def _color_similarity(lost: dict, found: dict):
    lost_text = str(lost.get("color") or "").strip()
    found_text = str(found.get("color") or "").strip()
    if not lost_text or not found_text:
        return None, {}, "维度缺失：颜色信息不完整"
    left, right = _color_info(lost_text), _color_info(found_text)
    if left is None or right is None:
        # 未收录颜色：退化为字符相似度
        similarity = text_similarity(lost_text, found_text)
        similarity = similarity if similarity >= 0.6 else 0.0
        return similarity, {"fallback": "text_similarity"}, f"颜色未收录，按字符相似度 {round(similarity, 4)}"
    (left_core, left_modified), (right_core, right_modified) = left, right
    details = {
        "lost_color": lost_text,
        "found_color": found_text,
        "lost_normalized": _COLOR_DISPLAY.get(left_core, left_core),
        "found_normalized": _COLOR_DISPLAY.get(right_core, right_core),
    }
    if left_core == right_core:
        similarity = 1.0 if left_modified == right_modified else 0.8
        return similarity, details, f"颜色一致：{lost_text} ≈ {found_text}（标准化后同为{_COLOR_DISPLAY.get(left_core, left_core)}）"
    pair_similarity = _SIMILAR_COLOR_PAIRS.get(frozenset({left_core, right_core}), 0.0)
    if pair_similarity:
        similarity = pair_similarity * (0.8 if left_modified != right_modified else 1.0)
        return similarity, details, f"颜色相近：{lost_text} ≈ {found_text}"
    return 0.0, details, f"颜色不一致：{lost_text} vs {found_text}"


# ---------------------------------------------------------------------------
# 3. 地点相似度：校区 / 区域 / 建筑 / 楼层（知识库：knowledge/campus_locations.json）
# ---------------------------------------------------------------------------


def _location_parts(record: dict) -> dict:
    location = record.get("location") or {}
    if isinstance(location, str):
        location = {"place": location}
    if not isinstance(location, dict):
        location = {}
    return {
        "campus": str(location.get("campus") or "").strip(),
        "zone": str(location.get("zone") or location.get("area") or location.get("region") or "").strip(),
        "building": str(location.get("building") or location.get("place") or "").strip(),
        "floor": str(location.get("floor") or "").strip(),
    }


def _building_similarity(left: str, right: str, campus: str) -> float:
    left_resolved = resolve_place(left, campus)
    right_resolved = resolve_place(right, campus)
    if left_resolved and right_resolved:
        return 1.0 if left_resolved == right_resolved else 0.0
    left_norm, right_norm = normalize_text(left), normalize_text(right)
    if not left_norm or not right_norm:
        return 0.0
    if left_norm == right_norm or left_norm in right_norm or right_norm in left_norm:
        return 0.8
    similarity = text_similarity(left, right)
    return similarity if similarity >= 0.6 else 0.0


def _spatial_building_similarity(lost_building: str, found_building: str, campus: str) -> dict:
    """按校园空间图计算两栋建筑的距离相似度。

    返回 available=False 时表示无法给出可靠距离（未知地点、图未覆盖、不可达、
    跨校区或多义地点），调用方必须回退到原有层级规则，不得按 0 分处理。
    """
    if spatial_location_similarity is None:
        return {"available": False, "status": "module_unavailable",
                "reason": "校园空间距离模块不可用，回退地点层级规则"}
    try:
        return spatial_location_similarity(lost_building, found_building, campus, campus)
    except BusinessError as exc:
        return {"available": False, "status": "error", "reason": f"{exc.code}: {exc.message}"}
    except Exception as exc:  # noqa: BLE001 - 空间图异常不得影响主流程
        return {"available": False, "status": "error", "reason": f"{type(exc).__name__}: {exc}"}


def _location_similarity(lost: dict, found: dict):
    lost_parts, found_parts = _location_parts(lost), _location_parts(found)
    known = {
        dim: bool(lost_parts[dim] and found_parts[dim])
        for dim in ("campus", "zone", "building", "floor")
    }
    if not any(known.values()):
        return None, {}, "维度缺失：地点信息不完整"
    details = {"lost_parts": lost_parts, "found_parts": found_parts}
    if known["campus"]:
        lost_campus, found_campus = resolve_campus(lost_parts["campus"]), resolve_campus(found_parts["campus"])
        details["campus_similarity"] = float(lost_campus == found_campus)
        if lost_campus != found_campus:
            # 跨校区：即使建筑同名也视为不同地点
            details["building_similarity"] = 0.0
            return 0.0, details, f"跨校区：{lost_parts['campus']} vs {found_parts['campus']}，地点相似度记 0"
    campus_context = lost_parts["campus"] if known["campus"] and details.get("campus_similarity") else ""
    if known["zone"]:
        left, right = normalize_text(lost_parts["zone"]), normalize_text(found_parts["zone"])
        if left == right:
            zone_similarity = 1.0
        else:
            zone_similarity = text_similarity(lost_parts["zone"], found_parts["zone"])
            zone_similarity = zone_similarity if zone_similarity >= 0.6 else 0.0
        details["zone_similarity"] = zone_similarity
    building_score = 0.0
    if known["building"]:
        building_similarity = _building_similarity(lost_parts["building"], found_parts["building"], campus_context)
        details["building_similarity"] = building_similarity
        building_score = building_similarity
        spatial = _spatial_building_similarity(lost_parts["building"], found_parts["building"], campus_context)
        details["spatial_similarity"] = spatial.get("similarity")
        details["spatial_distance_m"] = spatial.get("distance_m")
        details["spatial_status"] = spatial.get("status")
        details["spatial_estimated"] = spatial.get("estimated")
        details["building_similarity_source"] = "hierarchy"
        if spatial.get("available"):
            # 同一节点距离 0 → 相似度 1，与“同一建筑”语义一致；不同节点按 exp(-d/lambda) 衰减
            building_score = 1.0 if spatial.get("same_node") else float(spatial["similarity"])
            details["building_similarity_source"] = "spatial_graph"
        elif spatial.get("status"):
            details["spatial_reason"] = spatial.get("reason")
    if known["floor"]:
        left_floor, right_floor = normalize_floor(lost_parts["floor"]), normalize_floor(found_parts["floor"])
        floor_similarity = 1.0 if left_floor and left_floor == right_floor else 0.0
        details["floor_similarity"] = floor_similarity
        details["floor_normalized"] = {"lost": left_floor, "found": right_floor}
    available_weight = sum(LOCATION_SUBWEIGHTS[dim] for dim, is_known in known.items() if is_known)
    total = sum(
        LOCATION_SUBWEIGHTS[dim] * (building_score if dim == "building" else details.get(f"{dim}_similarity", 0.0))
        for dim, is_known in known.items() if is_known
    ) / available_weight if available_weight else 0.0
    details["building_score"] = round(building_score, 4)
    if total >= 0.999:
        reason = f"地点一致：{lost_parts['campus']}·{lost_parts['building']}"
    elif total > 0 and details.get("building_similarity_source") == "spatial_graph":
        distance = details.get("spatial_distance_m")
        mark = "（估算距离）" if details.get("spatial_estimated") else ""
        reason = (f"地点相近：{lost_parts['building']} ↔ {found_parts['building']} 约 {distance:g}m{mark}，"
                  f"空间相似度 {details.get('spatial_similarity')}，地点相似度 {round(total, 4)}")
    elif total > 0:
        reason = f"地点部分一致：{lost_parts['campus']}（相似度 {round(total, 4)}）"
    else:
        reason = f"地点不一致：{lost_parts['campus']}·{lost_parts['building']} vs {found_parts['campus']}·{found_parts['building']}"
    return total, details, reason


# ---------------------------------------------------------------------------
# 4. 时间相似度：exp(-Δt/72)，时间冲突与模糊范围
# ---------------------------------------------------------------------------

_TIME_SEPARATORS = ("~", "～", "至", "—", "--")
_DATE_ONLY = re.compile(r"\d{4}-\d{2}-\d{2}")


def _safe_parse_datetime(value) -> datetime | None:
    try:
        return parse_datetime(value)
    except (BusinessError, ValueError, TypeError):
        return None


def _time_window(value) -> tuple[datetime | None, datetime | None]:
    """解析时间点或时间范围；支持 dict {start/end} 与「A~B」字符串。

    仅含日期的字符串（如 2026-11-25）表示“当天某个未知时刻”，按整天区间处理，
    不补造钟点；与对方时间同日时不会因缺少钟点而被判为时间冲突。
    """
    if value in (None, ""):
        return (None, None)
    if isinstance(value, dict):
        start = _safe_parse_datetime(value.get("start") or value.get("from"))
        end = _safe_parse_datetime(value.get("end") or value.get("to"))
    else:
        text = str(value).strip()
        if _DATE_ONLY.fullmatch(text):
            start = _safe_parse_datetime(text)
            end = start + timedelta(days=1) - timedelta(seconds=1) if start else None
            return (start, end)
        start = end = None
        for separator in _TIME_SEPARATORS:
            if separator in text:
                left, right = text.split(separator, 1)
                start = _safe_parse_datetime(left)
                end = _safe_parse_datetime(right)
                break
        else:
            start = _safe_parse_datetime(text)
            end = start
    if start and end and end < start:
        start, end = end, start
    if start and not end:
        end = start
    if end and not start:
        start = end
    return (start, end)


def _is_date_only(value) -> bool:
    return isinstance(value, str) and bool(_DATE_ONLY.fullmatch(value.strip()))


def _time_relation(lost_time, found_time) -> dict:
    """时间关系判定：冲突 / 兼容 / 相似度（exp 衰减）。"""
    lost_start, lost_end = _time_window(lost_time)
    found_start, found_end = _time_window(found_time)
    if not lost_start or not found_start:
        return {"available": False, "conflict": False, "delta_hours": None, "similarity": None}
    tolerance = timedelta(hours=TIME_CONFLICT_HOURS)
    # 仅含日期的拾取记录：日期在丢失日期之前（前一日或更早）即视为时间冲突；
    # 与丢失同日时按整天区间处理，不因未提供钟点而被排除。
    date_only_before = _is_date_only(found_time) and found_start.date() < lost_start.date()
    if date_only_before or found_end < lost_start - tolerance:
        # 拾取时间明确早于丢失时间（超过容差）
        return {
            "available": True,
            "conflict": True,
            "delta_hours": max(0.0, (lost_start - found_end).total_seconds() / 3600),
            "similarity": 0.0,
        }
    if found_start <= lost_end:
        # 区间重叠（含点值相等或拾取略早于丢失但在容差内）：模糊范围相容
        delta_hours = 0.0
    else:
        delta_hours = (found_start - lost_end).total_seconds() / 3600
    similarity = math.exp(-delta_hours / TIME_DECAY_HOURS)
    return {"available": True, "conflict": False, "delta_hours": delta_hours, "similarity": similarity}


# ---------------------------------------------------------------------------
# 5. 品牌与描述相似度：同义词归一 + 字符相似度（非 Embedding）
# ---------------------------------------------------------------------------

_BRAND_SYNONYMS = {
    "apple": "Apple", "苹果": "Apple", "iphone": "Apple", "airpods": "Apple", "macbook": "Apple",
    "huawei": "Huawei", "华为": "Huawei", "honor": "Honor", "荣耀": "Honor",
    "xiaomi": "Xiaomi", "小米": "Xiaomi", "redmi": "Redmi", "红米": "Redmi",
    "oppo": "OPPO", "vivo": "vivo",
    "samsung": "Samsung", "三星": "Samsung",
    "lenovo": "Lenovo", "联想": "Lenovo",
    "dell": "Dell", "戴尔": "Dell",
    "hp": "HP", "惠普": "HP",
    "sony": "Sony", "索尼": "Sony",
    "nike": "Nike", "耐克": "Nike",
    "adidas": "Adidas", "阿迪达斯": "Adidas",
    "disney": "Disney", "迪士尼": "Disney",
}

_DESCRIPTION_SYNONYMS = (
    ("捡到", "拾到"), ("拾获", "拾到"), ("捡拾", "拾到"),
    ("遗失", "丢失"), ("丢掉", "丢失"), ("丢啦", "丢失"),
    ("大概", "约"), ("大约", "约"),
)


def _normalize_brand(value) -> str:
    text = str(value or "").strip()
    if not text:
        return ""
    normalized = normalize_text(text)
    return _BRAND_SYNONYMS.get(normalized, normalized) if normalized else ""


def _brand_similarity(lost: dict, found: dict):
    left = _normalize_brand(lost.get("brand"))
    right = _normalize_brand(found.get("brand"))
    if not left or not right:
        return None, {}, "维度缺失：品牌信息不完整"
    details = {"lost_normalized": left, "found_normalized": right}
    if left == right:
        return 1.0, details, f"品牌一致：{left}"
    if left in right or right in left:
        return 0.8, details, f"品牌相近：{left} ≈ {right}"
    ratio = SequenceMatcher(None, left, right).ratio()
    if ratio >= 0.85:
        return ratio, details, f"品牌相近：{left} ≈ {right}"
    return 0.0, details, f"品牌不一致：{lost.get('brand')} vs {found.get('brand')}"


def _normalize_description(text) -> str:
    text = str(text or "")
    for old, new in _DESCRIPTION_SYNONYMS:
        text = text.replace(old, new)
    return text


def _description_similarity(lost: dict, found: dict):
    left = str(lost.get("description") or "").strip()
    right = str(found.get("description") or "").strip()
    if not left or not right:
        return None, {}, "维度缺失：描述信息不完整"
    # 优先使用 Embedding 语义相似度（BAAI/bge-small-zh-v1.5）；
    # 模型不可用时回退到字符级相似度，并在 details 中明确标记实际方法。
    semantic = semantic_similarity(left, right)
    method = embedding_status()["method"]
    details = {
        "method": method,
        "semantic_model": embedding_status()["model"] if method == "embedding" else "",
    }
    if method == "embedding":
        similarity = semantic
        if similarity >= 0.7:
            reason = f"描述语义高度相似（Embedding 余弦相似度 {round(similarity, 4)}）"
        elif similarity >= 0.4:
            reason = f"描述语义部分相似（Embedding 余弦相似度 {round(similarity, 4)}）"
        else:
            reason = f"描述语义相似度低（Embedding 余弦相似度 {round(similarity, 4)}）"
    else:
        similarity = text_similarity(_normalize_description(left), _normalize_description(right))
        details["method"] = "fallback_char_similarity"
        if similarity >= 0.7:
            reason = f"描述高度相似（字符相似度 {round(similarity, 4)}，Embedding 不可用）"
        elif similarity >= 0.4:
            reason = f"描述部分相似（字符相似度 {round(similarity, 4)}，Embedding 不可用）"
        else:
            reason = f"描述相似度低（字符相似度 {round(similarity, 4)}，Embedding 不可用）"
    return similarity, details, reason


# ---------------------------------------------------------------------------
# 综合评分
# ---------------------------------------------------------------------------


def match_level(score: float, effective_weight: float) -> tuple[str, str]:
    """匹配等级；有效权重不足时优先标记信息不足，不推荐为高度匹配。"""
    if effective_weight < MIN_EFFECTIVE_WEIGHT:
        return "insufficient_information", "信息不足，不推荐判定为高度匹配"
    if score >= 85:
        return "high", "高度匹配"
    if score >= 65:
        return "possible", "可能匹配"
    if score >= 40:
        return "low", "低度匹配"
    return "not_recommended", "不推荐"


def calculate_match(lost: dict, found: dict, weights: dict | None = None,
                    weight_meta: dict | None = None) -> dict:
    """计算单对（失物, 拾物）的多维度加权匹配结果。

    参数：
    - weights：维度权重字典（缺省用固定 WEIGHTS）；自适应模式传入
      resolve_weight_config 返回的权重。
    - weight_meta：权重来源元信息（key/reason/source），用于结果标注。

    冲突处理：
    - 时间冲突：拾取明显早于丢失 → 排除（excluded=True，分数置 0）。
    - 类别冲突：类别相似度为 0（大类完全不同）→ 不排除但整体降权
      （类别冲突惩罚因子），因为类别完全不符的候选不可能是同一物品。
    - 型号/品牌冲突：双方品牌均有值且完全不同 → 记录 brand_conflict，
      brand 维度本身贡献 0（天然降权），并在理由中标注。
    """
    active_weights = weights if weights is not None else WEIGHTS
    raw: dict[str, float] = {}
    details: dict[str, dict] = {}
    reasons: list[str] = []

    dimension_functions = (
        ("category", _category_similarity),
        ("color", _color_similarity),
        ("location", _location_similarity),
        ("brand", _brand_similarity),
        ("description", _description_similarity),
    )
    for name, func in dimension_functions:
        similarity, detail, reason = func(lost, found)
        if similarity is not None:
            raw[name] = max(0.0, min(1.0, float(similarity)))
            details[name] = {"reason": reason, **detail}
            reasons.append(reason)

    time_relation = _time_relation(lost.get("event_time"), found.get("event_time"))
    if time_relation["available"]:
        raw["time"] = 0.0 if time_relation["conflict"] else float(time_relation["similarity"])
        details["time"] = {
            "reason": "时间冲突：拾取时间早于丢失时间" if time_relation["conflict"] else "",
            "delta_hours": round(time_relation["delta_hours"], 4) if time_relation["delta_hours"] is not None else None,
            "similarity_formula": "exp(-delta_t / 72)",
            "time_decay_hours": TIME_DECAY_HOURS,
        }
        if time_relation["conflict"]:
            reasons.append("时间冲突：拾取时间明显早于丢失时间，该候选被排除")
        else:
            delta = time_relation["delta_hours"] or 0.0
            similarity = time_relation["similarity"]
            if similarity >= 0.9:
                reasons.append(f"时间吻合：拾取晚于丢失约 {round(delta, 1)} 小时（exp(-Δt/72)={round(similarity, 4)}）")
            elif similarity >= 0.5:
                reasons.append(f"时间较近：间隔约 {round(delta, 1)} 小时（相似度 {round(similarity, 4)}）")
            else:
                reasons.append(f"时间间隔较远：约 {round(delta, 1)} 小时（相似度 {round(similarity, 4)}）")

    # 图片相似度：仅当双方记录都关联有效图片时参与；缺失/损坏明确标记不可用
    image_weight = float(active_weights.get("image", 0.0) or 0.0)
    image_detail: dict | None = None
    if image_weight > 0:
        if image_backend is None:
            image_detail = {
                "available": False,
                "status": "model_unavailable",
                "similarity": None,
                "reason": "图片相似度依赖未安装（torch/transformers），不参与评分",
            }
        else:
            target_image = str(lost.get("image_path") or "").strip()
            candidate_image = str(found.get("image_path") or "").strip()
            if not target_image or not candidate_image:
                image_detail = {
                    "available": False,
                    "status": "unavailable",
                    "similarity": None,
                    "reason": "至少一方未关联图片，图片维度不参与评分（不视为不匹配）",
                }
            else:
                comparison = image_backend.similarity_between(target_image, candidate_image)
                if comparison.get("status") == "ok":
                    cosine = float(comparison["similarity"])
                    raw["image"] = max(0.0, min(1.0, cosine))
                    details["image"] = {
                        "available": True,
                        "status": "ok",
                        "cosine": cosine,
                        "device": comparison.get("device", "cpu"),
                        "cached": comparison.get("cached", False),
                        "reason": f"CLIP 图片余弦相似度 {cosine:.4f}",
                    }
                    reasons.append(f"图片相似：CLIP 余弦相似度 {cosine:.4f}")
                else:
                    image_detail = {
                        "available": False,
                        "status": comparison.get("status", "unavailable"),
                        "similarity": None,
                        "reason": comparison.get("reason", "图片不可用"),
                    }

    # 冲突检测
    time_conflict = bool(time_relation["available"] and time_relation["conflict"])
    category_conflict = bool(raw.get("category") is not None and raw["category"] == 0.0)
    brand_values = (
        str(lost.get("brand") or "").strip(),
        str(found.get("brand") or "").strip(),
    )
    brand_conflict = bool(brand_values[0] and brand_values[1] and raw.get("brand") == 0.0)

    # 有效权重：只有「双方均有值」的维度参与；图片缺失时不进入分母，不惩罚其他维度
    non_image_weight = sum(
        weight for name, weight in active_weights.items() if name != "image"
    )
    effective_weights = {
        name: weight
        for name, weight in active_weights.items()
        if name != "image" and name in raw
    }
    if image_weight > 0 and "image" in raw:
        effective_weights["image"] = image_weight
    available_weight = sum(effective_weights.values())
    denominator = non_image_weight + (image_weight if "image" in raw else 0.0)
    if denominator > 0:
        total = sum(effective_weights[name] * raw[name] for name in effective_weights) / denominator
    else:
        total = 0.0

    # 类别冲突整体降权（自适应模式下类别完全不符的候选惩罚更明显）
    category_penalty = 0.5 if category_conflict else 1.0
    if category_conflict:
        reasons.append("类别冲突：物品类别完全不同，综合分已按 0.5 惩罚因子降权")
    total = total * category_penalty

    effective_weight = round(available_weight / denominator, 4) if denominator > 0 else 0.0

    if brand_conflict:
        reasons.append("型号/品牌冲突：双方品牌均有值且完全不同，品牌维度记 0")

    # 精确列出缺失维度（基于 active_weights 中除 image 外的因素）
    missing_dimensions = [
        DIMENSION_LABELS[name]
        for name in active_weights
        if name != "image" and name not in raw
    ]
    if missing_dimensions:
        reasons.append(f"缺失维度：{'、'.join(missing_dimensions)}（未贡献分值；证据覆盖率 {effective_weight:.0%}）")
    if image_detail is not None:
        reasons.append(f"图片维度不可用：{image_detail['reason']}")
    if effective_weight < MIN_EFFECTIVE_WEIGHT:
        reasons.append(f"信息不足：有效权重 {effective_weight} 低于 {MIN_EFFECTIVE_WEIGHT}，不推荐判定为高度匹配")

    level, level_label = match_level(total * 100, effective_weight)
    breakdown = {}
    for name, value in raw.items():
        weight = effective_weights.get(name, 0.0)
        breakdown[name] = {
            "similarity": round(value, 4),
            "original_weight": active_weights.get(name, weight),
            "weighted_contribution": round(weight * value / denominator, 4) if denominator else 0.0,
            **details.get(name, {}),
        }
    if "image" in details:
        breakdown["image"] = {
            "similarity": round(raw["image"], 4),
            "original_weight": image_weight,
            "weighted_contribution": round(image_weight * raw["image"] / denominator, 4) if denominator else 0.0,
            **details["image"],
        }
    elif image_detail is not None:
        breakdown["image"] = {
            "similarity": None,
            "original_weight": image_weight,
            "weighted_contribution": 0.0,
            **image_detail,
        }

    return {
        "score": 0.0 if time_conflict else round(total * 100, 2),
        "breakdown": breakdown,
        "compared_dimensions": list(raw),
        "effective_weight": effective_weight,
        "effective_weight_percent": round(effective_weight * 100, 2),
        "information_sufficient": effective_weight >= MIN_EFFECTIVE_WEIGHT,
        "match_level": level,
        "match_level_label": level_label,
        "match_reasons": reasons,
        "excluded": time_conflict,
        "exclusion_reason": "拾取时间明显早于丢失时间" if time_conflict else "",
        "conflicts": {
            "time": time_conflict,
            "category": category_conflict,
            "brand": brand_conflict,
        },
        "weight_mode": "adaptive" if weights is not None else "fixed",
        "weight_config": weight_meta,
        "semantic_model_note": SEMANTIC_MODEL_NOTE,
        "semantic_method": embedding_status()["method"],
    }


# ---------------------------------------------------------------------------
# 基准关键词匹配算法（供对比实验）
# ---------------------------------------------------------------------------

BASELINE_FIELDS = ("category", "subcategory", "color", "brand")
BASELINE_FIELD_LABELS = {"category": "类别", "subcategory": "子类别", "color": "颜色", "brand": "品牌", "campus": "校区", "place": "地点"}


def baseline_keyword_match(lost: dict, found: dict) -> dict:
    """基准算法：失物字段的字面关键词在拾物公开文本中的命中率，不做同义词/模糊匹配。"""
    keywords: list[tuple[str, str]] = []
    for field in BASELINE_FIELDS:
        value = str(lost.get(field) or "").strip()
        if value:
            keywords.append((BASELINE_FIELD_LABELS[field], value))
    lost_location = lost.get("location") or {}
    if isinstance(lost_location, dict):
        for field in ("campus", "place"):
            value = str(lost_location.get(field) or "").strip()
            if value:
                keywords.append((BASELINE_FIELD_LABELS[field], value))
    description = str(lost.get("description") or "").strip()
    if description:
        keywords.extend(("描述词", token) for token in text_tokens(description))

    target_text = normalize_text(
        " ".join(
            str(found.get(field) or "")
            for field in ("category", "subcategory", "color", "brand", "description")
        )
        + " "
        + " ".join(str(value or "") for value in _location_parts(found).values())
    )
    matched = [f"{label}:{value}" for label, value in keywords if normalize_text(value) in target_text]
    missing = [f"{label}:{value}" for label, value in keywords if normalize_text(value) not in target_text]
    total = len(keywords)
    score = round(100.0 * len(matched) / total, 2) if total else 0.0
    return {
        "algorithm": "baseline_keyword",
        "score": score,
        "matched_count": len(matched),
        "keyword_total": total,
        "matched_keywords": matched[:10],
        "missing_keywords": missing[:10],
        "note": "基准关键词字面匹配：不做同义词、模糊与时间推理，仅用于对比实验",
    }


# ---------------------------------------------------------------------------
# 匹配入口
# ---------------------------------------------------------------------------


def match_items(payload: dict) -> dict:
    data_mode = payload.get("data_mode", "formal")
    algorithm = str(payload.get("algorithm", "weighted"))
    if algorithm not in ALGORITHMS:
        raise BusinessError("invalid_algorithm", "algorithm 只能是 weighted、baseline 或 both")
    weight_mode = str(payload.get("weight_mode", "fixed"))
    if weight_mode not in WEIGHT_MODES:
        raise BusinessError("invalid_weight_mode", "weight_mode 只能是 fixed 或 adaptive")
    source_type = payload.get("item_type")
    if source_type not in {"lost", "found"}:
        raise BusinessError("invalid_item_type", "item_type 必须是 lost 或 found")
    if payload.get("item_id"):
        source = get_record(source_type, str(payload["item_id"]), data_mode)
    elif isinstance(payload.get("item"), dict):
        source = payload["item"]
    else:
        raise BusinessError("missing_item", "请提供 item_id 或 item 对象")
    target_type = "found" if source_type == "lost" else "lost"
    filename = "found_items.json" if target_type == "found" else "lost_items.json"
    targets = ensure_list(load_json(data_path(filename, data_mode), []), filename)
    minimum = float(payload.get("min_score", 45))
    top_n = int(payload.get("top_n", 3))
    if not 0 <= minimum <= 100 or not 1 <= top_n <= 50:
        raise BusinessError("invalid_match_parameter", "min_score 应在 0-100，top_n 应在 1-50")

    # 自适应模式：根据目标物品类别选择权重配置（子类可覆盖）
    weight_config = None
    adaptive_weights = None
    if weight_mode == "adaptive":
        source_category, source_subcategory = _resolve_category(source)
        weight_config = resolve_weight_config(source_category, source_subcategory)
        adaptive_weights = weight_config["weights"]

    candidates = []
    excluded_by_status = 0
    excluded_by_time_conflict = 0
    insufficient_information_count = 0
    for target in targets:
        if target.get("status") != "open":
            excluded_by_status += 1
            continue
        lost, found = (source, target) if source_type == "lost" else (target, source)
        weighted = calculate_match(
            lost, found,
            weights=adaptive_weights if weight_mode == "adaptive" else None,
            weight_meta=weight_config if weight_mode == "adaptive" else None,
        )
        if weighted["excluded"]:
            excluded_by_time_conflict += 1
            continue
        baseline = baseline_keyword_match(lost, found)
        if algorithm == "baseline":
            score = baseline["score"]
            level, level_label = match_level(score, 1.0)
            entry = {
                "algorithm": "baseline",
                "score": score,
                "breakdown": {"keyword_match": baseline},
                "compared_dimensions": ["keyword_match"],
                "effective_weight": 1.0,
                "effective_weight_percent": 100.0,
                "information_sufficient": True,
                "match_level": level,
                "match_level_label": level_label,
                "match_reasons": [
                    f"关键词命中 {baseline['matched_count']}/{baseline['keyword_total']}",
                    *([f"未命中关键词：{'、'.join(baseline['missing_keywords'][:5])}"] if baseline["missing_keywords"] else []),
                    "基准算法不做同义词与模糊匹配，仅用于对比实验",
                ],
                "excluded": False,
                "exclusion_reason": "",
            }
        else:
            entry = {
                "algorithm": "weighted",
                **weighted,
            }
            if algorithm == "both":
                entry["baseline"] = baseline
        if not entry["information_sufficient"]:
            insufficient_information_count += 1
        if entry["score"] >= minimum:
            entry = {"item": public_item(target), **entry}
            candidates.append(entry)
    candidates.sort(key=lambda entry: entry["score"], reverse=True)
    excluded_count = excluded_by_status + excluded_by_time_conflict
    return {
        "success": True,
        "status": "completed",
        "data_mode": data_mode,
        "algorithm": algorithm,
        "weight_mode": weight_mode,
        "weight_config": weight_config,
        "image_similarity_available": image_similarity_available(),
        "algorithm_notes": {
            "weighted": "六维度加权评分（类别/颜色/地点/时间/品牌及描述/图片），缺失的非图片维度未贡献分值，分母保留其权重；描述维度优先使用 Embedding 语义模型，图片维度使用 CLIP",
            "baseline": "关键词字面命中率基准，用于对比实验",
            "semantic_model": SEMANTIC_MODEL_NOTE,
            "adaptive": "按目标物品类别选择差异化权重（knowledge/matching_weights.json）；缺失或损坏图片时图片维度不参与，不按相似度 0 计算",
        },
        "image_backend": image_backend.backend_status() if image_backend else None,
        "semantic_embedding": embedding_status(),
        "source_item": public_item(source) if source.get("id") else {"type": source_type},
        "candidate_count": len(candidates),
        "candidates": candidates[:top_n],
        "weights": adaptive_weights if weight_mode == "adaptive" else WEIGHTS,
        "weight_groups": WEIGHT_GROUPS,
        "location_subweights": LOCATION_SUBWEIGHTS,
        "minimum_effective_weight": MIN_EFFECTIVE_WEIGHT,
        "time_conflict_hours": TIME_CONFLICT_HOURS,
        "time_decay_hours": TIME_DECAY_HOURS,
        "time_similarity_formula": "exp(-delta_t / 72)，delta_t 单位为小时",
        "excluded_count": excluded_count,
        "excluded_by_status": excluded_by_status,
        "excluded_by_time_conflict": excluded_by_time_conflict,
        "insufficient_information_count": insufficient_information_count,
        "ownership_determination": "not_determined",
        "message": "匹配分数仅供人工核查，不构成物品归属认定。",
    }


if __name__ == "__main__":
    run_cli(match_items)
