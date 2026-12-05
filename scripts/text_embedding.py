"""中文文本 Embedding 语义相似度模块。

使用预训练模型 BAAI/bge-small-zh-v1.5 将物品名称、品牌、型号及公开外观描述
编码为特征向量，并用余弦相似度计算两条描述之间的语义相似程度。

设计要点：
1. 延迟加载：模型仅在首次调用时加载，避免导入本模块即触发 torch 初始化。
2. 特征向量缓存：按文本哈希缓存向量，避免重复编码；缓存持久化到
   reports/.embedding_cache.json（项目内），跨进程复用。
3. 归一化：原始余弦相似度映射到 0–1 区间（bge 模型输出的余弦相似度通常
   集中在较窄区间，这里用线性缩放 + 截断，使其能参与原有加权匹配算法）。
4. 失败回退：模型下载失败、torch 不可用或推理异常时，回退到字符级相似度
   （Jaccard 二元组 + 最长公共子序列比率），并在返回结果中明确标记
   method="fallback_char_similarity"，绝不使用随机向量冒充模型输出。

对外接口：
- encode(text) -> list[float]：文本 -> 特征向量（缓存命中直接返回）。
- similarity(a, b) -> float：两条文本的语义相似度（0–1）。
- embedding_status() -> dict：当前方法、模型名、可用性与缓存统计。
"""
from __future__ import annotations

import hashlib
import json
import threading
from difflib import SequenceMatcher
from pathlib import Path

try:
    from .common import BASE_DIR, BusinessError, normalize_text, text_similarity
except ImportError:  # 直接运行或作为脚本导入
    from common import BASE_DIR, BusinessError, normalize_text, text_similarity

# ---------------------------------------------------------------------------
# 配置
# ---------------------------------------------------------------------------

MODEL_NAME = "BAAI/bge-small-zh-v1.5"
# bge 系列模型的原始余弦相似度集中在较窄区间：即使语义无关的短文本
# （如「书包 vs 耳机」）也常落在 0.35~0.46，强同义词约 0.73~0.78，
# 完全相同为 1.0。故用线性映射把 [COSINE_LOW, 1.0] 拉伸到 [0, 1]，
# 使无关项接近 0、强同义项落在 0.5~0.6、完全相同项保持 1.0，
# 从而能与原有加权匹配算法的描述维度（0–1）对齐。
# 公式：sim_norm = (cos - LOW) / (1.0 - LOW)，并截断到 [0, 1]。
COSINE_LOW = 0.45
COSINE_HIGH = 1.0
_CACHE_DIR = BASE_DIR / "reports"
_CACHE_FILE = _CACHE_DIR / ".embedding_cache.json"
_MAX_CACHE_ENTRIES = 5000

_lock = threading.RLock()
_model = None  # 惰性加载的 SentenceTransformer 实例
_model_failed = False  # 模型加载失败标记（避免反复重试）
_model_error: str = ""
_cache: dict[str, list[float]] = {}
_cache_loaded = False


# ---------------------------------------------------------------------------
# 缓存
# ---------------------------------------------------------------------------


def _text_key(text: str) -> str:
    return hashlib.sha256(str(text or "").encode("utf-8")).hexdigest()


def _load_cache() -> None:
    global _cache, _cache_loaded
    if _cache_loaded:
        return
    _cache_loaded = True
    try:
        if _CACHE_FILE.exists():
            with _CACHE_FILE.open("r", encoding="utf-8") as handle:
                data = json.load(handle)
            vectors = data.get("vectors", {})
            if isinstance(vectors, dict):
                # 只接受 list[float] 形式的向量
                _cache = {
                    key: [float(x) for x in value]
                    for key, value in vectors.items()
                    if isinstance(value, list) and value
                }
    except (OSError, ValueError, TypeError):
        _cache = {}


