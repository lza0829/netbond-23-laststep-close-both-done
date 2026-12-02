from __future__ import annotations
from fastapi import APIRouter
from app.db import db
from app.services.common import now_iso_ms, row_dict

router = APIRouter(tags=["核读廊"])


@router.get("/核读廊")
def list_proj():
    with db() as conn:
        return [row_dict(r) for r in conn.execute("SELECT * FROM verify_proj ORDER BY id DESC LIMIT 80").fetchall()]


@router.get("/核读廊/摘要")
def summary():
    with db() as conn:
        devices = conn.execute("SELECT COUNT(*) AS c FROM devices WHERE join_state!='已撤'").fetchone()["c"]
        open_s = conn.execute(
            "SELECT COUNT(*) AS c FROM join_sessions WHERE status IN ('开闸中','握手中')"
        ).fetchone()["c"]
        valid_c = conn.execute("SELECT COUNT(*) AS c FROM credentials WHERE status='有效'").fetchone()["c"]
        lit = conn.execute("SELECT COUNT(*) AS c FROM online_lamps WHERE lamp='亮'").fetchone()["c"]
        return {
            "在册设备": devices,
            "开闸中会话": open_s,
            "有效凭证": valid_c,
            "在线灯亮": lit,
        }


@router.get("/核读廊/交错行")
def overlap_rows():
    """交错行：每笔裁决连同冲突双方回执，一次读出。"""
    with db() as conn:
        verdicts = conn.execute("SELECT * FROM overlap_verdicts ORDER BY id DESC").fetchall()
        rows = []
        for v in verdicts:
            receipts = conn.execute(
                "SELECT * FROM overlap_receipts WHERE session_id=? ORDER BY id", (v["session_id"],)
            ).fetchall()
            parties = [f"{r['kind']}#{r['id']}@{r['at']}({r['role']})" for r in receipts]
            rows.append({**row_dict(v), "冲突双方": parties, "回执": [row_dict(r) for r in receipts]})
        return rows


@router.get("/核读廊/回执")
def list_receipts(session_id: int | None = None):
    """回执底账：末步/关闸回执逐笔列出。

    每条回执都带自己的 session_id——这是落点指认的凭据：
    回执会话号 → join_sessions.device_id → 在线灯/凭证/裁决必须指向同一台。
    """
    with db() as conn:
        if session_id is None:
            rows = conn.execute(
                "SELECT * FROM overlap_receipts ORDER BY id DESC LIMIT 200"
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM overlap_receipts WHERE session_id=? ORDER BY id",
                (session_id,),
            ).fetchall()
        return [row_dict(r) for r in rows]


@router.get("/核读廊/对拍")
def cross_check():
    """入网态对拍：同一次刷新里联核待入网册、在线灯、凭证匣、会话、裁决。

    脏行即半截脏态：任何一处对不上都在这里翻出来。
    """
    with db() as conn:
        dirty = []
        rows = []
        devices = conn.execute("SELECT * FROM devices WHERE join_state!='已撤' ORDER BY id").fetchall()
        for d in devices:
            did = d["id"]
            lamp_row = conn.execute("SELECT * FROM online_lamps WHERE device_id=?", (did,)).fetchone()
            lamp = lamp_row["lamp"] if lamp_row else "无灯行"
            sessions = conn.execute(
                "SELECT id, status FROM join_sessions WHERE device_id=? ORDER BY id", (did,)
            ).fetchall()
            creds = conn.execute(
                "SELECT id, session_id, status FROM credentials WHERE device_id=? AND status='有效' ORDER BY id",
                (did,),
            ).fetchall()
            verdict = conn.execute(
                """SELECT v.* FROM overlap_verdicts v
                   JOIN join_sessions s ON s.id = v.session_id
                   WHERE v.device_id=? ORDER BY v.id DESC LIMIT 1""",
                (did,),
            ).fetchone()
            joined_sessions = [s for s in sessions if s["status"] == "已入网"]
            open_sessions = [s for s in sessions if s["status"] in ("开闸中", "握手中")]
            state = d["join_state"]
            if state == "已入网":
                if lamp != "亮":
                    dirty.append(f"设备{did} 已入网但灯={lamp}")
                if not creds:
                    dirty.append(f"设备{did} 已入网但无有效凭证")
                if not joined_sessions:
                    dirty.append(f"设备{did} 已入网但无已入网会话")
            if state == "待入网":
                if lamp == "亮":
                    dirty.append(f"设备{did} 待入网但灯亮")
                if creds and not open_sessions:
                    dirty.append(f"设备{did} 待入网却有悬空有效凭证#{','.join(str(c['id']) for c in creds)}（无开闸会话）")
            for c in creds:
                if c["session_id"] is not None:
                    cs = conn.execute("SELECT status FROM join_sessions WHERE id=?", (c["session_id"],)).fetchone()
                    if cs and cs["status"] in ("已关闸", "已回退", "握手失败"):
                        dirty.append(f"凭证#{c['id']} 有效却挂在{cs['status']}会话{c['session_id']}")
            if verdict:
                if verdict["verdict"] == "作废" and state == "已入网":
                    dirty.append(f"设备{did} 裁决#{verdict['id']}作废却仍已入网")
                if verdict["verdict"] == "已入网" and state != "已入网":
                    dirty.append(f"设备{did} 裁决#{verdict['id']}已入网却仍是{state}")
            rows.append({
                "设备": did,
                "入网态": state,
                "灯": lamp,
                "会话": [f"{s['id']}:{s['status']}" for s in sessions],
                "有效凭证": [f"#{c['id']}(会话{c['session_id']})" for c in creds],
                "最新裁决": (f"#{verdict['id']} {verdict['verdict']}·{verdict['authority']}" if verdict else None),
            })
        return {"刷新时刻": now_iso_ms(), "干净": not dirty, "脏行": dirty, "设备对拍": rows}
