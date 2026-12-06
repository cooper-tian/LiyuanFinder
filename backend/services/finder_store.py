"""Transactional storage and event processing for persistent finder tasks."""
from __future__ import annotations

import hmac
import json
import os
import sqlite3
from contextlib import contextmanager
from pathlib import Path
from uuid import uuid4

from common import BusinessError

from ..config import BASE_DIR, get_data_mode
from .finder_domain import DEMO_QUESTION, demo_distractor, draft_place_ids, legacy_candidates, now, places, score_candidate

_SCHEMA = """
CREATE TABLE IF NOT EXISTS finder_extractions (
    id TEXT PRIMARY KEY, owner TEXT NOT NULL, demo INTEGER NOT NULL,
    payload TEXT NOT NULL, created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS finder_tasks (
    id TEXT PRIMARY KEY, owner TEXT NOT NULL, demo INTEGER NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('active','closed')),
    draft TEXT NOT NULL, raw_text TEXT NOT NULL, extraction TEXT NOT NULL,
    image TEXT NOT NULL, embedding TEXT NOT NULL, created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS finder_tasks_by_owner ON finder_tasks (owner,demo,created_at);
CREATE TABLE IF NOT EXISTS finder_found (
    id TEXT PRIMARY KEY, owner TEXT NOT NULL, demo INTEGER NOT NULL,
    draft TEXT NOT NULL, raw_text TEXT NOT NULL, extraction TEXT NOT NULL,
    image TEXT NOT NULL, embedding TEXT NOT NULL, created_at TEXT NOT NULL,
    sample INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS finder_records_by_mode ON finder_found (demo,owner);
CREATE UNIQUE INDEX IF NOT EXISTS finder_one_sample ON finder_found (owner,sample) WHERE sample<>0;
CREATE TABLE IF NOT EXISTS finder_matches (
    task_id TEXT NOT NULL REFERENCES finder_tasks(id) ON DELETE CASCADE,
    found_id TEXT NOT NULL, score REAL NOT NULL, payload TEXT NOT NULL,
    PRIMARY KEY(task_id,found_id)
);
CREATE TABLE IF NOT EXISTS finder_notifications (
    id TEXT PRIMARY KEY, task_id TEXT NOT NULL, found_id TEXT NOT NULL,
    message TEXT NOT NULL, created_at TEXT NOT NULL, UNIQUE(task_id,found_id),
    FOREIGN KEY (task_id,found_id) REFERENCES finder_matches(task_id,found_id) ON DELETE CASCADE
);
CREATE TABLE IF NOT EXISTS finder_claims (
    task_id TEXT NOT NULL, found_id TEXT NOT NULL, status TEXT NOT NULL,
    attempts INTEGER NOT NULL, evidence TEXT NOT NULL, created_at TEXT NOT NULL,
    PRIMARY KEY(task_id,found_id),
    FOREIGN KEY (task_id,found_id) REFERENCES finder_matches(task_id,found_id) ON DELETE CASCADE
);
"""


def _encode(data: object) -> str:
    return json.dumps(data, ensure_ascii=False, separators=(",", ":"))


def _database() -> Path:
    filename = "finder-test.sqlite3" if get_data_mode() == "test" else "finder.sqlite3"
    configured = os.getenv("LIYUAN_FINDER_DB", "").strip()
    if not configured:
        return BASE_DIR / "data" / filename
    target = Path(configured)
    return target if target.is_absolute() else BASE_DIR / target


@contextmanager
def store(*, write: bool = False):
    path = _database()
    path.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(path, timeout=10)
    connection.row_factory = sqlite3.Row
    try:
        connection.execute("PRAGMA foreign_keys=ON")
        connection.execute("PRAGMA journal_mode=WAL")
        connection.executescript(_SCHEMA)
        connection.execute("BEGIN IMMEDIATE" if write else "BEGIN")
        yield connection
        connection.commit()
    except BaseException:
        connection.rollback()
        raise
    finally:
        connection.close()


