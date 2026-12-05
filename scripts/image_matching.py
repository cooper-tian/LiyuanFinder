"""CLIP 图片相似度：特征提取、缓存与余弦相似度。

设计要点：
1. 使用 openai/clip-vit-base-patch32 的图像编码器提取 512 维特征。
2. 模型惰性加载，单例复用；优先 CUDA，不可用时回退 CPU。
3. 内存 + 磁盘两级缓存，缓存键包含模型名、图片相对路径、mtime 与大小，
   图片变化后自动失效。
4. 图片缺失、图片损坏、模型不可用分别返回结构化状态，不把缺失图片当作
   相似度 0，也不生成随机向量。
5. 只读取项目目录内的图片，不向任何第三方服务上传图片。
"""
from __future__ import annotations

import hashlib
import json
import os
import threading
from pathlib import Path

try:
    from .common import BASE_DIR, BusinessError, project_path, run_cli
except ImportError:
    from common import BASE_DIR, BusinessError, project_path, run_cli

MODEL_NAME = "openai/clip-vit-base-patch32"
FEATURE_DIM = 512
MAX_IMAGE_BYTES = 20 * 1024 * 1024
ALLOWED_SUFFIXES = {".jpg", ".jpeg", ".png", ".webp", ".bmp"}
CACHE_DIR = BASE_DIR / ".cache" / "image_features"
MAX_CANDIDATES = 50

_lock = threading.RLock()
_model = None
_processor = None
_model_failed = False
_model_error = ""
_device = "cpu"
_device_note = ""
_memory_cache: dict[str, list[float]] = {}
_cache_stats = {"hits": 0, "misses": 0, "writes": 0}


class ImageMatchingError(BusinessError):
    """带错误码的图片匹配异常，便于 CLI 统一输出。"""

    def __init__(self, code: str, message: str):
        super().__init__(code, message)
        self.code = code
        self.message = message


# ---------------------------------------------------------------------------
# 依赖与模型
# ---------------------------------------------------------------------------


def backend_status() -> dict:
    """检查依赖是否可用；不加载模型权重。"""
    status = {
        "available": False,
        "model": MODEL_NAME,
        "feature_dim": FEATURE_DIM,
        "torch": None,
        "transformers": None,
        "pillow": None,
        "cuda_available": False,
        "device": "cpu",
        "cache_dir": CACHE_DIR.relative_to(BASE_DIR).as_posix(),
        "error": "",
    }
    try:
        import torch
        import transformers
        import PIL

        status["torch"] = torch.__version__
        status["transformers"] = transformers.__version__
        status["pillow"] = PIL.__version__
        status["cuda_available"] = bool(torch.cuda.is_available())
        status["device"] = "cuda" if status["cuda_available"] else "cpu"
        status["available"] = True
    except Exception as exc:  # noqa: BLE001 - 依赖缺失需转成状态
        status["error"] = f"{type(exc).__name__}: {exc}"
    return status


def _resolve_device(requested: str | None) -> tuple[str, str]:
    import torch

    requested = (requested or "auto").strip().lower()
    if requested not in {"auto", "cpu", "cuda"}:
        raise ImageMatchingError("invalid_device", "device 只能是 auto、cpu 或 cuda")
    if requested == "cpu":
        return "cpu", ""
    if torch.cuda.is_available():
        return "cuda", ""
    if requested == "cuda":
        return "cpu", "请求 CUDA 但当前环境不可用，已回退 CPU"
    return "cpu", ""


def _load_model(requested_device: str | None = None) -> tuple:
    """惰性加载 CLIP 模型；失败时记录错误并抛出。"""
    global _model, _processor, _model_failed, _model_error, _device, _device_note
    with _lock:
        if _model is not None and _processor is not None:
            return _model, _processor, _device
        if _model_failed:
            raise ImageMatchingError("model_load_failed", _model_error)
        try:
            import torch
            from transformers import CLIPModel, CLIPProcessor

            device, note = _resolve_device(requested_device)
            model = CLIPModel.from_pretrained(MODEL_NAME)
            processor = CLIPProcessor.from_pretrained(MODEL_NAME)
            model.to(device)
            model.eval()
            _model, _processor = model, processor
            _device, _device_note = device, note
            return _model, _processor, _device
        except ImageMatchingError:
            raise
        except Exception as exc:  # noqa: BLE001 - 模型下载/加载异常需转成业务错误
            _model_failed = True
            _model_error = f"CLIP 模型加载失败：{type(exc).__name__}: {exc}"
            raise ImageMatchingError("model_load_failed", _model_error) from exc


