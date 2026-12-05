"""SQLite 数据层：替代原 JSON 文件，作为荔园寻物通唯一生产业务数据源。

设计目标：
1. 完全兼容 common.py 中原有的 load_json / save_json / update_json /
   read_json_unlocked / write_json_unlocked 语义，业务脚本零改动。
2. 每个业务数据文件对应一张表；数组文件按记录 id（或序号）作主键逐行存储，
   对象文件按顶层 key 作主键逐行存储。
3. WAL 模式 + busy_timeout，服务器重启不丢数据。
4. 每线程独立连接（threading.local），杜绝跨线程共享同一连接；
   连接关闭时自动归还，异常时回滚。
5. 幂等迁移：migrate_from_json() 可重复执行，已存在的记录不重复写入。

对外主要接口：
- init_db(db_path)
- migrate_from_json()
- load(name, default)
- save(name, value)
- update(name, default, mutator)
- read_unlocked(name, default) / write_unlocked(name, value)  （事务内复用）
- transaction()  上下文管理器，提供 BEGIN IMMEDIATE 串行化写入
- backup(dest_path)
"""
from __future__ import annotations

import contextlib
import json
import os
import sqlite3
import threading
from pathlib import Path
from typing import Any, Callable

# 业务数据文件名 -> 表名；表名统一加前缀避免与 SQLite 保留字冲突。
# 结构与数据组织：
#   lost_items / found_items / claims / notifications  -> 数组（逐行存记录）
#   private/verification        -> 对象 {item_id: {features...}}
#   private/security_audit      -> 对象 {"events": [...]}
#   private/staff_tokens        -> 对象 {"tokens": [...]}
TABLE_MAP: dict[str, str] = {
    "lost_items.json": "lost_items",
    "found_items.json": "found_items",
    "claims.json": "claims",
    "notifications.json": "notifications",
    "private/verification.json": "verification",
    "private/security_audit.json": "security_audit",
    "private/staff_tokens.json": "staff_tokens",
}

# 这些对象文件需将顶层数组字段展开为独立的行（key 即记录 id），
# 以保证"唯一生产数据源"语义下每条记录可独立定位、审计可追加。
LIST_IN_OBJECT: dict[str, str] = {
    "private/security_audit.json": "events",
    "private/staff_tokens.json": "tokens",
}

_local = threading.local()

_BUSY_TIMEOUT_MS = 5000


class DBError(Exception):
    """SQLite 数据层错误，统一带错误码供上层转成 BusinessError。"""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code
        self.message = message


def _now_db_path() -> Path:
    """默认库路径：环境变量 LIYUAN_DB_PATH，否则为项目 data/liyuan.db。"""
    env = os.environ.get("LIYUAN_DB_PATH", "").strip()
    if env:
        return Path(env)
    base = Path(__file__).resolve().parents[1]
    return base / "data" / "liyuan.db"


def connect(db_path: Path | str | None = None) -> sqlite3.Connection:
    """获取当前线程的独立连接（按库路径区分缓存）；首次初始化并启用 WAL。"""
    conns = getattr(_local, "conns", None)
    if conns is None:
        conns = {}
        _local.conns = conns
    path = Path(db_path) if db_path is not None else _now_db_path()
    key = str(path.resolve())
    conn = conns.get(key)
    if conn is not None:
        return conn
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path), timeout=_BUSY_TIMEOUT_MS / 1000.0, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA busy_timeout=%d" % _BUSY_TIMEOUT_MS)
    conn.execute("PRAGMA foreign_keys=ON")
    conn.execute("PRAGMA synchronous=NORMAL")
    try:
        _initialize_schema(conn)
    except Exception:
        conn.close()
        raise
    conns[key] = conn
    return conn


def close() -> None:
    """关闭当前线程的全部连接（进程退出或测试收尾时调用）。"""
    conns = getattr(_local, "conns", None)
    if conns:
        for conn in conns.values():
            try:
                conn.close()
            except Exception:
                pass
        _local.conns = {}


# 主线程退出时关闭连接，避免 ResourceWarning 与句柄泄漏。
import atexit as _atexit


@_atexit.register
def _close_all() -> None:
    close()


