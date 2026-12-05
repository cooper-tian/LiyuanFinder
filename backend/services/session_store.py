"""Web 会话持久化存储（独立于业务库 data/liyuan.db，存放于 .cache/web_sessions.db）。

承载：
1. Agent 浏览器会话上下文（ui_messages / model_messages / cards / tool_trace）
2. 待确认动作 PendingAction（带 sid 归属校验、TTL 与原子幂等锁）
3. 当前会话提交的认领编号列表（不暴露他人认领记录）
"""
from __future__ import annotations

import hashlib
import json
import sqlite3
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from ..config import WEB_SESSION_DB_PATH

_local = threading.local()
WELCOME_MESSAGE = "你好，我可以帮你登记、查询、匹配失物，并准备认领申请。请直接描述你要办理的事情。"


def _now_utc() -> datetime:
    return datetime.now(timezone.utc)


def _conn(db_path: Path | None = None) -> sqlite3.Connection:
    target = Path(db_path) if db_path is not None else WEB_SESSION_DB_PATH
    conns = getattr(_local, "conns", None)
    if conns is None:
        conns = {}
        _local.conns = conns
    key = str(target.resolve())
    if key in conns:
        return conns[key]
    target.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(target), timeout=5.0, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA busy_timeout=5000")
    with conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS agent_sessions (
                sid TEXT PRIMARY KEY,
                ui_messages TEXT NOT NULL,
                model_messages TEXT NOT NULL,
                cards TEXT NOT NULL,
                tool_trace TEXT NOT NULL,
                completed_actions TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS pending_actions (
                action_id TEXT PRIMARY KEY,
                sid TEXT NOT NULL,
                action_type TEXT NOT NULL,
                payload_json TEXT NOT NULL,
                expires_at TEXT NOT NULL,
                executed INTEGER NOT NULL DEFAULT 0,
                created_at TEXT NOT NULL
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS session_claims (
                sid TEXT NOT NULL,
                claim_id TEXT NOT NULL,
                created_at TEXT NOT NULL,
                PRIMARY KEY (sid, claim_id)
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS translation_cache (
                cache_key TEXT PRIMARY KEY,
                target_lang TEXT NOT NULL,
                translated TEXT NOT NULL,
                created_at TEXT NOT NULL
            )
            """
        )
    conns[key] = conn
    return conn


def get_agent_session(sid: str) -> dict[str, Any]:
    conn = _conn()
    row = conn.execute("SELECT * FROM agent_sessions WHERE sid = ?", (sid,)).fetchone()
    if row is None:
        default_state = {
            "ui_messages": [{"role": "assistant", "content": WELCOME_MESSAGE}],
            "model_messages": [],
            "cards": [],
            "tool_trace": [],
            "completed_actions": [],
        }
        save_agent_session(sid, default_state)
        return default_state
    return {
        "ui_messages": json.loads(row["ui_messages"]),
        "model_messages": json.loads(row["model_messages"]),
        "cards": json.loads(row["cards"]),
        "tool_trace": json.loads(row["tool_trace"]),
        "completed_actions": json.loads(row["completed_actions"]),
    }


def save_agent_session(sid: str, state: dict[str, Any]) -> None:
    conn = _conn()
    now_str = _now_utc().isoformat()
    with conn:
        conn.execute(
            """
            INSERT INTO agent_sessions (sid, ui_messages, model_messages, cards, tool_trace, completed_actions, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(sid) DO UPDATE SET
                ui_messages=excluded.ui_messages,
                model_messages=excluded.model_messages,
                cards=excluded.cards,
                tool_trace=excluded.tool_trace,
                completed_actions=excluded.completed_actions,
                updated_at=excluded.updated_at
            """,
            (
                sid,
                json.dumps(state.get("ui_messages", []), ensure_ascii=False),
                json.dumps(state.get("model_messages", []), ensure_ascii=False),
                json.dumps(state.get("cards", []), ensure_ascii=False),
                json.dumps(state.get("tool_trace", [])[-30:], ensure_ascii=False),
                json.dumps(state.get("completed_actions", []), ensure_ascii=False),
                now_str,
            ),
        )


def reset_agent_session(sid: str) -> dict[str, Any]:
    conn = _conn()
    with conn:
        conn.execute("DELETE FROM agent_sessions WHERE sid = ?", (sid,))
        conn.execute("DELETE FROM pending_actions WHERE sid = ?", (sid,))
    return get_agent_session(sid)


def save_pending_action(sid: str, action: dict[str, Any], ttl_minutes: int = 15) -> None:
    conn = _conn()
    now = _now_utc()
    expires = action.get("expires_at") or (now + timedelta(minutes=ttl_minutes)).isoformat()
    action_type = str(action.get("action_type") or "")
    with conn:
        if action_type == "submit_claim":
            # 同一会话仅保留最新一件物品的认领确认卡片
            conn.execute(
                "DELETE FROM pending_actions WHERE sid = ? AND action_type = 'submit_claim' AND executed = 0",
                (sid,),
            )
        conn.execute(
            """
            INSERT OR REPLACE INTO pending_actions
                (action_id, sid, action_type, payload_json, expires_at, executed, created_at)
            VALUES (?, ?, ?, ?, ?, 0, ?)
            """,
            (
                action["action_id"],
                sid,
                action_type,
                json.dumps(action, ensure_ascii=False),
                expires,
                now.isoformat(),
            ),
        )


def list_pending_actions(sid: str) -> list[dict[str, Any]]:
    conn = _conn()
    rows = conn.execute(
        "SELECT payload_json FROM pending_actions WHERE sid = ? AND executed = 0 ORDER BY created_at ASC",
        (sid,),
    ).fetchall()
    return [json.loads(r["payload_json"]) for r in rows]


def get_pending_action(sid: str, action_id: str) -> tuple[dict[str, Any] | None, bool]:
    """返回 (action, already_executed)；若不属于该 sid 或不存在则返回 (None, False)。"""
    conn = _conn()
    row = conn.execute(
        "SELECT payload_json, executed FROM pending_actions WHERE action_id = ? AND sid = ?",
        (action_id, sid),
    ).fetchone()
    if row is None:
        return None, False
    return json.loads(row["payload_json"]), bool(row["executed"])


def mark_pending_action_executed(sid: str, action_id: str) -> bool:
    conn = _conn()
    with conn:
        cur = conn.execute(
            "UPDATE pending_actions SET executed = 1 WHERE action_id = ? AND sid = ? AND executed = 0",
            (action_id, sid),
        )
    return cur.rowcount == 1


def delete_pending_action(sid: str, action_id: str) -> bool:
    conn = _conn()
    with conn:
        cur = conn.execute(
            "DELETE FROM pending_actions WHERE action_id = ? AND sid = ? AND executed = 0",
            (action_id, sid),
        )
    return cur.rowcount > 0


def record_session_claim(sid: str, claim_id: str) -> None:
    if not claim_id:
        return
    conn = _conn()
    with conn:
        conn.execute(
            "INSERT OR IGNORE INTO session_claims (sid, claim_id, created_at) VALUES (?, ?, ?)",
            (sid, claim_id, _now_utc().isoformat()),
        )


def list_session_claims(sid: str) -> list[str]:
    conn = _conn()
    rows = conn.execute(
        "SELECT claim_id FROM session_claims WHERE sid = ? ORDER BY created_at DESC",
        (sid,),
    ).fetchall()
    return [r["claim_id"] for r in rows]


def _translation_key(text: str, target_lang: str) -> str:
    digest = hashlib.sha256(f"{target_lang}:{text.strip()}".encode("utf-8")).hexdigest()
    return digest


def get_cached_translation(text: str, target_lang: str = "en") -> str | None:
    clean = str(text or "").strip()
    if not clean:
        return ""
    conn = _conn()
    row = conn.execute(
        "SELECT translated FROM translation_cache WHERE cache_key = ?",
        (_translation_key(clean, target_lang),),
    ).fetchone()
    return str(row["translated"]) if row is not None else None


def save_cached_translation(text: str, translated: str, target_lang: str = "en") -> None:
    clean = str(text or "").strip()
    out = str(translated or "").strip()
    if not clean or not out:
        return
    conn = _conn()
    with conn:
        conn.execute(
            """
            INSERT INTO translation_cache (cache_key, target_lang, translated, created_at)
            VALUES (?, ?, ?, ?)
            ON CONFLICT(cache_key) DO UPDATE SET
                translated=excluded.translated,
                created_at=excluded.created_at
            """,
            (_translation_key(clean, target_lang), target_lang, out, _now_utc().isoformat()),
        )
