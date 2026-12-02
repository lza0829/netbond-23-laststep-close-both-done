"""末步×关闸 交错权威裁决。

分叉钉死：同一「末步握手 × 关闸」重叠窗里，入网成败只听一个权威——
配网规 join_rules.overlap_authority（听关闸 / 听握手，默认听关闸）。
每笔交错落一行 overlap_verdicts，只插不改，不许事后改口。

序列化：db_immediate() 的 BEGIN IMMEDIATE 单写者锁，握关两条请求排先后；
裁决只看权威，不看落锁先后，所以「同时落」与两种先后序同结论。

水位：开闸时快照 pre_join_state / pre_lamp；作废与打回按快照退回；
半截失败（夹具注错）整事务回滚，交错前水位分毫不动。
"""
from __future__ import annotations
import sqlite3
from app.services.common import now_iso, now_iso_ms

FINAL_STEP = 3  # 握手满三步为末步


class InjectedFault(Exception):
    """夹具专用注错：模拟交错做到一半失败，验证整体回滚。"""


def checkpoint(inject: str | None, point: str) -> None:
    if inject and inject == point:
        raise InjectedFault(f"夹具注错@{point}")


def get_rules(conn: sqlite3.Connection) -> sqlite3.Row:
    return conn.execute("SELECT * FROM join_rules WHERE id=1").fetchone()


def get_authority(conn: sqlite3.Connection) -> str:
    rules = get_rules(conn)
    return rules["overlap_authority"] if rules and rules["overlap_authority"] else "听关闸"


def record_receipt(conn: sqlite3.Connection, session_id: int, kind: str, role: str, detail: str = "") -> tuple[int, str]:
    """落一笔回执（末步回执/关闸回执），毫秒级时间戳，并投影进核读廊。"""
    at = now_iso_ms()
    cur = conn.execute(
        "INSERT INTO overlap_receipts(session_id, kind, role, at, detail) VALUES (?,?,?,?,?)",
        (session_id, kind, role, at, detail),
    )
    rid = cur.lastrowid
    conn.execute(
        "INSERT INTO verify_proj(kind, ref_id, projection, at) VALUES (?,?,?,?)",
        ("回执", rid, f"{kind}·{role}·会话{session_id}", at),
    )
    return rid, at


def latest_receipt(conn: sqlite3.Connection, session_id: int, kind: str) -> sqlite3.Row | None:
    return conn.execute(
        "SELECT * FROM overlap_receipts WHERE session_id=? AND kind=? ORDER BY id DESC LIMIT 1",
        (session_id, kind),
    ).fetchone()


def latest_verdict(conn: sqlite3.Connection, session_id: int) -> sqlite3.Row | None:
    return conn.execute(
        "SELECT * FROM overlap_verdicts WHERE session_id=? ORDER BY id DESC LIMIT 1",
        (session_id,),
    ).fetchone()


def write_verdict(
    conn: sqlite3.Connection,
    s: sqlite3.Row,
    *,
    authority: str,
    ordering: str,
    winner: str,
    verdict: str,
    step_receipt_at: str | None,
    close_receipt_at: str | None,
    close_role: str,
    cred_fate: str,
    detail: str = "",
) -> tuple[int, str]:
    """落唯一权威裁决行（只插不改），并在核读廊留交错行投影。"""
    at = now_iso_ms()
    cur = conn.execute(
        """INSERT INTO overlap_verdicts(
             session_id, device_id, authority, ordering,
             step_receipt_at, close_receipt_at,
             winner, verdict, cred_fate, close_role, at, detail
           ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)""",
        (
            s["id"], s["device_id"], authority, ordering,
            step_receipt_at, close_receipt_at,
            winner, verdict, cred_fate, close_role, at, detail,
        ),
    )
    vid = cur.lastrowid
    conn.execute(
        "INSERT INTO verify_proj(kind, ref_id, projection, at) VALUES (?,?,?,?)",
        ("交错", vid, f"{authority}·{winner}胜·{verdict}·{ordering}·会话{s['id']}", at),
    )
    return vid, at