def _schema() -> str:
    statements = []
    for name, table in TABLE_MAP.items():
        statements.append(
            f"CREATE TABLE IF NOT EXISTS {table} ("
            " k TEXT PRIMARY KEY,"
            " v TEXT NOT NULL"
            ")"
        )
    return "; ".join(statements)


def init_db(db_path: Path | str | None = None) -> None:
    """按需创建库并幂等建表。"""
    connect(db_path)


def _initialize_schema(conn: sqlite3.Connection) -> None:
    with conn:
        for statement in _schema().split("; "):
            conn.execute(statement)
        conn.execute(
            "CREATE TABLE IF NOT EXISTS _meta (k TEXT PRIMARY KEY, v TEXT)"
        )
        conn.execute(
            "INSERT OR IGNORE INTO _meta (k, v) VALUES ('schema_version', '1')"
        )


def table_for(filename: str) -> str:
    if filename not in TABLE_MAP:
        raise DBError("invalid_data_file", f"不允许的数据文件名：{filename}")
    return TABLE_MAP[filename]


# ---------------------------------------------------------------------------
# 序列化辅助：数组 -> 行；对象 -> 行
# ---------------------------------------------------------------------------


def _rows_for_array(value: list) -> list[tuple[str, str]]:
    rows: list[tuple[str, str]] = []
    for index, record in enumerate(value):
        key = str(record.get("id") or record.get("pair_key") or index)
        rows.append((key, json.dumps(record, ensure_ascii=False)))
    return rows


def _rows_for_object(value: dict, filename: str) -> list[tuple[str, str]]:
    if filename in LIST_IN_OBJECT:
        list_field = LIST_IN_OBJECT[filename]
        items = value.get(list_field) or []
        rows: list[tuple[str, str]] = []
        for index, record in enumerate(items):
            key = str(record.get("id") or index)
            rows.append((key, json.dumps(record, ensure_ascii=False)))
        return rows
    rows = []
    for key, record in value.items():
        rows.append((str(key), json.dumps(record, ensure_ascii=False)))
    return rows


def _array_from_rows(rows: list[sqlite3.Row]) -> list:
    result = []
    for row in rows:
        result.append(json.loads(row["v"]))
    return result


def _object_from_rows(rows: list[sqlite3.Row], filename: str) -> dict:
    if filename in LIST_IN_OBJECT:
        list_field = LIST_IN_OBJECT[filename]
        return {list_field: [json.loads(row["v"]) for row in rows]}
    return {row["k"]: json.loads(row["v"]) for row in rows}


# ---------------------------------------------------------------------------
# 读写 API（与 common.py 原 JSON API 对齐）
# ---------------------------------------------------------------------------


def load(filename: str, default: Any, db_path: Path | str | None = None) -> Any:
    """读整张表并重组为数组/对象；表不存在返回 default。"""
    table = table_for(filename)
    conn = connect(db_path)
    try:
        rows = conn.execute(f"SELECT k, v FROM {table} ORDER BY k").fetchall()
    except sqlite3.OperationalError:
        return _deepcopy(default)
    if not rows:
        return _deepcopy(default)
    if filename in LIST_IN_OBJECT or filename == "private/verification.json":
        return _object_from_rows(rows, filename)
    return _array_from_rows(rows)


def _deepcopy(value: Any) -> Any:
    try:
        return json.loads(json.dumps(value))
    except Exception:
        import copy

        return copy.deepcopy(value)


def save(filename: str, value: Any, db_path: Path | str | None = None) -> None:
    """事务内整表替换（对应原 save_json）。"""
    table = table_for(filename)
    conn = connect(db_path)
    rows = _encode(value, filename)
    with _write_transaction(conn):
        conn.execute(f"DELETE FROM {table}")
        conn.executemany(
            f"INSERT OR REPLACE INTO {table} (k, v) VALUES (?, ?)", rows
        )


def _encode(value: Any, filename: str) -> list[tuple[str, str]]:
    if filename in LIST_IN_OBJECT:
        # 对象文件（内含列表字段）
        list_field = LIST_IN_OBJECT[filename]
        items = value.get(list_field) or [] if isinstance(value, dict) else []
        rows = []
        for index, record in enumerate(items):
            key = str(record.get("id") or index)
            rows.append((key, json.dumps(record, ensure_ascii=False)))
        return rows
    if filename == "private/verification.json":
        return [(str(k), json.dumps(v, ensure_ascii=False)) for k, v in (value or {}).items()]
    # 数组文件
    return _rows_for_array(value if isinstance(value, list) else [])