def save_extraction(owner: str, demo: bool, payload: dict) -> str:
    key = uuid4().hex
    with store(write=True) as db:
        db.execute(
            "INSERT INTO finder_extractions VALUES (?,?,?,?,?)",
            (key, owner, demo, _encode(payload), now()),
        )
    return key


def _extraction(db, owner: str, demo: bool, extract_id: str) -> str:
    if not extract_id:
        return "{}"
    row = db.execute(
        "SELECT payload FROM finder_extractions WHERE id=? AND owner=? AND demo=?",
        (extract_id, owner, demo),
    ).fetchone()
    if not row:
        raise BusinessError("not_found", "该草稿来源已失效，请重新整理或手工填写。")
    return row["payload"]


def _parse(row) -> dict:
    return {
        "id": row["id"], "draft": json.loads(row["draft"]),
        "embedding": json.loads(row["embedding"]),
        "sample": row["sample"] == 1 if "sample" in row.keys() else False,
    }


def _save_match(db, task_id: str, candidate: dict, match: dict, alert: bool) -> int:
    found_id = match["found_id"]
    db.execute(
        "INSERT OR IGNORE INTO finder_matches VALUES (?,?,?,?)",
        (task_id, found_id, match["score"], _encode(match)),
    )
    if not alert:
        return 0
    created = db.execute("INSERT OR IGNORE INTO finder_notifications VALUES (?,?,?,?,?)", (
        uuid4().hex, task_id, found_id, f"新拾物「{candidate['draft']['title']}」与您的寻物任务有关。",
        now(),
    ))
    return created.rowcount


def _task_view(db, row) -> dict:
    matches = db.execute(
        """
        SELECT m.payload, f.image AS photo, c.status AS claim_status
        FROM finder_matches m LEFT JOIN finder_found f ON m.found_id=f.id
        LEFT JOIN finder_claims c ON m.task_id=c.task_id AND m.found_id=c.found_id
        WHERE m.task_id=? ORDER BY m.score DESC, m.found_id LIMIT 8
        """, (row["id"],),
    )
    output = []
    for match in matches:
        candidate = json.loads(match["payload"])
        if match["photo"]:
            candidate["image"] = match["photo"]
        if match["claim_status"]:
            candidate["claim_status"] = match["claim_status"]
        output.append(candidate)
    match_count = db.execute(
        "SELECT COUNT(*) FROM finder_matches WHERE task_id=?", (row["id"],),
    ).fetchone()[0]
    return {
        "id": row["id"], "status": row["status"], "demo": bool(row["demo"]),
        "draft": json.loads(row["draft"]), "created_at": row["created_at"], "candidates": output,
        "match_count": match_count,
    }


def _owned_task(db, owner: str, demo: bool, task_id: str):
    row = db.execute(
        "SELECT * FROM finder_tasks WHERE id=? AND owner=? AND demo=?", (task_id, owner, demo),
    ).fetchone()
    if not row:
        raise BusinessError("not_found", "当前会话没有这条寻物任务。")
    return row


def create_task(
    owner: str, demo: bool, draft: dict, raw_text: str, image: str, embedding: dict, extract_id: str,
) -> dict:
    task_id = uuid4().hex
    existing_legacy = [] if demo else legacy_candidates()
    with store(write=True) as db:
        extraction = _extraction(db, owner, demo, extract_id)
        db.execute("INSERT INTO finder_tasks VALUES (?,?,?,?,?,?,?,?,?,?)", (
            task_id, owner, demo, "active", _encode(draft), raw_text, extraction,
            image, _encode(embedding), now(),
        ))
        if demo:
            distractor = demo_distractor().model_dump()
            db.execute("INSERT OR IGNORE INTO finder_found VALUES (?,?,?,?,?,?,?,?,?,?)", (
                uuid4().hex, owner, True, _encode(distractor), distractor["description"],
                "{}", "", "{}", now(), 2,
            ))
        state = _owned_task(db, owner, demo, task_id)
        if demo:
            rows = db.execute("SELECT * FROM finder_found WHERE demo=1 AND owner=?", (owner,))
        else:
            rows = db.execute("SELECT * FROM finder_found WHERE demo=0")
        lost = _parse(state)
        for candidate in [*(_parse(row) for row in rows), *existing_legacy]:
            match = score_candidate(lost, candidate)
            if match:
                _save_match(db, task_id, candidate, match, alert=False)
        return _task_view(db, state)


