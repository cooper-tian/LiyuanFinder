"""数据分析与算法实验路由。"""
from __future__ import annotations

import json
from fastapi import APIRouter, Depends

from analyze_items import analyze_items

from ..config import BASE_DIR, get_data_mode
from ..deps import require_auth

router = APIRouter(prefix="/analytics", tags=["analytics"], dependencies=[Depends(require_auth)])


@router.get("/overview")
def analytics_overview() -> dict:
    stats_path = BASE_DIR / "reports" / "web_analysis.json"
    if not stats_path.is_file():
        return {"exists": False, "stats": None}
    stats = json.loads(stats_path.read_text(encoding="utf-8"))
    return {"exists": True, "stats": stats}


@router.post("/refresh")
def analytics_refresh() -> dict:
    analyze_items({"data_mode": get_data_mode(), "output_name": "web_analysis.png"})
    stats_path = BASE_DIR / "reports" / "web_analysis.json"
    stats = json.loads(stats_path.read_text(encoding="utf-8")) if stats_path.is_file() else None
    return {"exists": bool(stats), "stats": stats}


@router.get("/experiments")
def analytics_experiments() -> dict:
    exp_path = BASE_DIR / "reports" / "experiment_results.json"
    if not exp_path.is_file():
        return {"exists": False, "data": None}
    data = json.loads(exp_path.read_text(encoding="utf-8"))
    return {"exists": True, "data": data}