def _save_cache() -> None:
    try:
        _CACHE_DIR.mkdir(parents=True, exist_ok=True)
        payload = {
            "model": MODEL_NAME,
            "vectors": _cache,
        }
        with _CACHE_FILE.open("w", encoding="utf-8") as handle:
            json.dump(payload, handle, ensure_ascii=False)
    except OSError:
        pass  # 缓存写入失败不影响主流程


def _cache_get(key: str) -> list[float] | None:
    _load_cache()
    return _cache.get(key)


def _cache_put(key: str, vector: list[float]) -> None:
    _load_cache()
    _cache[key] = vector
    if len(_cache) > _MAX_CACHE_ENTRIES:
        # 超出上限时清空缓存重建，避免无限膨胀
        _cache.clear()
    _save_cache()


# ---------------------------------------------------------------------------
# 模型加载
# ---------------------------------------------------------------------------


def _load_model():
    """惰性加载 SentenceTransformer 模型；失败时记录并返回 None。

    加载策略：优先离线加载（模型已缓存时避免 HuggingFace Hub 网络请求卡顿），
    离线失败再回退到联网（优先国内镜像）下载。全部失败则返回 None。
    """
    global _model, _model_failed, _model_error
    with _lock:
        if _model is not None:
            return _model
        if _model_failed:
            return None
        import os

        # 优先国内镜像，减少下载失败概率
        os.environ.setdefault("HF_ENDPOINT", "https://hf-mirror.com")
        try:
            from sentence_transformers import SentenceTransformer
        except Exception as exc:  # noqa: BLE001
            _model_failed = True
            _model_error = f"{type(exc).__name__}: {exc}"
            return None
        # 先尝试离线加载（模型已缓存则快速成功，不受网络影响）
        for offline in (True, False):
            try:
                if offline:
                    os.environ["HF_HUB_OFFLINE"] = "1"
                    os.environ["TRANSFORMERS_OFFLINE"] = "1"
                else:
                    os.environ.pop("HF_HUB_OFFLINE", None)
                    os.environ.pop("TRANSFORMERS_OFFLINE", None)
                _model = SentenceTransformer(MODEL_NAME)
                return _model
            except Exception as exc:  # noqa: BLE001
                last_error = f"{type(exc).__name__}: {exc}"
        _model_failed = True
        _model_error = last_error
        return None


def embedding_available() -> bool:
    """模型是否已成功加载（注意：首次调用会触发加载尝试）。"""
    return _load_model() is not None


# ---------------------------------------------------------------------------
# 编码与相似度
# ---------------------------------------------------------------------------


def encode(text: str) -> list[float]:
    """把文本编码为特征向量；模型不可用时回退到字符级哈希特征向量。

    回退向量不是随机数：由文本字符二元组哈希确定性地生成，保证相同文本
    得到相同向量、不同文本得到不同向量，且能被余弦相似度一致地比较。
    """
    text = str(text or "").strip()
    if not text:
        return []
    key = _text_key(text)
    cached = _cache_get(key)
    if cached is not None:
        return cached

    model = _load_model()
    if model is not None:
        try:
            vector = model.encode(
                [text],
                normalize_embeddings=True,
                show_progress_bar=False,
            )[0].tolist()
            _cache_put(key, vector)
            return vector
        except Exception as exc:  # noqa: BLE001
            # 单次推理失败：标记模型失败并回退，不再反复重试
            global _model_failed, _model_error
            _model_failed = True
            _model_error = f"{type(exc).__name__}: {exc}"
            _model = None

    # 回退：字符二元组哈希特征向量（确定性，非随机）
    vector = _fallback_vector(text)
    _cache_put(key, vector)
    return vector