def own_found(owner: str, demo: bool) -> list[dict]:
    with store() as db:
        rows = db.execute(
            "SELECT id, draft, created_at FROM finder_found WHERE owner=? AND demo=? "
            "ORDER BY created_at DESC, rowid DESC", (owner, demo),
        )
        records = []
        for row in rows:
            draft = json.loads(row["draft"])
            records.append({"id": row["id"], "title": draft["title"], "category": draft["category"],
                            "created_at": row["created_at"]})
        return records


def register_found(
    owner: str, demo: bool, draft: dict, raw_text: str, image: str, embedding: dict,
    extract_id: str = "", sample: bool = False,
) -> dict:
    found_id = uuid4().hex
    with store(write=True) as db:
        if sample:
            replay = db.execute(
                "SELECT id FROM finder_found WHERE owner=? AND demo=1 AND sample=1", (owner,),
            ).fetchone()
            if replay:
                return {"found_id": replay["id"], "notified": 0}
        extraction = _extraction(db, owner, demo, extract_id)
        db.execute("INSERT INTO finder_found VALUES (?,?,?,?,?,?,?,?,?,?)", (
            found_id, owner, demo, _encode(draft), raw_text, extraction, image,
            _encode(embedding), now(), int(sample),
        ))
        if demo:
            rows = db.execute("SELECT * FROM finder_tasks WHERE demo=1 AND owner=? AND status='active'", (owner,))
        else:
            rows = db.execute("SELECT * FROM finder_tasks WHERE demo=0 AND status='active'")
        candidate = {"id": found_id, "draft": draft, "embedding": embedding, "sample": sample}
        notified = 0
        for row in rows:
            match = score_candidate(_parse(row), candidate)
            if match:
                notified += _save_match(db, row["id"], candidate, match, alert=True)
        return {"found_id": found_id, "notified": notified}


def tasks(owner: str, demo: bool) -> list[dict]:
    with store() as db:
        rows = db.execute(
            "SELECT * FROM finder_tasks WHERE owner=? AND demo=? ORDER BY created_at DESC, rowid DESC",
            (owner, demo),
        )
        return [_task_view(db, row) for row in rows]


def _card(draft: dict, record_id: str, created_at: str = "") -> dict:
    campuses = list(dict.fromkeys(
        [point["campus"] for point in draft.get("geo_points", [])]
        or [places()[key]["campus"] for key in draft_place_ids(draft) if key in places()]
    ))
    return {
        "id": record_id, "title": draft["title"], "category": draft["category"],
        "campus": " / ".join(campuses), "created_at": created_at,
    }


def board(kind: str, offset: int, limit: int) -> dict:
    # Only active searches and current, non-demo found reports are listed.
    table = "finder_tasks" if kind == "lost" else "finder_found"
    status_filter = " AND status='active'" if kind == "lost" else ""
    with store() as db:
        rows = db.execute(
            f"SELECT id, draft, created_at FROM {table} WHERE demo=0{status_filter} "
            "ORDER BY created_at DESC, rowid DESC LIMIT ? OFFSET ?", (limit + 1, offset),
        ).fetchall()
    return {
        "items": [_card(json.loads(row["draft"]), row["id"], row["created_at"]) for row in rows[:limit]],
        "has_more": len(rows) > limit,
    }