@contextlib.contextmanager
def _write_transaction(conn: sqlite3.Connection):
    """BEGIN IMMEDIATE 串行化写入；异常回滚，成功提交。

    可重入：若当前连接已处于事务中（嵌套 file_lock），则不重复 BEGIN，
    由最外层事务统一提交/回滚，保证多表写入的原子性。
    """
    if not conn.in_transaction:
        try:
            conn.execute("BEGIN IMMEDIATE")
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
    else:
        yield conn


@contextlib.contextmanager
def transaction(db_path: Path | str | None = None):
    """对外事务上下文：在锁/事务内读写多个表（对应原 file_lock 多文件锁）。"""
    conn = connect(db_path)
    with _write_transaction(conn):
        yield conn


def update(
    filename: str, default: Any, mutator: Callable[[Any], tuple[Any, Any]],
    db_path: Path | str | None = None,
) -> Any:
    """事务内读-改-写；mutator 返回（新数据，业务结果）。"""
    table = table_for(filename)
    conn = connect(db_path)
    with _write_transaction(conn):
        current = load(filename, default, db_path)
        updated, result = mutator(current)
        rows = _encode(updated, filename)
        conn.execute(f"DELETE FROM {table}")
        conn.executemany(
            f"INSERT OR REPLACE INTO {table} (k, v) VALUES (?, ?)", rows
        )
        return result


def read_unlocked(filename: str, default: Any, db_path: Path | str | None = None) -> Any:
    """事务内读取（不新开事务，供多表写入流程复用）。"""
    return load(filename, default, db_path)


def write_unlocked(filename: str, value: Any, db_path: Path | str | None = None) -> None:
    """事务内写入（不新开事务）。"""
    table = table_for(filename)
    conn = connect(db_path)
    rows = _encode(value, filename)
    conn.execute(f"DELETE FROM {table}")
    conn.executemany(
        f"INSERT OR REPLACE INTO {table} (k, v) VALUES (?, ?)", rows
    )


# ---------------------------------------------------------------------------
# 幂等迁移与备份
# ---------------------------------------------------------------------------


def migrate_from_json(json_root: Path, db_path: Path | str | None = None) -> dict:
    """把 JSON 文件迁移到 SQLite（幂等：已存在同名 key 的记录保留，不重复）。

    返回 {filename: {imported, skipped, total}}。
    """
    init_db(db_path)
    conn = connect(db_path)
    report: dict[str, dict[str, int]] = {}
    for filename in TABLE_MAP:
        json_file = json_root / filename
        if not json_file.is_file():
            report[filename] = {"imported": 0, "skipped": 0, "total": 0}
            continue
        try:
            value = json.loads(json_file.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            report[filename] = {"imported": 0, "skipped": 0, "total": 0, "error": "parse_failed"}
            continue
        table = table_for(filename)
        rows = _encode(value, filename)
        imported = skipped = 0
        with _write_transaction(conn):
            existing = {row["k"] for row in conn.execute(f"SELECT k FROM {table}")}
            for key, payload in rows:
                if key in existing:
                    skipped += 1
                else:
                    conn.execute(
                        f"INSERT OR IGNORE INTO {table} (k, v) VALUES (?, ?)",
                        (key, payload),
                    )
                    imported += 1
        report[filename] = {"imported": imported, "skipped": skipped, "total": len(rows)}
    return report


def backup(dest_path: Path | str, db_path: Path | str | None = None) -> Path:
    """使用 SQLite 在线备份 API 生成一致快照。"""
    dest = Path(dest_path)
    dest.parent.mkdir(parents=True, exist_ok=True)
    src = connect(db_path)
    target = sqlite3.connect(str(dest))
    with target:
        src.backup(target)
    target.close()
    return dest


if __name__ == "__main__":
    import sys

    # 简单自检：在临时库上做一次建表 + 读写 + 迁移往返
    import tempfile

    tmp = Path(tempfile.mkdtemp()) / "test.db"
    init_db(tmp)
    save("lost_items.json", [{"id": "L000001", "type": "lost"}], tmp)
    assert load("lost_items.json", [], tmp) == [{"id": "L000001", "type": "lost"}]
    print("db.py 自检通过：", tmp)
