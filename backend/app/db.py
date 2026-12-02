from __future__ import annotations
import sqlite3
from contextlib import contextmanager
from app.config import DB_PATH


def connect() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_PATH, check_same_thread=False, timeout=30)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA busy_timeout=30000")
    return conn


@contextmanager
def db():
    conn = connect()
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


@contextmanager
def db_immediate():
    """交错串行化：BEGIN IMMEDIATE 先抢写锁，末步与关闸共用一把锁。

    握关对敲的两条请求在此被排成先后，谁后进门谁看到对方已落库的回执，
    再按配网规里的唯一权威裁决——裁决结果不依赖落锁先后。
    """
    conn = sqlite3.connect(DB_PATH, check_same_thread=False, timeout=30, isolation_level=None)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA busy_timeout=30000")
    try:
        conn.execute("BEGIN IMMEDIATE")
        yield conn
        conn.execute("COMMIT")
    except Exception:
        conn.execute("ROLLBACK")
        raise
    finally:
        conn.close()


def _ensure_column(conn: sqlite3.Connection, table: str, column: str, ddl: str) -> None:
    cols = [r["name"] for r in conn.execute(f"PRAGMA table_info({table})").fetchall()]
    if column not in cols:
        conn.execute(f"ALTER TABLE {table} ADD COLUMN {ddl}")


def migrate(conn: sqlite3.Connection) -> None:
    # 交错前水位：开闸时快照设备入网态与灯态，作废/打回按此退回
    _ensure_column(conn, "join_sessions", "pre_join_state", "pre_join_state TEXT")
    _ensure_column(conn, "join_sessions", "pre_lamp", "pre_lamp TEXT")
    # 交错权威：同一重叠窗只此一个权威，默认听关闸（fail-closed）
    _ensure_column(conn, "join_rules", "overlap_authority", "overlap_authority TEXT NOT NULL DEFAULT '听关闸'")


def init_schema(conn: sqlite3.Connection) -> None:
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS devices (
          id INTEGER PRIMARY KEY,
          name TEXT NOT NULL,
          serial TEXT NOT NULL UNIQUE,
          join_state TEXT NOT NULL DEFAULT '待入网',
          note TEXT
        );
        CREATE TABLE IF NOT EXISTS join_sessions (
          id INTEGER PRIMARY KEY,
          device_id INTEGER NOT NULL,
          status TEXT NOT NULL DEFAULT '开闸中',
          window_sec INTEGER NOT NULL DEFAULT 120,
          opened_at TEXT NOT NULL,
          closed_at TEXT,
          detail TEXT,
          FOREIGN KEY(device_id) REFERENCES devices(id)
        );
        CREATE TABLE IF NOT EXISTS credentials (
          id INTEGER PRIMARY KEY,
          device_id INTEGER NOT NULL,
          session_id INTEGER,
          ssid TEXT NOT NULL,
          token_ver INTEGER NOT NULL DEFAULT 1,
          status TEXT NOT NULL DEFAULT '有效',
          issued_at TEXT NOT NULL,
          revoked_at TEXT,
          FOREIGN KEY(device_id) REFERENCES devices(id),
          FOREIGN KEY(session_id) REFERENCES join_sessions(id)
        );
        CREATE TABLE IF NOT EXISTS handshake_steps (
          id INTEGER PRIMARY KEY,
          session_id INTEGER NOT NULL,
          step_no INTEGER NOT NULL,
          result TEXT NOT NULL,
          at TEXT NOT NULL,
          detail TEXT,
          FOREIGN KEY(session_id) REFERENCES join_sessions(id)
        );
        CREATE TABLE IF NOT EXISTS rollback_marks (
          id INTEGER PRIMARY KEY,
          session_id INTEGER NOT NULL,
          kind TEXT NOT NULL,
          at TEXT NOT NULL,
          note TEXT,
          FOREIGN KEY(session_id) REFERENCES join_sessions(id)
        );
        CREATE TABLE IF NOT EXISTS online_lamps (
          id INTEGER PRIMARY KEY,
          device_id INTEGER NOT NULL UNIQUE,
          lamp TEXT NOT NULL DEFAULT '熄',
          updated_at TEXT NOT NULL,
          FOREIGN KEY(device_id) REFERENCES devices(id)
        );
        CREATE TABLE IF NOT EXISTS rotate_jobs (
          id INTEGER PRIMARY KEY,
          device_id INTEGER NOT NULL,
          old_cred_id INTEGER,
          new_cred_id INTEGER,
          status TEXT NOT NULL DEFAULT '在途',
          at TEXT NOT NULL,
          detail TEXT,
          FOREIGN KEY(device_id) REFERENCES devices(id)
        );
        CREATE TABLE IF NOT EXISTS verify_proj (
          id INTEGER PRIMARY KEY,
          kind TEXT NOT NULL,
          ref_id INTEGER NOT NULL,
          projection TEXT NOT NULL,
          at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS join_rules (
          id INTEGER PRIMARY KEY CHECK (id = 1),
          window_sec INTEGER NOT NULL DEFAULT 120,
          contend TEXT NOT NULL DEFAULT '互斥拒开',
          rollback_default TEXT NOT NULL DEFAULT '收回凭证',
          rotate_policy TEXT NOT NULL DEFAULT '旧证即废',
          overlap_authority TEXT NOT NULL DEFAULT '听关闸'
        );
        CREATE TABLE IF NOT EXISTS overlap_receipts (
          id INTEGER PRIMARY KEY,
          session_id INTEGER NOT NULL,
          kind TEXT NOT NULL,
          role TEXT NOT NULL,
          at TEXT NOT NULL,
          detail TEXT,
          FOREIGN KEY(session_id) REFERENCES join_sessions(id)
        );
        CREATE TABLE IF NOT EXISTS overlap_verdicts (
          id INTEGER PRIMARY KEY,
          session_id INTEGER NOT NULL,
          device_id INTEGER NOT NULL,
          authority TEXT NOT NULL,
          ordering TEXT NOT NULL,
          step_receipt_at TEXT,
          close_receipt_at TEXT,
          winner TEXT NOT NULL,
          verdict TEXT NOT NULL,
          cred_fate TEXT,
          close_role TEXT,
          at TEXT NOT NULL,
          detail TEXT,
          FOREIGN KEY(session_id) REFERENCES join_sessions(id)
        );
        """
    )
    migrate(conn)
