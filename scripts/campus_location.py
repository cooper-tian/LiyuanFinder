"""校园空间距离智能匹配：地点归一化、最短路径与空间相似度。

设计要点：
1. 地点名称归一化：去前缀/通名后缀、别名表精确匹配、包含式最长匹配；同一简称在
   两个校区可能指不同建筑，因此未给校区时如命中多栋建筑返回 ambiguous，不猜测。
2. 距离来自 knowledge/campus_graph.json 的加权无向图，用 Dijkstra 求最短路径。
   图中仅有极少数边的距离经公开地图路径核实，其余为估算值，逐边标注
   distance_verified，查询结果返回 verified_ratio 与 estimated，不得把估算值当实测。
3. 地点相似度 spatial = exp(-distance / lambda)，默认 lambda=300m。
4. 不同校区、未知地点、图中无该节点、两点不连通分别返回结构化状态，
   由调用方（match_items）回退到原有校区-区域-建筑-楼层层级规则。
5. 不编造坐标，不编造距离；缺少数据时明确说不可用。
"""
from __future__ import annotations

import heapq
import math
from pathlib import Path
from typing import Any

try:
    from .common import (
        BASE_DIR, BusinessError, load_campus_knowledge, load_json,
        normalize_text, project_path, resolve_campus, run_cli,
    )
except ImportError:
    from common import (
        BASE_DIR, BusinessError, load_campus_knowledge, load_json,
        normalize_text, project_path, resolve_campus, run_cli,
    )

DEFAULT_GRAPH_FILE = "knowledge/campus_graph.json"
DEFAULT_LAMBDA_M = 300.0
MIN_LAMBDA_M = 50.0
MAX_LAMBDA_M = 5000.0
# 去掉这些前缀后再匹配建筑名
CAMPUS_PREFIXES = (
    "深圳大学", "深大", "荔园",
    "粤海校区", "丽湖校区", "后海校区", "西丽校区",
    "粤海", "丽湖", "后海", "西丽",
)
# 通名后缀：去掉后再尝试一次匹配（「图书馆北馆」→「图书馆北」仍可由包含式匹配救回）
GENERIC_SUFFIXES = ("大楼", "楼", "馆", "餐厅", "食堂", "广场", "运动场", "体育场", "体育馆")
# 通用指称：只表示“某一类地点”，不能解析到具体建筑，避免「食堂」被估成某一家餐厅
GENERIC_TERMS = {"食堂", "餐厅", "饭堂", "图书馆", "教学楼", "宿舍", "宿舍区", "体育场", "体育馆", "运动场", "广场"}
MIN_CONTAINMENT_RATIO = 0.6
MAX_PREFIX_PASSES = 3

_graph_cache: dict[str, dict] = {}
_alias_cache: dict[str, dict] = {}


class CampusLocationError(BusinessError):
    """带错误码的地点异常，便于 CLI 统一输出。"""

    def __init__(self, code: str, message: str):
        super().__init__(code, message)
        self.code = code
        self.message = message


# ---------------------------------------------------------------------------
# 归一化与解析
# ---------------------------------------------------------------------------


def normalize_place_name(value: Any) -> str:
    """基础归一化：全角转半角、去空白标点、小写，并反复剥离校区/校名前缀。"""
    text = normalize_text(value)
    if not text:
        return ""
    for _ in range(MAX_PREFIX_PASSES):
        stripped = False
        for prefix in CAMPUS_PREFIXES:
            if text.startswith(prefix) and len(text) > len(prefix):
                text = text[len(prefix):]
                stripped = True
                break
        if not stripped:
            break
    return text


def _strip_suffix(text: str) -> str:
    for suffix in GENERIC_SUFFIXES:
        if text.endswith(suffix) and len(text) > len(suffix):
            return text[: -len(suffix)]
    return text