# ---------------------------------------------------------------------------
# 图片校验与预处理
# ---------------------------------------------------------------------------


def _resolve_image(image_path) -> Path:
    raw = str(image_path or "").strip()
    if not raw:
        raise ImageMatchingError("image_missing", "未提供图片路径")
    try:
        path = project_path(raw)
    except BusinessError as exc:
        raise ImageMatchingError("invalid_image_path", exc.message) from exc
    if path.suffix.casefold() not in ALLOWED_SUFFIXES:
        raise ImageMatchingError("invalid_image_type", f"不支持的图片格式：{path.suffix}")
    if not path.is_file():
        raise ImageMatchingError("image_missing", f"图片不存在：{raw}")
    if path.stat().st_size > MAX_IMAGE_BYTES:
        raise ImageMatchingError("invalid_image", "图片超过 20 MiB")
    return path


def _open_image(path: Path):
    from PIL import Image, ImageOps, UnidentifiedImageError

    try:
        with Image.open(path) as probe:
            probe.verify()
        with Image.open(path) as image:
            image = ImageOps.exif_transpose(image)
            return image.convert("RGB")
    except (UnidentifiedImageError, OSError, ValueError) as exc:
        raise ImageMatchingError("invalid_image", f"图片无法解码：{path.name}") from exc


def _cache_key(path: Path, stat) -> str:
    payload = f"{MODEL_NAME}|{path.relative_to(BASE_DIR).as_posix()}|{stat.st_mtime_ns}|{stat.st_size}"
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:32]


def _cache_file(key: str) -> Path:
    return CACHE_DIR / f"{key}.json"


def _read_cache(key: str, stat) -> list[float] | None:
    if key in _memory_cache:
        _cache_stats["hits"] += 1
        return _memory_cache[key]
    path = _cache_file(key)
    if not path.is_file():
        _cache_stats["misses"] += 1
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        vector = data.get("vector")
        valid = (
            isinstance(vector, list)
            and len(vector) == FEATURE_DIM
            and data.get("model") == MODEL_NAME
            and data.get("mtime_ns") == stat.st_mtime_ns
            and data.get("size") == stat.st_size
        )
        if not valid:
            _cache_stats["misses"] += 1
            return None
        values = [float(value) for value in vector]
    except (OSError, ValueError, TypeError):
        _cache_stats["misses"] += 1
        return None
    _memory_cache[key] = values
    _cache_stats["hits"] += 1
    return values


def _write_cache(key: str, stat, vector: list[float]) -> None:
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    payload = {
        "model": MODEL_NAME,
        "mtime_ns": stat.st_mtime_ns,
        "size": stat.st_size,
        "dim": FEATURE_DIM,
        "vector": [round(value, 7) for value in vector],
    }
    path = _cache_file(key)
    descriptor, temporary = None, None
    try:
        import tempfile

        descriptor, temporary = tempfile.mkstemp(suffix=".json", dir=path.parent)
        os.close(descriptor)
        Path(temporary).write_text(json.dumps(payload), encoding="utf-8")
        os.replace(temporary, path)
        _cache_stats["writes"] += 1
    except OSError:
        if temporary and os.path.exists(temporary):
            os.unlink(temporary)
    _memory_cache[key] = [float(value) for value in vector]


# ---------------------------------------------------------------------------
# 特征提取与相似度
# ---------------------------------------------------------------------------


