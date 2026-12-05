"""共享的数据安全、命令行、自然语言提取与匹配工具。"""
from __future__ import annotations

import argparse
import copy
import json
import os
import re
import sys
import tempfile
import threading
import unicodedata
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from difflib import SequenceMatcher
from pathlib import Path
from typing import Any, Callable

try:
    from . import db as _db
except ImportError:  # pragma: no cover - 脚本直跑场景
    import db as _db

BASE_DIR = Path(__file__).resolve().parents[1]
DATA_DIR = BASE_DIR / "data"
TEST_DATA_DIR = BASE_DIR / "tests" / "data"
IMAGES_DIR = BASE_DIR / "images"
REPORTS_DIR = BASE_DIR / "reports"
LOCAL_TZ = timezone(timedelta(hours=8))
DATA_LABEL = "模拟数据-非真实师生信息"
_THREAD_LOCKS: dict[str, threading.RLock] = {}
_THREAD_LOCKS_GUARD = threading.Lock()

# ---------------------------------------------------------------------------
# SQLite 数据层：SQLite 是唯一生产业务数据源。
# 数据目录下 liyuan.db（formal）与 liyuan_test.db（test）分别承载正式与测试数据。
# 兼容环境变量 LIYUAN_DB_PATH 自定义库位置（部署/测试用）。
# ---------------------------------------------------------------------------
_DB_FILENAME = "liyuan.db"
_TEST_DB_FILENAME = "liyuan_test.db"
_DB_PATH_ENV = os.environ.get("LIYUAN_DB_PATH", "").strip()


def _default_db_path(data_mode: str) -> Path:
    # LIYUAN_DB_PATH 仅覆盖 formal 库（部署自定义位置）；test 库始终独立。
    if data_mode == "formal" and _DB_PATH_ENV:
        return Path(_DB_PATH_ENV)
    root = TEST_DATA_DIR if data_mode == "test" else DATA_DIR
    return root / (_DB_FILENAME if data_mode == "formal" else _TEST_DB_FILENAME)


# 运行期解析当前生效的库路径；正式与测试各自独立。
DB_PATH = _default_db_path("formal")
TEST_DB_PATH = _default_db_path("test")

if os.name == "nt":
    import msvcrt
else:
    import fcntl


class BusinessError(Exception):
    """可向命令行调用方返回的业务错误。"""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code
        self.message = message


def now_iso() -> str:
    return datetime.now(LOCAL_TZ).isoformat(timespec="seconds")


def normalize_text(value: Any) -> str:
    text = unicodedata.normalize("NFKC", str(value or "")).casefold()
    return "".join(char for char in text if char.isalnum())


def project_path(path: str | Path) -> Path:
    """把输入限制在项目目录，拒绝路径穿越与外部绝对路径。"""
    candidate = Path(path)
    if not candidate.is_absolute():
        candidate = BASE_DIR / candidate
    resolved = candidate.resolve()
    try:
        resolved.relative_to(BASE_DIR)
    except ValueError as exc:
        raise BusinessError("path_outside_project", "文件路径必须位于当前项目目录内") from exc
    return resolved


def data_root(data_mode: str = "formal") -> Path:
    if data_mode not in {"formal", "test"}:
        raise BusinessError("invalid_data_mode", "data_mode 只能是 formal 或 test")
    return TEST_DATA_DIR if data_mode == "test" else DATA_DIR


def data_path(filename: str, data_mode: str = "formal") -> Path:
    allowed = {
        "lost_items.json",
        "found_items.json",
        "claims.json",
        "notifications.json",
        "private/verification.json",
        "private/security_audit.json",
        "private/staff_tokens.json",
    }
    if filename not in allowed:
        raise BusinessError("invalid_data_file", "不允许的数据文件名")
    return data_root(data_mode) / filename


# ---------------------------------------------------------------------------
# SQLite 桥接：业务数据（data/ 与 tests/data/ 下）走 SQLite；其余（knowledge/、
# reports/ 等）保持 JSON 文件。SQLite 是唯一生产业务数据源。
# ---------------------------------------------------------------------------

def _business_filename(path: Path) -> str:
    """从项目内路径反推业务数据文件名（如 data/lost_items.json -> lost_items.json）。

    仅当文件属于 7 个业务数据白名单时返回逻辑名；其余（knowledge/、测试 fixture、
    reports/ 等）返回空字符串，继续走 JSON 文件读写。
    """
    try:
        rel = path.relative_to(DATA_DIR)
    except ValueError:
        try:
            rel = path.relative_to(TEST_DATA_DIR)
        except ValueError:
            return ""
    name = rel.as_posix()
    allowed = {
        "lost_items.json",
        "found_items.json",
        "claims.json",
        "notifications.json",
        "private/verification.json",
        "private/security_audit.json",
        "private/staff_tokens.json",
    }
    return name if name in allowed else ""