def complete_join(conn: sqlite3.Connection, s: sqlite3.Row, inject: str | None = None) -> None:
    """末步满步：会话入网、设备入网、灯亮。注错点用于半截回滚验证。"""
    conn.execute(
        "UPDATE join_sessions SET status='已入网', closed_at=?, detail=? WHERE id=?",
        (now_iso(), "握手满三步", s["id"]),
    )
    checkpoint(inject, "会话入网后")
    conn.execute("UPDATE devices SET join_state='已入网' WHERE id=?", (s["device_id"],))
    checkpoint(inject, "设备入网后")
    lamp = conn.execute("SELECT id FROM online_lamps WHERE device_id=?", (s["device_id"],)).fetchone()
    if lamp:
        conn.execute("UPDATE online_lamps SET lamp='亮', updated_at=? WHERE device_id=?", (now_iso(), s["device_id"]))
    else:
        conn.execute("INSERT INTO online_lamps(device_id, lamp, updated_at) VALUES (?,?,?)", (s["device_id"], "亮", now_iso()))
    checkpoint(inject, "灯亮后")
    conn.execute(
        "INSERT INTO verify_proj(kind, ref_id, projection, at) VALUES (?,?,?,?)",
        ("在线", s["device_id"], "亮·握手满步", now_iso()),
    )


def void_session(conn: sqlite3.Connection, s: sqlite3.Row, rules: sqlite3.Row, *, inject: str | None = None, note: str) -> str:
    """关闸作废/打回：收回凭证、设备与灯退回交错前水位、会话收口、留回退痕。

    返回凭证命运（收回凭证 / 废标留行），供裁决行落账。
    """
    kind = rules["rollback_default"] if rules else "收回凭证"
    if kind == "收回凭证":
        conn.execute(
            "UPDATE credentials SET status='已收回', revoked_at=? WHERE session_id=? AND status='有效'",
            (now_iso(), s["id"]),
        )
    else:
        conn.execute(
            "UPDATE credentials SET status='废标留行' WHERE session_id=? AND status='有效'",
            (s["id"],),
        )
    checkpoint(inject, "收回凭证后")
    pre_state = s["pre_join_state"] if "pre_join_state" in s.keys() and s["pre_join_state"] else "待入网"
    conn.execute(
        "UPDATE devices SET join_state=? WHERE id=? AND join_state!='已撤'",
        (pre_state, s["device_id"]),
    )
    checkpoint(inject, "设备回水后")
    pre_lamp = s["pre_lamp"] if "pre_lamp" in s.keys() and s["pre_lamp"] else "熄"
    lamp = conn.execute("SELECT id FROM online_lamps WHERE device_id=?", (s["device_id"],)).fetchone()
    if lamp:
        conn.execute("UPDATE online_lamps SET lamp=?, updated_at=? WHERE device_id=?", (pre_lamp, now_iso(), s["device_id"]))
    else:
        conn.execute("INSERT INTO online_lamps(device_id, lamp, updated_at) VALUES (?,?,?)", (s["device_id"], pre_lamp, now_iso()))
    checkpoint(inject, "灯回水后")
    conn.execute(
        "INSERT INTO rollback_marks(session_id, kind, at, note) VALUES (?,?,?,?)",
        (s["id"], kind, now_iso(), note),
    )
    conn.execute(
        "UPDATE join_sessions SET status='已关闸', closed_at=?, detail=? WHERE id=?",
        (now_iso(), f"交错作废·{kind}", s["id"]),
    )
    checkpoint(inject, "会话收口后")
    conn.execute(
        "INSERT INTO verify_proj(kind, ref_id, projection, at) VALUES (?,?,?,?)",
        ("回退", s["id"], f"{kind}·{note}", now_iso()),
    )
    return kind