def _graph_path(graph_file: str | None) -> Path:
    raw = graph_file or DEFAULT_GRAPH_FILE
    path = project_path(raw)
    if not path.is_file():
        raise CampusLocationError("graph_not_found", f"找不到校园空间图：{raw}")
    return path


def load_graph(graph_file: str | None = None) -> dict:
    """加载并索引校园图（按文件路径缓存）。"""
    path = _graph_path(graph_file)
    key = str(path.resolve())
    cached = _graph_cache.get(key)
    if cached is not None:
        return cached
    data = load_json(path, {})
    nodes: dict[str, dict] = {}
    adjacency: dict[str, list[tuple[str, float, bool]]] = {}
    campuses: dict[str, set[str]] = {}
    for node in data.get("nodes", []):
        name = str(node.get("name") or "").strip()
        if not name:
            continue
        nodes[name] = node
        adjacency.setdefault(name, [])
        campuses.setdefault(str(node.get("campus") or ""), set()).add(name)
    for edge in data.get("edges", []):
        a, b = str(edge.get("a") or "").strip(), str(edge.get("b") or "").strip()
        if a not in nodes or b not in nodes:
            raise CampusLocationError("graph_invalid", f"边引用了不存在的节点：{a} — {b}")
        try:
            distance = float(edge.get("distance_m"))
        except (TypeError, ValueError):
            raise CampusLocationError("graph_invalid", f"边 {a}—{b} 的距离不是数值") from None
        if distance <= 0:
            raise CampusLocationError("graph_invalid", f"边 {a}—{b} 的距离必须为正数")
        verified = edge.get("distance_verified") is True
        adjacency[a].append((b, distance, verified))
        adjacency[b].append((a, distance, verified))
    for name in adjacency:
        adjacency[name].sort(key=lambda item: item[0])
    cached = {
        "path": path,
        "raw": data,
        "nodes": nodes,
        "adjacency": adjacency,
        "campuses": campuses,
        "lambda_default": float(data.get("lambda_default") or DEFAULT_LAMBDA_M),
        "is_simulated": data.get("graph_kind") == "simulated",
        "require_verified": data.get("require_verified_distance_default") is True,
        "simulation_notice": str(data.get("simulation_notice") or ""),
        "verified_edge_count": int(data.get("verified_edge_count") or 0),
        "edge_count": int(data.get("edge_count") or len(data.get("edges", []))),
    }
    _graph_cache[key] = cached
    return cached


def _alias_index(graph_file: str | None = None) -> dict[str, dict[str, set[str]]]:
    """校区 → 归一化别名 → 图中节点名集合。别名合并 campus_locations.json。"""
    key = str(_graph_path(graph_file).resolve())
    cached = _alias_cache.get(key)
    if cached is not None:
        return cached
    graph = load_graph(graph_file)
    knowledge = load_campus_knowledge()
    index: dict[str, dict[str, set[str]]] = {}
    for name, node in graph["nodes"].items():
        campus = str(node.get("campus") or "")
        bucket = index.setdefault(campus, {})
        labels = [name, *[str(alias) for alias in node.get("aliases", []) if alias]]
        building = knowledge["campus_buildings"].get(normalize_text(campus), {})
        for alias, target in building.items():
            if target == name:
                labels.append(alias)
        for label in labels:
            normalized = normalize_place_name(label)
            if normalized:
                bucket.setdefault(normalized, set()).add(name)
    _alias_cache[key] = index
    return index