def _data_mode_of(path: Path) -> str:
    try:
        path.relative_to(TEST_DATA_DIR)
        return "test"
    except ValueError:
        return "formal"


def _db_path_of(path: Path) -> Path:
    return _default_db_path(_data_mode_of(path))


def _is_business_data(path: Path) -> bool:
    return bool(_business_filename(path))


def resolve_db_path(data_mode: str) -> Path:
    return _default_db_path(data_mode)


@contextmanager
def file_lock(path: Path):
    """跨文件原子写保护。

    业务数据：委托 SQLite 事务（可重入 BEGIN IMMEDIATE，天然串行化）；
    非业务文件（knowledge/ 等）：保留原文件锁 + 线程锁。
    """
    resolved = project_path(path)
    if _is_business_data(resolved):
        with _db.transaction(_db_path_of(resolved)):
            yield
        return
    lock_path = resolved.with_name(resolved.name + ".lock")
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    key = str(lock_path).casefold()
    with _THREAD_LOCKS_GUARD:
        thread_lock = _THREAD_LOCKS.setdefault(key, threading.RLock())
    with thread_lock:
        with lock_path.open("a+b") as handle:
            handle.seek(0, os.SEEK_END)
            if handle.tell() == 0:
                handle.write(b"\0")
                handle.flush()
            handle.seek(0)
            if os.name == "nt":
                msvcrt.locking(handle.fileno(), msvcrt.LK_LOCK, 1)
            else:
                fcntl.flock(handle.fileno(), fcntl.LOCK_EX)
            try:
                yield
            finally:
                handle.seek(0)
                if os.name == "nt":
                    msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
                else:
                    fcntl.flock(handle.fileno(), fcntl.LOCK_UN)


def _read_unlocked(path: Path, default: Any) -> Any:
    filename = _business_filename(path)
    if filename:
        return _db.load(filename, default, _db_path_of(path))
    if not path.exists():
        return copy.deepcopy(default)
    try:
        with path.open("r", encoding="utf-8") as handle:
            return json.load(handle)
    except json.JSONDecodeError as exc:
        raise BusinessError(
            "data_corrupted",
            f"JSON 文件损坏，已停止读写以免覆盖原文件：{path.relative_to(BASE_DIR)}（第 {exc.lineno} 行）",
        ) from exc
    except UnicodeDecodeError as exc:
        raise BusinessError("invalid_encoding", "数据文件必须使用 UTF-8 编码") from exc
    except OSError as exc:
        raise BusinessError("read_failed", f"读取文件失败：{exc}") from exc


def load_json(path: str | Path, default: Any) -> Any:
    resolved = project_path(path)
    # 业务数据读走 SQLite（WAL 模式读不阻塞写），无需加写事务锁；
    # 非业务文件仍用文件锁保证读一致性。
    if _business_filename(resolved):
        return _read_unlocked(resolved, default)
    with file_lock(resolved):
        return _read_unlocked(resolved, default)


def _atomic_write_unlocked(path: Path, value: Any) -> None:
    filename = _business_filename(path)
    if filename:
        _db.write_unlocked(filename, value, _db_path_of(path))
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary_name = tempfile.mkstemp(
        prefix=path.name + ".", suffix=".tmp", dir=path.parent
    )
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8", newline="\n") as handle:
            json.dump(value, handle, ensure_ascii=False, indent=2)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary_name, path)
    except Exception:
        try:
            os.unlink(temporary_name)
        except OSError:
            pass
        raise


def save_json(path: str | Path, value: Any) -> None:
    resolved = project_path(path)
    with file_lock(resolved):
        _atomic_write_unlocked(resolved, value)


def update_json(path: str | Path, default: Any, mutator: Callable[[Any], tuple[Any, Any]]) -> Any:
    """在锁内读取、修改并原子替换；mutator 返回（新数据，业务结果）。"""
    resolved = project_path(path)
    filename = _business_filename(resolved)
    if filename:
        return _db.update(filename, default, mutator, _db_path_of(resolved))
    with file_lock(resolved):
        current = _read_unlocked(resolved, default)
        updated, result = mutator(current)
        _atomic_write_unlocked(resolved, updated)
        return result


def read_json_unlocked(path: str | Path, default: Any) -> Any:
    """在已持有 file_lock 的情况下读取，供需要同时改写多个文件的流程复用。"""
    return _read_unlocked(project_path(path), default)


def write_json_unlocked(path: str | Path, value: Any) -> None:
    """在已持有 file_lock 的情况下原子写入，供需要同时改写多个文件的流程复用。"""
    _atomic_write_unlocked(project_path(path), value)


def require_confirmation(payload: dict[str, Any]) -> None:
    if payload.get("confirm") is not True:
        raise BusinessError("confirmation_required", "写入业务数据前必须显式传入 confirm: true")