def embed_image(image_path, use_cache: bool = True, device: str | None = None) -> dict:
    """返回单张图片的归一化特征向量与状态。"""
    path = _resolve_image(image_path)
    stat = path.stat()
    key = _cache_key(path, stat)
    if use_cache:
        cached = _read_cache(key, stat)
        if cached is not None:
            return {
                "status": "ok",
                "image_path": path.relative_to(BASE_DIR).as_posix(),
                "vector": cached,
                "dim": FEATURE_DIM,
                "cached": True,
                "device": _device or "cpu",
            }

    image = _open_image(path)
    model, processor, active_device = _load_model(device)
    import torch

    try:
        inputs = processor(images=image, return_tensors="pt")
        pixel_values = inputs["pixel_values"].to(active_device)
        with torch.inference_mode():
            features = model.get_image_features(pixel_values=pixel_values)
        # Transformers 5 返回 BaseModelOutputWithPooling（pooler_output 为投影后的特征），
        # 旧版本直接返回 Tensor；两种形式都兼容。
        if hasattr(features, "pooler_output"):
            features = features.pooler_output
        elif isinstance(features, (tuple, list)):
            features = features[0]
        features = features / features.norm(p=2, dim=-1, keepdim=True)
        vector = features[0].detach().to("cpu").tolist()
    except Exception as exc:  # noqa: BLE001 - 推理异常需转成结构化状态
        raise ImageMatchingError("inference_failed", f"CLIP 推理失败：{type(exc).__name__}: {exc}") from exc

    if use_cache:
        _write_cache(key, stat, vector)
    return {
        "status": "ok",
        "image_path": path.relative_to(BASE_DIR).as_posix(),
        "vector": vector,
        "dim": FEATURE_DIM,
        "cached": False,
        "device": active_device,
    }


def similarity_between(target_image, candidate_image, use_cache: bool = True,
                       device: str | None = None) -> dict:
    """计算两张图片的余弦相似度；缺失/损坏/模型不可用返回 null，不返回 0。"""
    try:
        target = embed_image(target_image, use_cache=use_cache, device=device)
    except ImageMatchingError as exc:
        if exc.code == "model_load_failed":
            return {
                "status": "model_unavailable",
                "similarity": None,
                "reason": exc.message,
                "error_code": exc.code,
                "image_path": str(target_image or ""),
            }
        return {
            "status": "unavailable" if exc.code in {"image_missing", "invalid_image_path"} else "invalid",
            "similarity": None,
            "reason": exc.message,
            "error_code": exc.code,
            "image_path": str(target_image or ""),
        }
    try:
        candidate = embed_image(candidate_image, use_cache=use_cache, device=device)
    except ImageMatchingError as exc:
        if exc.code == "model_load_failed":
            return {
                "status": "model_unavailable",
                "similarity": None,
                "reason": exc.message,
                "error_code": exc.code,
                "image_path": str(candidate_image or ""),
            }
        return {
            "status": "unavailable" if exc.code in {"image_missing", "invalid_image_path"} else "invalid",
            "similarity": None,
            "reason": exc.message,
            "error_code": exc.code,
            "image_path": str(candidate_image or ""),
        }
    similarity = sum(a * b for a, b in zip(target["vector"], candidate["vector"]))
    return {
        "status": "ok",
        "similarity": round(max(-1.0, min(1.0, similarity)), 4),
        "image_path": target["image_path"],
        "candidate_path": candidate["image_path"],
        "cached": bool(target["cached"] and candidate["cached"]),
        "device": target.get("device", "cpu"),
    }