def comparisons(owner: str, demo: bool, task_id: str, offset: int, limit: int) -> dict:
    with store() as db:
        task = _owned_task(db, owner, demo, task_id)
        if task["status"] != "active":
            raise BusinessError("item_not_claimable", "寻物任务已结束。")
        if demo:
            rows = db.execute("SELECT id, draft, embedding, sample FROM finder_found WHERE demo=1 AND owner=?", (owner,))
        else:
            rows = db.execute("SELECT id, draft, embedding, sample FROM finder_found WHERE demo=0")
        candidates = [_parse(row) for row in rows]
        saved_ids = {row["found_id"] for row in db.execute(
            "SELECT found_id FROM finder_matches WHERE task_id=?", (task_id,),
        )}
    if not demo:
        candidates.extend(legacy_candidates())

    lost = _parse(task)
    ranked = []
    for candidate in candidates:
        result = score_candidate(lost, candidate, include_all=True)
        ranked.append({
            **_card(candidate["draft"], candidate["id"]),
            "score": result["score"], "coverage": result["coverage"],
            "evidence": result["evidence"], "conflicts": result["conflicts"],
            "matched": candidate["id"] in saved_ids, "recommended": result["recommended"],
        })
    ranked.sort(key=lambda item: (-item["score"], -item["coverage"], item["id"]))
    return {"items": ranked[offset:offset + limit], "total": len(ranked)}


def notifications(owner: str, demo: bool) -> list[dict]:
    with store() as db:
        rows = db.execute(
            """
            SELECT n.id,n.task_id,n.found_id,n.message,n.created_at
            FROM finder_notifications n JOIN finder_tasks t ON n.task_id=t.id
            WHERE t.owner=? AND t.demo=? ORDER BY n.created_at DESC,n.rowid DESC LIMIT 100
            """, (owner, demo),
        )
        return [dict(row) for row in rows]


def close(owner: str, demo: bool, task_id: str) -> dict:
    with store(write=True) as db:
        _owned_task(db, owner, demo, task_id)
        db.execute("UPDATE finder_tasks SET status='closed' WHERE id=?", (task_id,))
        return _task_view(db, _owned_task(db, owner, demo, task_id))


def reset_demo(owner: str) -> None:
    with store(write=True) as db:
        db.execute("DELETE FROM finder_tasks WHERE owner=? AND demo=1", (owner,))
        db.execute("DELETE FROM finder_found WHERE owner=? AND demo=1", (owner,))
        db.execute("DELETE FROM finder_extractions WHERE owner=? AND demo=1", (owner,))


def submit_claim(owner: str, demo: bool, task_id: str, found_id: str, answer: str) -> dict:
    with store(write=True) as db:
        task = _owned_task(db, owner, demo, task_id)
        if task["status"] != "active":
            raise BusinessError("item_not_claimable", "寻物任务已结束。")
        match = db.execute(
            "SELECT payload FROM finder_matches WHERE task_id=? AND found_id=?", (task_id, found_id),
        ).fetchone()
        if not match:
            raise BusinessError("not_found", "未找到当前任务的候选拾物。")
        details = json.loads(match["payload"])
        if details.get("legacy_claimable"):
            raise BusinessError("item_not_claimable", "请在认领中心提交该历史拾物的核验申请。")
        previous = db.execute(
            "SELECT status,attempts FROM finder_claims WHERE task_id=? AND found_id=?", (task_id, found_id),
        ).fetchone()
        if previous and previous["status"] == "needs_review":
            return {"status": "needs_review", "review_required": True, "already_submitted": True}
        attempts = previous["attempts"] if previous else 0
        if attempts >= 5:
            raise BusinessError("verification_attempt_limit_reached", "已达到核验次数上限。")
        status, evidence = "needs_review", answer
        if demo and details["claim_question"] == DEMO_QUESTION:
            normalized = "".join(char for char in answer if char.isalnum())
            passed = any(hmac.compare_digest(normalized.encode("utf-8"), item.encode("utf-8")) for item in (
                "蓝色星星", "蓝色星形", "蓝色五角星", "蓝色的星星", "蓝色的五角星",
            ))
            status, evidence = ("needs_review" if passed else "incorrect"), ""
        db.execute("""
            INSERT INTO finder_claims VALUES (?,?,?,?,?,?)
            ON CONFLICT(task_id,found_id) DO UPDATE SET
              status=excluded.status, attempts=excluded.attempts, evidence=excluded.evidence
            """, (task_id, found_id, status, attempts + 1, evidence, now()),
        )
        return {"status": status, "review_required": True, "attempts_remaining": 4 - attempts}