def ensure_list(value: Any, name: str) -> list:
    if not isinstance(value, list):
        raise BusinessError("data_shape_invalid", f"{name} 必须是 JSON 数组")
    return value


def ensure_dict(value: Any, name: str) -> dict:
    if not isinstance(value, dict):
        raise BusinessError("data_shape_invalid", f"{name} 必须是 JSON 对象")
    return value


_ITEM_ID_PATTERN = re.compile(r"([LF])(\d{1,6})")


def normalize_item_id(value: Any) -> str:
    """规范 L/F 编号：去空白与连字符、转大写，并把 F001 这类短编号补足为六位。"""
    compact = re.sub(r"[\s-]", "", str(value or "")).upper()
    match = _ITEM_ID_PATTERN.fullmatch(compact)
    return f"{match.group(1)}{match.group(2).zfill(6)}" if match else compact


def next_id(records: list[dict[str, Any]], prefix: str) -> str:
    maximum = 0
    for record in records:
        match = re.fullmatch(re.escape(prefix) + r"(\d{6})", str(record.get("id", "")))
        if match:
            maximum = max(maximum, int(match.group(1)))
    return f"{prefix}{maximum + 1:06d}"


def parse_datetime(value: Any) -> datetime | None:
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError as exc:
        raise BusinessError("invalid_datetime", f"无效时间：{value}，请使用 ISO 8601 格式") from exc
    return parsed.replace(tzinfo=LOCAL_TZ) if parsed.tzinfo is None else parsed


def _extract_datetime(text: str, current: datetime | None = None) -> str:
    """从绝对日期或“昨天晚上”等相对表述中提取北京时间。"""
    current = current or datetime.now(LOCAL_TZ)
    if current.tzinfo is None:
        current = current.replace(tzinfo=LOCAL_TZ)
    day = None
    date_match = re.search(
        r"(20\d{2})\s*[-/.年]\s*(\d{1,2})\s*[-/.月]\s*(\d{1,2})\s*日?",
        text,
    )
    if date_match:
        try:
            day = current.replace(
                year=int(date_match.group(1)),
                month=int(date_match.group(2)),
                day=int(date_match.group(3)),
            )
        except ValueError as exc:
            raise BusinessError("invalid_datetime", "文本中的日期无效") from exc
    else:
        for words, offset in (
            (("前天", "前晚"), -2),
            (("昨天", "昨晚", "昨日"), -1),
            (("今天", "今晚", "今早", "今日"), 0),
        ):
            if any(word in text for word in words):
                day = current + timedelta(days=offset)
                break
    time_match = re.search(r"(?<!\d)([01]?\d|2[0-3])\s*[:：点时]\s*([0-5]?\d)?\s*分?", text)
    if not day and not time_match:
        return ""
    day = day or current
    if time_match:
        hour = int(time_match.group(1))
        minute = 30 if "半" in text[time_match.start():time_match.end() + 1] else int(time_match.group(2) or 0)
        if any(marker in text for marker in ("下午", "傍晚", "晚上", "夜里", "夜间", "昨晚", "今晚")) and hour < 12:
            hour += 12
        if "中午" in text and hour < 11:
            hour += 12
    else:
        hour = next((value for markers, value in (
            (("凌晨",), 2), (("早上", "上午", "今早"), 9), (("中午",), 12),
            (("下午",), 15), (("傍晚",), 18), (("晚上", "夜里", "夜间", "昨晚", "今晚"), 20),
        ) if any(marker in text for marker in markers)), 12)
        minute = 0
    return day.replace(hour=hour, minute=minute, second=0, microsecond=0).isoformat()