def _match_in_bucket(bucket: dict[str, set[str]], normalized: str) -> tuple[str, Any]:
    """在单个校区的别名表内匹配。返回 (matched/ambiguous/none, node 或候选集合)。"""
    probes = [normalized]
    stripped = _strip_suffix(normalized)
    if stripped and stripped != normalized:
        probes.append(stripped)
    for probe in probes:
        targets = bucket.get(probe)
        if targets and len(targets) == 1:
            return "matched", next(iter(targets))
        if targets and len(targets) > 1:
            return "ambiguous", set(targets)
    # 包含式匹配：通用指称不参与（「食堂」不得解析成某一餐厅），且长短比需达到阈值
    if normalized in GENERIC_TERMS:
        return "none", None
    best: set[str] = set()
    best_len = 0
    for probe in probes:
        for alias, targets in bucket.items():
            if len(alias) < 2:
                continue
            if alias in probe or probe in alias:
                shorter, longer = sorted((len(alias), len(probe)))
                if longer and shorter / longer < MIN_CONTAINMENT_RATIO:
                    continue
                if len(alias) > best_len:
                    best, best_len = set(targets), len(alias)
                elif len(alias) == best_len:
                    best |= targets
    if len(best) == 1:
        return "matched", next(iter(best))
    if len(best) > 1:
        return "ambiguous", best
    return "none", None


def resolve_node(name: Any, campus: Any = "", graph_file: str | None = None) -> dict:
    """把地点名称解析为图中节点。

    status: matched / unknown / ambiguous
    """
    graph = load_graph(graph_file)
    index = _alias_index(graph_file)
    raw = str(name or "").strip()
    normalized = normalize_place_name(raw)
    if not normalized:
        return {"status": "unknown", "input": raw, "normalized": "", "campus": "", "node": None,
                "reason": "地点为空，无法解析"}
    campus_name = resolve_campus(campus) if campus else ""
    if campus and campus_name not in index:
        return {"status": "unknown", "input": raw, "normalized": normalized, "campus": str(campus),
                "node": None, "reason": f"未知校区「{campus}」，空间图只覆盖：{'、'.join(sorted(index))}"}
    targets = [campus_name] if campus_name else sorted(index)
    hits: dict[str, str] = {}
    ambiguous: dict[str, set[str]] = {}
    for candidate in targets:
        verdict, value = _match_in_bucket(index.get(candidate, {}), normalized)
        if verdict == "matched":
            hits[value] = candidate
        elif verdict == "ambiguous":
            ambiguous[candidate] = set(value)
    if len(hits) == 1:
        node, found_campus = next(iter(hits.items()))
        return {"status": "matched", "input": raw, "normalized": normalized, "campus": found_campus,
                "node": node, "reason": f"解析为{found_campus}·{node}"}
    if len(hits) > 1:
        return {"status": "ambiguous", "input": raw, "normalized": normalized, "campus": "",
                "node": None, "candidates": [f"{value}·{node}" for node, value in sorted(hits.items())],
                "reason": f"「{raw}」在两个校区都有同名建筑（{'、'.join(item[1] + '·' + item[0] for item in sorted(hits.items()))}），必须先确认校区"}
    if ambiguous:
        candidate, nodes = next(iter(ambiguous.items()))
        return {"status": "ambiguous", "input": raw, "normalized": normalized, "campus": candidate,
                "node": None, "candidates": sorted(nodes),
                "reason": f"「{raw}」在{candidate}同时匹配多栋建筑：{'、'.join(sorted(nodes))}"}
    # 知识库中存在但空间图未覆盖
    knowledge = load_campus_knowledge()
    lookup = [campus_name] if campus_name else list(index)
    for candidate in lookup:
        building = knowledge["campus_buildings"].get(normalize_text(candidate), {})
        for probe in (normalized, _strip_suffix(normalized)):
            if probe in building:
                node = building[probe]
                return {"status": "unknown", "input": raw, "normalized": normalized, "campus": candidate,
                        "node": node, "reason": f"知识库有「{node}」，但空间图未覆盖该地点，无法计算距离"}
    return {"status": "unknown", "input": raw, "normalized": normalized, "campus": campus_name, "node": None,
            "reason": f"「{raw}」不是{'、'.join(targets)}的已知建筑，不做距离推断"}


# ---------------------------------------------------------------------------
# 最短路径
# ---------------------------------------------------------------------------