def compare_images(payload: dict) -> dict:
    """比较一张目标图片与多张候选图片。"""
    target_image = payload.get("image_path") or payload.get("target_image")
    raw_candidates = payload.get("candidates") or payload.get("candidate_images") or []
    use_cache = payload.get("use_cache", True) is not False
    device = payload.get("device")

    if isinstance(raw_candidates, dict):
        candidates = [
            {"candidate_id": str(key), "image_path": value}
            for key, value in raw_candidates.items()
        ]
    elif isinstance(raw_candidates, list):
        candidates = []
        for index, entry in enumerate(raw_candidates, start=1):
            if isinstance(entry, dict):
                candidates.append({
                    "candidate_id": str(entry.get("candidate_id") or entry.get("id") or f"c{index}"),
                    "image_path": entry.get("image_path") or entry.get("path"),
                })
            else:
                candidates.append({"candidate_id": f"c{index}", "image_path": entry})
    else:
        raise BusinessError("invalid_candidates", "candidates 必须是数组或以候选编号为键的对象")

    if len(candidates) > MAX_CANDIDATES:
        raise BusinessError("too_many_candidates", f"一次最多比较 {MAX_CANDIDATES} 张候选图片")

    if not str(target_image or "").strip():
        return {
            "success": True,
            "status": "unavailable",
            "model": MODEL_NAME,
            "reason": "目标图片缺失，未执行比较；缺失图片不会被当作相似度 0",
            "target": {"status": "unavailable", "image_path": "", "similarity": None},
            "candidates": [
                {**candidate, "status": "not_compared", "similarity": None,
                 "reason": "目标图片缺失"}
                for candidate in candidates
            ],
            "available_count": 0,
            "unavailable_count": len(candidates),
            "cache": dict(_cache_stats),
        }

    try:
        target = embed_image(target_image, use_cache=use_cache, device=device)
    except ImageMatchingError as exc:
        if exc.code == "model_load_failed":
            return {
                "success": False,
                "status": "model_unavailable",
                "model": MODEL_NAME,
                "error": {"code": exc.code, "message": exc.message},
            }
        return {
            "success": True,
            "status": "unavailable" if exc.code in {"image_missing", "invalid_image_path"} else "invalid",
            "model": MODEL_NAME,
            "reason": exc.message,
            "target": {"status": "unavailable", "image_path": str(target_image), "similarity": None,
                       "error_code": exc.code},
            "candidates": [
                {**candidate, "status": "not_compared", "similarity": None,
                 "reason": "目标图片不可用"}
                for candidate in candidates
            ],
            "available_count": 0,
            "unavailable_count": len(candidates),
            "cache": dict(_cache_stats),
        }

    results = []
    for candidate in candidates:
        try:
            candidate_embedding = embed_image(candidate.get("image_path"), use_cache=use_cache, device=device)
            similarity = sum(
                a * b for a, b in zip(target["vector"], candidate_embedding["vector"])
            )
            results.append({
                "candidate_id": candidate["candidate_id"],
                "image_path": candidate_embedding["image_path"],
                "status": "ok",
                "similarity": round(max(-1.0, min(1.0, similarity)), 4),
                "cached": bool(candidate_embedding["cached"]),
                "device": candidate_embedding.get("device", "cpu"),
            })
        except ImageMatchingError as exc:
            if exc.code == "model_load_failed":
                status = "model_unavailable"
            elif exc.code in {"invalid_image", "invalid_image_type", "inference_failed"}:
                status = "invalid"
            else:
                status = "unavailable"
            results.append({
                "candidate_id": candidate["candidate_id"],
                "image_path": str(candidate.get("image_path") or ""),
                "status": status,
                "similarity": None,
                "reason": exc.message,
                "error_code": exc.code,
            })

    available = [entry for entry in results if entry["status"] == "ok"]
    available.sort(key=lambda entry: entry["similarity"], reverse=True)
    for rank, entry in enumerate(available, start=1):
        entry["rank"] = rank
    unavailable = [entry for entry in results if entry["status"] != "ok"]

    return {
        "success": True,
        "status": "completed" if available else "unavailable",
        "model": MODEL_NAME,
        "feature_dim": FEATURE_DIM,
        "device": target.get("device", "cpu"),
        "device_note": _device_note,
        "target": {
            "status": "ok",
            "image_path": target["image_path"],
            "cached": target["cached"],
        },
        "available_count": len(available),
        "unavailable_count": len(unavailable),
        "candidates": available + unavailable,
        "cache": dict(_cache_stats),
        "note": "余弦相似度仅用于候选排序；缺失或损坏的图片返回 null，不视为相似度 0。",
    }


def image_matching(payload: dict) -> dict:
    action = str(payload.get("action", "compare")).strip().lower()
    if action == "status":
        return {
            "success": True,
            "status": "completed",
            "backend": backend_status(),
            "model_loaded": _model is not None,
            "model_error": _model_error,
            "device": _device,
            "cache": dict(_cache_stats),
            "cache_entries": len(_memory_cache),
        }
    if action == "embed":
        result = embed_image(
            payload.get("image_path"),
            use_cache=payload.get("use_cache", True) is not False,
            device=payload.get("device"),
        )
        include_vector = payload.get("include_vector", False) is True
        response = {
            "success": True,
            "status": "completed",
            "model": MODEL_NAME,
            "image_path": result["image_path"],
            "dim": result["dim"],
            "cached": result["cached"],
            "device": result["device"],
        }
        if include_vector:
            response["vector"] = result["vector"]
        return response
    if action == "compare":
        return compare_images(payload)
    raise BusinessError("invalid_action", "action 只能是 compare、embed 或 status")


if __name__ == "__main__":
    run_cli(image_matching)