def extract_item_info(text: str) -> dict[str, Any]:
    """基于本地知识库的确定性提取；不调用外部模型。"""
    text = str(text or "").strip()
    lowered = unicodedata.normalize("NFKC", text).casefold()
    categories = load_json(BASE_DIR / "knowledge" / "item_categories.json", {})["categories"]
    category, subcategory = "", ""
    best_length = 0
    for group in categories:
        for item in group.get("items", []):
            for keyword in item.get("keywords", []):
                normalized = unicodedata.normalize("NFKC", keyword).casefold()
                if normalized in lowered and len(normalized) > best_length:
                    category, subcategory = group["name"], item["name"]
                    best_length = len(normalized)
        if not category and any(word.casefold() in lowered for word in group.get("keywords", [])):
            category = group["name"]
    colors = {
        "黑色": ["黑色", "黑"], "白色": ["白色", "白"], "银色": ["银色", "银灰"],
        "灰色": ["灰色", "灰"], "蓝色": ["蓝色", "蓝"], "红色": ["红色", "红"],
        "绿色": ["绿色", "绿"], "黄色": ["黄色", "黄"], "粉色": ["粉色", "粉红"],
        "紫色": ["紫色", "紫"], "棕色": ["棕色", "咖啡色"], "透明": ["透明"],
    }
    color = next((name for name, words in colors.items() if any(word in text for word in words)), "")
    brands = ["Apple", "苹果", "iPhone", "Huawei", "华为", "Xiaomi", "小米", "OPPO", "vivo", "Samsung", "三星", "Honor", "荣耀", "Redmi", "红米", "Lenovo", "联想", "Dell", "戴尔", "HP", "惠普", "Sony", "索尼", "Nike", "耐克", "Adidas", "阿迪达斯", "Disney", "迪士尼"]
    brand = next((name for name in brands if name.casefold() in lowered), "")
    campus, zone, place, floor = "", "", "", ""
    campus_data = load_campus_knowledge()["campuses"]
    for entry in campus_data:
        for label in [entry.get("name"), entry.get("short_name"), *entry.get("aliases", [])]:
            if label and label in text:
                campus = entry["name"]
                break
        if campus:
            break
    location_matches = []
    zone_matches = []
    for campus_entry in campus_data:
        if campus and campus_entry["name"] != campus:
            continue
        for zone_entry in campus_entry.get("zones", []):
            for zone_label in [zone_entry.get("name"), *zone_entry.get("aliases", [])]:
                if zone_label and zone_label in text:
                    zone_matches.append((campus_entry["name"], zone_entry["name"], len(zone_label)))
            for building in zone_entry.get("buildings", []):
                for building_label in [building.get("name"), *building.get("aliases", [])]:
                    if building_label and building_label in text:
                        location_matches.append(
                            (campus_entry["name"], zone_entry["name"], building["name"], len(building_label))
                        )
    if location_matches:
        longest = max(match[3] for match in location_matches)
        best_matches = [match for match in location_matches if match[3] == longest]
        campus, zone, place = best_matches[0][0], best_matches[0][1], best_matches[0][2]
        possible_campuses = {match[0] for match in best_matches}
        if not campus and len(possible_campuses) == 1:
            campus = best_matches[0][0]
        elif len(possible_campuses) > 1:
            campus = ""
    elif zone_matches:
        longest = max(match[2] for match in zone_matches)
        best_matches = [match for match in zone_matches if match[2] == longest]
        zone = best_matches[0][1]
        possible_campuses = {match[0] for match in best_matches}
        if not campus and len(possible_campuses) == 1:
            campus = best_matches[0][0]
    floor_match = re.search(
        r"(?<![0-9A-Za-z])(负?[0-9]{1,2}|[一二三四五六七八九十]{1,3}|[Bb][0-9]|[Ff][0-9])\s*(?:楼|层)(?![0-9])",
        text,
    )
    if floor_match:
        floor = floor_match.group(0).strip()
    return {
        "category": category,
        "subcategory": subcategory,
        "color": color,
        "brand": brand,
        "location": {"campus": campus, "zone": zone, "place": place, "floor": floor},
        "event_time": _extract_datetime(text),
        "description": text,
    }


def build_draft(payload: dict[str, Any]) -> dict[str, Any]:
    text = str(payload.get("text") or payload.get("description") or payload.get("image_description") or "")
    draft = extract_item_info(text)
    text_subcategory = draft.get("subcategory", "")
    for field in ("category", "subcategory", "color", "brand", "event_time"):
        if payload.get(field) is not None:
            value = str(payload[field]).strip()
            if field == "event_time" and value:
                value = _extract_datetime(value) or value
            draft[field] = value
    if "location" in payload:
        location = payload["location"]
        if isinstance(location, str):
            draft["location"]["place"] = location.strip()
        elif isinstance(location, dict):
            for field in ("campus", "zone", "place", "floor"):
                if location.get(field) is not None:
                    draft["location"][field] = str(location[field]).strip()
        else:
            raise BusinessError("invalid_location", "location 必须是字符串或包含 campus/zone/place/floor 的对象")
    for field in ("campus", "zone", "place", "floor"):
        if payload.get(field):
            draft["location"][field] = str(payload[field]).strip()
    if draft["location"].get("campus"):
        draft["location"]["campus"] = resolve_campus(draft["location"]["campus"])
    # 类别与子类归一为知识库标准名：结构化字段里的旧版类目名（如「数码产品」）不再原样入库，
    # 否则匹配、查询按标准名解析而统计按原始值分组，同类物品会被拆成两类。
    resolved_category, resolved_subcategory = resolve_category_text(
        draft["category"], draft["subcategory"], ""
    )
    draft["category"] = resolved_category or draft["category"]
    draft["subcategory"] = resolved_subcategory or draft["subcategory"]
    # 用户原话中明确出现“数据线”时，以确定性关键词为准，避免模型泛化成“充电器”。
    if text_subcategory == "数据线":
        draft["category"], draft["subcategory"] = "电子产品", "数据线"
    draft["description"] = str(payload.get("description") or text).strip()
    # DeepSeek 增强：LLM 可用时，用 JSON Output 提取结果填补确定性规则缺失的字段，
    # 绝不覆盖确定性结果（确定性基线更可控，LLM 仅作补充）。
    _llm_augment_draft(draft, text)
    return draft