def _dijkstra(graph: dict, start: str, goal: str) -> tuple[float | None, list[str]]:
    """返回 (最短距离, 路径)；不连通返回 (None, [])。"""
    if start == goal:
        return 0.0, [start]
    distances = {start: 0.0}
    previous: dict[str, str] = {}
    heap: list[tuple[float, str]] = [(0.0, start)]
    visited: set[str] = set()
    while heap:
        current_distance, current = heapq.heappop(heap)
        if current in visited:
            continue
        visited.add(current)
        if current == goal:
            break
        for neighbor, weight, _verified in graph["adjacency"].get(current, []):
            if neighbor in visited:
                continue
            candidate = current_distance + weight
            if candidate < distances.get(neighbor, math.inf) - 1e-9:
                distances[neighbor] = candidate
                previous[neighbor] = current
                heapq.heappush(heap, (candidate, neighbor))
    if goal not in distances:
        return None, []
    path = [goal]
    while path[-1] != start:
        path.append(previous[path[-1]])
    path.reverse()
    return distances[goal], path


def _path_detail(graph: dict, start: str, goal: str) -> dict:
    """基于已解析节点计算路径详情；处理跨校区与不连通。"""
    campus_left = str(graph["nodes"][start].get("campus") or "")
    campus_right = str(graph["nodes"][goal].get("campus") or "")
    if campus_left != campus_right:
        return {"status": "cross_campus", "available": False, "distance_m": None, "similarity": 0.0,
                "path": None, "edges": [], "verified_ratio": None, "estimated": None,
                "from_node": start, "to_node": goal, "campus": "",
                "reason": f"跨校区：{campus_left}·{start} 与 {campus_right}·{goal} 分属不同校区，图中不连通，地点相似度记 0"}
    if start == goal:
        return {"status": "ok", "available": True, "distance_m": 0.0, "path": [start], "edges": [],
                "verified_ratio": 1.0, "estimated": False, "estimate_conflict": False,
                "verified_edge_count": 0, "estimated_edge_count": 0,
                "from_node": start, "to_node": goal, "campus": campus_left,
                "reason": f"同一地点：{start}（距离 0m，空间相似度 1）"}
    distance, path = _dijkstra(graph, start, goal)
    # 已核实的直达边优先：估算边可能把真实路线「绕近」，此时以核实距离为准并标注冲突
    conflict = False
    for neighbor, weight, is_verified in graph["adjacency"].get(start, []):
        if neighbor == goal and is_verified:
            if distance is None or distance < weight - 1e-9:
                conflict = distance is not None and distance < weight - 1e-9
            distance, path = weight, [start, goal]
            break
    if distance is None:
        return {"status": "unreachable", "available": False, "distance_m": None, "similarity": None,
                "path": None, "edges": [], "verified_ratio": None, "estimated": None,
                "from_node": start, "to_node": goal, "campus": campus_left,
                "reason": f"{start} 与 {goal} 之间不存在通路（图中不连通），不做距离推断"}
    edge_detail, verified, estimated = [], 0, 0
    for a, b in zip(path, path[1:]):
        for neighbor, weight, is_verified in graph["adjacency"][a]:
            if neighbor == b:
                edge_detail.append({"a": a, "b": b, "distance_m": weight, "distance_verified": is_verified})
                verified += int(is_verified)
                estimated += int(not is_verified)
                break
    total = round(distance, 1)
    verified_ratio = round(verified / len(edge_detail), 4) if edge_detail else 1.0
    reason = f"{start} → {goal} 最短路径 {total:g}m（{len(edge_detail)} 段，其中 {verified} 段距离经公开资料核实）"
    if conflict:
        reason += "；存在更短的估算路径，但该区间有经核实的距离，按核实值计"
    return {
        "status": "ok", "available": True, "distance_m": total, "path": path, "edges": edge_detail,
        "verified_ratio": verified_ratio, "estimated": estimated > 0, "estimate_conflict": conflict,
        "verified_edge_count": verified, "estimated_edge_count": estimated,
        "from_node": start, "to_node": goal, "campus": campus_left,
        "reason": reason,
    }