def _fallback_vector(text: str) -> list[float]:
    """由文本字符二元组哈希生成的确定性特征向量（非随机，维度 256）。

    仅作为模型不可用时的兜底，使余弦相似度仍有稳定的可比性；
    结果中会通过 method 明确标记为回退。
    """
    tokens = set()
    normalized = normalize_text(text)
    if normalized:
        for index in range(max(0, len(normalized) - 1)):
            tokens.add(normalized[index : index + 2])
        if len(normalized) == 1:
            tokens.add(normalized)
    dimension = 256
    vector = [0.0] * dimension
    for token in tokens:
        digest = hashlib.sha256(token.encode("utf-8")).digest()
        # 每 4 字节映射为一个有符号浮点方向分量
        for i in range(0, len(digest), 4):
            chunk = digest[i : i + 4]
            value = int.from_bytes(chunk, "little", signed=True) / (2**31)
            index = (int.from_bytes(digest, "little") + i) % dimension
            vector[index] += value
    norm = sum(x * x for x in vector) ** 0.5
    if norm > 0:
        vector = [x / norm for x in vector]
    return vector


def _cosine(a: list[float], b: list[float]) -> float:
    if not a or not b:
        return 0.0
    dot = sum(x * y for x, y in zip(a, b))
    na = sum(x * x for x in a) ** 0.5
    nb = sum(y * y for y in b) ** 0.5
    if na == 0.0 or nb == 0.0:
        return 0.0
    return dot / (na * nb)


def normalize_cosine(cosine: float) -> float:
    """把原始余弦相似度线性归一化到 0–1，并截断到合法区间。"""
    value = (cosine - COSINE_LOW) / (COSINE_HIGH - COSINE_LOW)
    return max(0.0, min(1.0, value))


def similarity(first: str, second: str) -> float:
    """两条文本的语义相似度（0–1）。模型不可用时回退字符级相似度。"""
    a = str(first or "").strip()
    b = str(second or "").strip()
    if not a or not b:
        return 0.0
    if _load_model() is None:
        return round(text_similarity(a, b), 6)
    try:
        va, vb = encode(a), encode(b)
        if not va or not vb:
            return 0.0
        cosine = _cosine(va, vb)
        return round(normalize_cosine(cosine), 6)
    except Exception:  # noqa: BLE001
        return round(text_similarity(a, b), 6)


def current_method() -> str:
    """返回当前实际采用的相似度方法名。"""
    if _load_model() is not None:
        return "embedding"
    return "fallback_char_similarity"


def embedding_status() -> dict:
    """当前模型与方法状态，供匹配结果与报告明确标记。"""
    return {
        "model": MODEL_NAME,
        "method": current_method(),
        "embedding_available": _load_model() is not None,
        "cosine_normalization": {
            "low": COSINE_LOW,
            "high": COSINE_HIGH,
            "formula": f"(cosine - {COSINE_LOW}) / ({COSINE_HIGH} - {COSINE_LOW})",
        },
        "cache_entries": len(_cache) if _cache_loaded else None,
        "fallback_note": (
            "" if _load_model() is not None else "模型不可用，已回退到字符级相似度（Jaccard 二元组 + 编辑距离）"
        ),
        "error": _model_error or None,
    }


def run_cli(payload: dict) -> dict:
    """命令行入口：对若干文本对计算相似度（用于测试与报告生成）。

    payload 支持：
    - pairs: [[a, b], ...] 文本对数组
    - texts: [t1, t2, ...] 文本数组（对相邻两项两两计算，或与第一个比较）
    """
    pairs = payload.get("pairs")
    if pairs is None:
        texts = payload.get("texts") or []
        pairs = [[texts[0], text] for text in texts[1:]] if len(texts) > 1 else []
    results = []
    for pair in pairs:
        a, b = str(pair[0]), str(pair[1])
        results.append(
            {
                "text_a": a,
                "text_b": b,
                "similarity": similarity(a, b),
                "method": current_method(),
            }
        )
    return {
        "success": True,
        "status": "completed",
        "model": MODEL_NAME,
        "method": current_method(),
        "embedding_available": _load_model() is not None,
        "results": results,
    }


if __name__ == "__main__":
    try:
        from .common import run_cli as _run_cli
    except ImportError:
        from common import run_cli as _run_cli
    _run_cli(run_cli)