def _llm_augment_draft(draft: dict[str, Any], text: str) -> None:
    """用 DeepSeek 结构化提取填补缺失字段（可选增强，失败静默回退）。

    默认关闭（避免无意消耗 API 配额）；设置 LIYUAN_ENABLE_LLM=1 后启用。
    """
    if not text:
        return
    if os.environ.get("LIYUAN_ENABLE_LLM", "").lower() not in {"1", "true", "yes", "on"}:
        return
    try:
        from . import llm
    except ImportError:  # pragma: no cover
        try:
            import llm
        except ImportError:
            return
    if not llm.llm_available():
        return
    try:
        extracted = llm.extract_item(text)
    except Exception:  # noqa: BLE001 - LLM 增强失败不影响确定性基线
        return
    if not extracted:
        return
    if not draft.get("category"):
        draft["category"] = extracted.get("category", "")
    if not draft.get("subcategory"):
        draft["subcategory"] = extracted.get("subcategory", "")
    if not draft.get("color"):
        draft["color"] = extracted.get("color", "")
    if not draft.get("brand"):
        draft["brand"] = extracted.get("brand", "")
    if not draft.get("event_time"):
        draft["event_time"] = extracted.get("event_time", "")
    location = draft.get("location") or {}
    for field in ("campus", "zone", "place", "floor"):
        if not location.get(field) and extracted.get(field):
            location[field] = extracted[field]
    draft["location"] = location
    # 校区归一（LLM 可能返回别名）
    if draft["location"].get("campus"):
        draft["location"]["campus"] = resolve_campus(draft["location"]["campus"])


def missing_fields(draft: dict[str, Any]) -> list[str]:
    missing = []
    if not draft.get("category"):
        missing.append("category")
    if not draft["location"].get("campus"):
        missing.append("campus")
    if not draft["location"].get("place"):
        missing.append("place")
    if not draft.get("event_time"):
        missing.append("event_time")
    if len(draft.get("description", "")) < 2:
        missing.append("description")
    return missing


def clarification_result(draft: dict[str, Any], kind: str) -> dict[str, Any]:
    labels = {
        "category": "物品属于什么类别（如手机、背包、水杯）？",
        "campus": "事件发生在粤海校区还是丽湖校区？",
        "place": "具体在哪个地点（如图书馆、食堂、运动场）？",
        "event_time": "大概什么时候丢失或拾到？请给出日期和时间。",
        "description": "请补充物品描述，包括可公开的颜色、外观等信息。",
    }
    missing = missing_fields(draft)
    return {
        "success": True,
        "status": "needs_more_info",
        "item_type": kind,
        "missing_fields": missing,
        "questions": [labels[field] for field in missing],
        "draft": draft,
        "message": "信息不足，尚未登记；请补充后再次提交并确认。",
    }


def validate_draft(draft: dict[str, Any]) -> None:
    if len(draft["description"]) > 1000:
        raise BusinessError("description_too_long", "描述不能超过 1000 字")
    sensitive_pattern = r"(?<!\d)(?:1\d{10}|\d{17}[\dXx])(?!\d)"
    if re.search(sensitive_pattern, draft["description"]):
        raise BusinessError("sensitive_data_rejected", "描述中疑似含手机号或身份证号，请删除敏感信息")
    parse_datetime(draft["event_time"])
    campus_names = set(load_campus_knowledge()["campus_names"].values())
    if draft["location"]["campus"] not in campus_names:
        raise BusinessError(
            "invalid_campus",
            f"校区必须是{'或'.join(sorted(campus_names))}（支持别名：粤海/后海、丽湖/西丽）",
        )


def normalize_features(features: Any, public_text: str = "") -> list[dict[str, str]]:
    """校验并规范隐藏验证特征；同时执行开放式提问与防泄露策略。

    public_text 用于检查答案是否已出现在公开描述或图片说明中。
    """
    if features in (None, []):
        return []
    max_items = 5
    try:
        from .security_policy import claim_rules, validate_feature
    except ImportError:  # pragma: no cover - 脚本直跑场景
        from security_policy import claim_rules, validate_feature
    max_items = int(claim_rules().get("max_questions", max_items))
    if not isinstance(features, list) or len(features) > max_items:
        raise BusinessError("invalid_verification", f"verification_features 必须是最多 {max_items} 项的数组")
    normalized = []
    for feature in features:
        if not isinstance(feature, dict):
            raise BusinessError("invalid_verification", "每个验证特征必须包含 question 和 answer")
        question = str(feature.get("question", "")).strip()
        answer = str(feature.get("answer", "")).strip()
        validate_feature(question, answer, public_text)
        normalized.append({"question": question, "answer": answer})
    return normalized