def shortest_path(from_name: Any, to_name: Any, campus: Any = "", graph_file: str | None = None) -> dict:
    """Dijkstra 求最短路径（两端点同属一个校区）。返回结构化结果，不抛异常。"""
    left = resolve_node(from_name, campus, graph_file)
    right = resolve_node(to_name, campus, graph_file)
    base = {"from": left["input"], "to": right["input"],
            "from_node": left.get("node"), "to_node": right.get("node")}
    graph = load_graph(graph_file)
    if left["status"] != "matched":
        return {**base, "status": left["status"], "available": False, "distance_m": None,
                "similarity": None, "reason": left["reason"]}
    if right["status"] != "matched":
        return {**base, "status": right["status"], "available": False, "distance_m": None,
                "similarity": None, "reason": right["reason"]}
    return {**base, **_path_detail(graph, left["node"], right["node"])}


def spatial_similarity(distance_m: float | None, lambda_m: float | None = None,
                       graph_file: str | None = None) -> float | None:
    """spatial = exp(-distance / lambda)。距离不可用时返回 None，不按 0 处理。"""
    if distance_m is None:
        return None
    lam = float(lambda_m if lambda_m is not None else load_graph(graph_file)["lambda_default"])
    if lam <= 0:
        raise CampusLocationError("invalid_lambda", "lambda 必须为正数")
    return round(math.exp(-max(0.0, float(distance_m)) / lam), 4)


def location_similarity(place_a: Any, place_b: Any, campus_a: Any = "", campus_b: Any = "",
                        lambda_m: float | None = None, graph_file: str | None = None,
                        require_verified: bool | None = None) -> dict:
    """地点空间相似度：供 match_items 调用。不可用时 similarity=None，由调用方回退。

    require_verified=True 时只采信经公开资料核实的距离；路径中含估算边则返回
    available=False（status=unverified_distance），由调用方回退层级规则。
    """
    graph = load_graph(graph_file)
    lam = float(lambda_m if lambda_m is not None else graph["lambda_default"])
    if lam < MIN_LAMBDA_M or lam > MAX_LAMBDA_M:
        raise CampusLocationError("invalid_lambda", f"lambda 需在 {MIN_LAMBDA_M:g}–{MAX_LAMBDA_M:g} 米之间")
    left = resolve_node(place_a, campus_a or campus_b, graph_file)
    right = resolve_node(place_b, campus_b or campus_a, graph_file)
    result = {
        "available": False, "status": left["status"] if left["status"] != "matched" else right["status"],
        "similarity": None, "distance_m": None, "path": None, "lambda_m": lam,
        "same_node": False, "verified_ratio": None, "estimated": None,
        "reason": left["reason"] if left["status"] != "matched" else right["reason"],
        "from_node": left.get("node"), "to_node": right.get("node"),
    }
    if left["status"] != "matched" or right["status"] != "matched":
        return result
    detail = _path_detail(graph, left["node"], right["node"])
    result.update({key: detail[key] for key in
                   ("status", "available", "distance_m", "path", "verified_ratio", "estimated", "reason")})
    result["same_node"] = left["node"] == right["node"]
    result["from_node"], result["to_node"] = left["node"], right["node"]
    strict = graph["require_verified"] if require_verified is None else bool(require_verified)
    if detail["available"] and strict and (detail.get("verified_ratio") or 0) < 1.0:
        result.update({"status": "unverified_distance", "available": False, "distance_m": detail["distance_m"],
                       "verified_ratio": detail.get("verified_ratio"), "estimated": True,
                       "reason": "该区间只存在估算距离，按「仅采信核实距离」配置回退地点层级规则"})
        return result
    if detail["status"] == "cross_campus":
        result["similarity"] = 0.0
    elif detail["available"]:
        result["similarity"] = spatial_similarity(detail["distance_m"], lam, graph_file)
    return result


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def _graph_summary(graph_file: str | None = None) -> dict:
    graph = load_graph(graph_file)
    try:
        display = str(graph["path"].relative_to(BASE_DIR)).replace("\\", "/")
    except ValueError:
        display = str(graph["path"])
    return {
        "graph_file": display,
        "graph_kind": graph["raw"].get("graph_kind"),
        "node_count": len(graph["nodes"]),
        "edge_count": graph["edge_count"],
        "verified_edge_count": graph["verified_edge_count"],
        "nodes_per_campus": {campus: len(names) for campus, names in graph["campuses"].items()},
        "lambda_default": graph["lambda_default"],
        "is_simulated": graph["is_simulated"],
        "simulation_notice": graph["simulation_notice"],
    }