def feature_policy_warnings(features: list[dict[str, str]], public_text: str = "") -> list[str]:
    """返回不阻断写入的策略告警，例如答案过短。"""
    try:
        from .security_policy import validate_feature
    except ImportError:  # pragma: no cover - 脚本直跑场景
        from security_policy import validate_feature
    warnings: list[str] = []
    for feature in features:
        for warning in validate_feature(feature.get("question"), feature.get("answer"), public_text):
            if warning not in warnings:
                warnings.append(warning)
    return warnings


def validate_image(image_path: Any) -> str:
    if not image_path:
        return ""
    path = project_path(str(image_path))
    try:
        path.relative_to(IMAGES_DIR)
    except ValueError as exc:
        raise BusinessError("invalid_image_location", "图片必须预先放入项目 images/ 目录") from exc
    if path.suffix.casefold() not in {".jpg", ".jpeg", ".png", ".webp"}:
        raise BusinessError("invalid_image_type", "仅支持 jpg、jpeg、png、webp 图片")
    if not path.is_file() or path.stat().st_size > 10 * 1024 * 1024:
        raise BusinessError("invalid_image", "图片不存在或超过 10 MiB")
    try:
        from PIL import Image, UnidentifiedImageError

        with Image.open(path) as probe:
            probe.verify()
    except (UnidentifiedImageError, OSError, ValueError) as exc:
        raise BusinessError("invalid_image", "图片无法解码或已损坏，请更换有效图片") from exc
    return path.relative_to(BASE_DIR).as_posix()


def public_item(record: dict[str, Any]) -> dict[str, Any]:
    fields = (
        "id", "type", "status", "category", "subcategory", "color", "brand",
        "description", "location", "event_time", "created_at", "image_path", "data_label",
    )
    return {field: copy.deepcopy(record[field]) for field in fields if field in record}


def get_record(item_type: str, item_id: str, data_mode: str) -> dict[str, Any]:
    if item_type not in {"lost", "found"}:
        raise BusinessError("invalid_item_type", "item_type 必须是 lost 或 found")
    filename = "lost_items.json" if item_type == "lost" else "found_items.json"
    item_id = normalize_item_id(item_id)
    records = ensure_list(load_json(data_path(filename, data_mode), []), filename)
    for record in records:
        if record.get("id") == item_id:
            return record
    raise BusinessError("item_not_found", f"未找到物品：{item_id}")


def save_registration(
    kind: str,
    draft: dict[str, Any],
    features: list[dict[str, str]],
    image_path: str,
    data_mode: str,
    contact_alias: str = "",
) -> dict[str, Any]:
    """在固定顺序的双文件锁内登记，失败时尽量回滚已写入的一方。"""
    filename = "lost_items.json" if kind == "lost" else "found_items.json"
    records_path = data_path(filename, data_mode)
    private_path = data_path("private/verification.json", data_mode)
    alias = contact_alias.strip() or "未提供（由人工线下联络）"
    if re.search(r"\d{7,}", alias):
        raise BusinessError("sensitive_data_rejected", "contact_alias 不能包含疑似电话或证件号码")
    with file_lock(records_path):
        with file_lock(private_path):
            records = ensure_list(_read_unlocked(records_path, []), filename)
            private = ensure_dict(_read_unlocked(private_path, {}), "verification.json")
            item_id = next_id(records, "L" if kind == "lost" else "F")
            timestamp = now_iso()
            record = {
                "id": item_id,
                "type": kind,
                "status": "open",
                **copy.deepcopy(draft),
                "image_path": image_path,
                "contact_alias": alias,
                "data_label": DATA_LABEL if data_mode == "test" else "正式登记数据",
                "created_at": timestamp,
                "updated_at": timestamp,
            }
            old_records = copy.deepcopy(records)
            records.append(record)
            try:
                _atomic_write_unlocked(records_path, records)
                if features:
                    private[item_id] = {
                        "features": copy.deepcopy(features),
                        "created_at": timestamp,
                        "data_label": DATA_LABEL if data_mode == "test" else "正式登记数据",
                    }
                    _atomic_write_unlocked(private_path, private)
            except Exception:
                _atomic_write_unlocked(records_path, old_records)
                raise
            return {"item": public_item(record), "verification_feature_count": len(features)}


def text_tokens(text: str) -> set[str]:
    normalized = normalize_text(text)
    if not normalized:
        return set()
    latin = set(re.findall(r"[a-z0-9]+", normalized))
    chinese = re.sub(r"[a-z0-9]", "", normalized)
    bigrams = {chinese[index:index + 2] for index in range(max(0, len(chinese) - 1))}
    if len(chinese) == 1:
        bigrams.add(chinese)
    return latin | bigrams


def text_similarity(first: Any, second: Any) -> float:
    left, right = str(first or ""), str(second or "")
    if not left or not right:
        return 0.0
    left_tokens, right_tokens = text_tokens(left), text_tokens(right)
    union = left_tokens | right_tokens
    jaccard = len(left_tokens & right_tokens) / len(union) if union else 0.0
    sequence = SequenceMatcher(None, normalize_text(left), normalize_text(right)).ratio()
    return 0.6 * jaccard + 0.4 * sequence


# ---------------------------------------------------------------------------
# 校园知识库加载（类别同义词、地点层级别名、楼层标准化）
# ---------------------------------------------------------------------------

_knowledge_cache: dict[str, Any] = {}
_CN_DIGITS = {"一": 1, "二": 2, "三": 3, "四": 4, "五": 5, "六": 6, "七": 7, "八": 8, "九": 9}


def _chinese_number(text: str) -> int | None:
    if not text:
        return None
    if "十" in text:
        parts = text.split("十")
        if len(parts) != 2:
            return None
        if parts[0] and parts[0] not in _CN_DIGITS:
            return None
        if parts[1] and parts[1] not in _CN_DIGITS:
            return None
        tens = _CN_DIGITS.get(parts[0], 1) if parts[0] else 1
        ones = _CN_DIGITS.get(parts[1], 0) if parts[1] else 0
        return tens * 10 + ones
    if len(text) == 1 and text in _CN_DIGITS:
        return _CN_DIGITS[text]
    return None


def normalize_floor(value: Any) -> str:
    """楼层标准化：3楼/三楼/3层/F3/B1/负一层 → 3/3/3/3/-1/-1。"""
    text = unicodedata.normalize("NFKC", str(value or "")).strip().casefold().replace(" ", "")
    if not text:
        return ""
    match = re.fullmatch(r"(负|[bm])?(\d{1,3}|[一二三四五六七八九十]{1,3})(楼|层|f)?", text)
    if not match:
        prefix_match = re.fullmatch(r"f(\d{1,3})(楼|层)?", text)
        if prefix_match:
            return prefix_match.group(1)
        return normalize_text(text)
    prefix, number, _suffix = match.groups()
    if number.isdigit():
        value_num = int(number)
    else:
        value_num = _chinese_number(number)
        if value_num is None:
            return normalize_text(text)
    if prefix in ("负", "b"):
        value_num = -value_num
    return str(value_num)


def load_category_knowledge() -> dict:
    """类别及同义词知识库，派生别名映射（含旧版类目名兼容）。"""
    cached = _knowledge_cache.get("item_categories")
    if cached is None:
        data = load_json(BASE_DIR / "knowledge" / "item_categories.json", {})
        sub_aliases: dict[str, tuple[str, str]] = {}
        category_aliases: dict[str, str] = {}
        for group in data.get("categories", []):
            category = str(group.get("name", "")).strip()
            if category:
                category_aliases.setdefault(normalize_text(category), category)
            for keyword in group.get("keywords", []):
                category_aliases.setdefault(normalize_text(keyword), category)
            for item in group.get("items", []):
                subcategory = str(item.get("name", "")).strip()
                for keyword in [subcategory, *item.get("keywords", [])]:
                    normalized = normalize_text(keyword)
                    if normalized and normalized not in sub_aliases:
                        sub_aliases[normalized] = (category, subcategory)
        cached = {
            "categories": data.get("categories", []),
            "sub_aliases": sub_aliases,
            "category_aliases": category_aliases,
        }
        _knowledge_cache["item_categories"] = cached
    return cached


def load_campus_knowledge() -> dict:
    """地点知识库（校区-区域-建筑-楼层层级），派生校区/区域/建筑别名映射。"""
    cached = _knowledge_cache.get("campus_locations")
    if cached is None:
        data = load_json(BASE_DIR / "knowledge" / "campus_locations.json", {})
        campus_names: dict[str, str] = {}
        campus_aliases: dict[str, str] = {}
        campus_buildings: dict[str, dict[str, str]] = {}
        campus_zones: dict[str, dict[str, str]] = {}
        building_aliases: dict[str, str] = {}
        for entry in data.get("campuses", []):
            campus = str(entry.get("name", "")).strip()
            if not campus:
                continue
            campus_names[normalize_text(campus)] = campus
            campus_aliases.setdefault(normalize_text(campus), campus)
            for label in [str(entry.get("short_name") or ""), *entry.get("aliases", [])]:
                if label:
                    campus_aliases.setdefault(normalize_text(label), campus)
            buildings: dict[str, str] = {}
            zones: dict[str, str] = {}
            for zone_entry in entry.get("zones", []):
                zone_name = str(zone_entry.get("name", "")).strip()
                if zone_name:
                    zones.setdefault(normalize_text(zone_name), zone_name)
                    for zone_alias in zone_entry.get("aliases", []):
                        if zone_alias:
                            zones.setdefault(normalize_text(zone_alias), zone_name)
                for building in zone_entry.get("buildings", []):
                    building_name = str(building.get("name", "")).strip()
                    if not building_name:
                        continue
                    for label in [building_name, *building.get("aliases", [])]:
                        if label:
                            buildings.setdefault(normalize_text(label), building_name)
                            building_aliases.setdefault(normalize_text(label), building_name)
            campus_buildings[normalize_text(campus)] = buildings
            campus_zones[normalize_text(campus)] = zones
        cached = {
            "campuses": data.get("campuses", []),
            "campus_names": campus_names,
            "campus_aliases": campus_aliases,
            "campus_buildings": campus_buildings,
            "campus_zones": campus_zones,
            "building_aliases": building_aliases,
        }
        _knowledge_cache["campus_locations"] = cached
    return cached