def campus_location(payload: dict) -> dict:
    action = str(payload.get("action") or "path").strip()
    graph_file = payload.get("graph_file")
    if graph_file:
        graph_file = str(graph_file)
        if not project_path(graph_file).is_file():
            raise CampusLocationError("graph_not_found", f"找不到指定的空间图：{graph_file}")

    if action == "graph_info":
        return {"success": True, "status": "ok", **_graph_summary(graph_file)}

    if action == "resolve":
        resolved = resolve_node(payload.get("name"), payload.get("campus"), graph_file)
        return {"success": True, **resolved}

    if action == "normalize":
        names = payload.get("names")
        if not isinstance(names, list) or not names:
            raise CampusLocationError("invalid_input", "normalize 需要 names 数组")
        campus = payload.get("campus") or ""
        items = []
        for name in names:
            resolved = resolve_node(name, campus, graph_file)
            items.append({
                "input": resolved["input"], "normalized": resolved["normalized"],
                "status": resolved["status"], "node": resolved.get("node"),
                "campus": resolved.get("campus"), "reason": resolved["reason"],
            })
        matched = sum(1 for item in items if item["status"] == "matched")
        return {"success": True, "status": "completed", "total": len(items), "matched": matched, "items": items}

    if action == "path":
        lam = payload.get("lambda_m")
        result = shortest_path(payload.get("from"), payload.get("to"), payload.get("campus"), graph_file)
        if result["available"]:
            result["similarity"] = spatial_similarity(result["distance_m"], lam, graph_file)
            result["lambda_m"] = float(lam if lam is not None else load_graph(graph_file)["lambda_default"])
        return {"success": True, **result}

    if action == "similarity":
        result = location_similarity(
            payload.get("place_a"), payload.get("place_b"),
            payload.get("campus_a") or payload.get("campus") or "",
            payload.get("campus_b") or payload.get("campus") or "",
            payload.get("lambda_m"), graph_file,
            payload.get("require_verified_distance"),
        )
        return {"success": True, **result}

    if action == "batch_similarity":
        pairs = payload.get("pairs")
        if not isinstance(pairs, list) or not pairs:
            raise CampusLocationError("invalid_input", "batch_similarity 需要 pairs 数组")
        results = []
        for pair in pairs:
            if not isinstance(pair, dict):
                raise CampusLocationError("invalid_input", "pairs 的元素必须是对象")
            item = location_similarity(
                pair.get("place_a"), pair.get("place_b"),
                pair.get("campus_a") or pair.get("campus") or "",
                pair.get("campus_b") or pair.get("campus") or "",
                pair.get("lambda_m") or payload.get("lambda_m"), graph_file,
                pair.get("require_verified_distance") if pair.get("require_verified_distance") is not None
                else payload.get("require_verified_distance"),
            )
            item["label"] = pair.get("label") or f"{pair.get('place_a')}—{pair.get('place_b')}"
            results.append(item)
        return {"success": True, "status": "completed", "count": len(results), "results": results}

    raise CampusLocationError(
        "invalid_action",
        "action 只能是 graph_info、resolve、normalize、path、similarity 或 batch_similarity",
    )


if __name__ == "__main__":
    run_cli(campus_location)