def resolve_place(name: Any, campus: Any = "") -> str:
    """把地点名称/别名解析为标准建筑名（校区已知时优先校区内解析）。"""
    knowledge = load_campus_knowledge()
    normalized = normalize_text(name)
    if campus:
        campus_map = knowledge["campus_buildings"].get(normalize_text(campus), {})
        if normalized in campus_map:
            return campus_map[normalized]
    return knowledge["building_aliases"].get(normalized, str(name or "").strip())


def resolve_campus(name: Any) -> str:
    """把校区名/别名解析为标准校区名。"""
    knowledge = load_campus_knowledge()
    return knowledge["campus_aliases"].get(normalize_text(name), str(name or "").strip())


def resolve_category_text(category: Any, subcategory: Any = "", description: Any = "") -> tuple[str, str]:
    """把类别/子类别文本归一为知识库标准名；缺失时从描述按最长关键词推断。"""
    knowledge = load_category_knowledge()
    sub_aliases = knowledge["sub_aliases"]
    resolved_category, resolved_subcategory = "", ""
    raw_sub = str(subcategory or "").strip()
    normalized_sub = normalize_text(raw_sub)
    if normalized_sub:
        if normalized_sub in sub_aliases:
            resolved_category, resolved_subcategory = sub_aliases[normalized_sub]
        else:
            # 包含式同义词匹配：如「苹果手机」包含关键词「手机」
            best_key, best_pair = "", None
            for key, pair in sub_aliases.items():
                if len(key) >= 2 and (key in normalized_sub or normalized_sub in key) and len(key) > len(best_key):
                    best_key, best_pair = key, pair
            if best_pair:
                resolved_category, resolved_subcategory = best_pair
            else:
                resolved_subcategory = raw_sub
    if not resolved_category:
        raw_cat = str(category or "").strip()
        normalized_cat = normalize_text(raw_cat)
        if normalized_cat in knowledge["category_aliases"]:
            resolved_category = knowledge["category_aliases"][normalized_cat]
        elif raw_cat:
            resolved_category = raw_cat
    if not resolved_subcategory:
        description_norm = normalize_text(description or "")
        if description_norm:
            best_key, best_pair = "", None
            for key, pair in sub_aliases.items():
                if len(key) >= 2 and key in description_norm and len(key) > len(best_key):
                    best_key, best_pair = key, pair
            if best_pair:
                resolved_category, resolved_subcategory = best_pair
    if resolved_subcategory and not resolved_category:
        pair = sub_aliases.get(normalize_text(resolved_subcategory))
        if pair:
            resolved_category = pair[0]
    return resolved_category, resolved_subcategory


def run_cli(handler: Callable[[dict[str, Any]], dict[str, Any]]) -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--input", help="JSON 参数字符串")
    parser.add_argument("--input-file", help="项目内的 UTF-8 JSON 参数文件")
    args = parser.parse_args()
    try:
        if args.input and args.input_file:
            raise BusinessError("ambiguous_input", "--input 与 --input-file 只能使用一个")
        if args.input_file:
            input_path = project_path(args.input_file)
            raw = input_path.read_text(encoding="utf-8")
        elif args.input is not None:
            raw = args.input
        elif not sys.stdin.isatty():
            raw = sys.stdin.read()
        else:
            raw = "{}"
        payload = json.loads(raw or "{}")
        if not isinstance(payload, dict):
            raise BusinessError("invalid_input", "输入参数必须是 JSON 对象")
        result = handler(payload)
        exit_code = 0
    except BusinessError as exc:
        result = {"success": False, "error": {"code": exc.code, "message": exc.message}}
        exit_code = 1
    except json.JSONDecodeError as exc:
        result = {"success": False, "error": {"code": "invalid_json", "message": f"输入 JSON 无效：{exc.msg}"}}
        exit_code = 1
    except Exception as exc:
        result = {"success": False, "error": {"code": "internal_error", "message": f"{type(exc).__name__}: {exc}"}}
        exit_code = 1
    print(json.dumps(result, ensure_ascii=False, indent=2))
    raise SystemExit(exit_code)
