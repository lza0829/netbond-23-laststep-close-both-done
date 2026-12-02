from __future__ import annotations
from fastapi import APIRouter, HTTPException
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from app.db import db, db_immediate
from app.services.common import now_iso, row_dict
from app.services.overlap import (
    FINAL_STEP,
    InjectedFault,
    complete_join,
    get_authority,
    latest_receipt,
    latest_verdict,
    record_receipt,
    write_verdict,
)

router = APIRouter(tags=["握手轨"])


class StepIn(BaseModel):
    session_id: int
    ok: bool = True
    detail: str | None = None
    inject_fail_at: str | None = None  # 夹具专用：半截注错点


@router.get("/握手轨")
def list_steps():
    with db() as conn:
        return [row_dict(r) for r in conn.execute("SELECT * FROM handshake_steps ORDER BY id DESC").fetchall()]


@router.post("/握手轨/推进一步")
def advance(body: StepIn):
    try:
        with db_immediate() as conn:
            s = conn.execute("SELECT * FROM join_sessions WHERE id=?", (body.session_id,)).fetchone()
            if not s:
                raise HTTPException(404, "会话不存在")
            if s["status"] in ("已关闸", "已回退"):
                # 交错败方迟到：会话已被关闸裁决作废，末步只配留一笔「被拒」回执
                v = latest_verdict(conn, s["id"])
                if v and v["winner"] == "关闸":
                    record_receipt(conn, s["id"], "末步回执", "被拒", f"裁决#{v['id']}已作废会话")
                    return JSONResponse(
                        status_code=409,
                        content={"detail": f"会话已被交错裁决#{v['id']}作废，末步被拒", "verdict_id": v["id"]},
                    )
                raise HTTPException(409, "会话不可握手")
            if s["status"] == "已入网":
                raise HTTPException(409, "会话已入网，无可推步")
            if s["status"] == "握手失败":
                raise HTTPException(409, "会话握手失败，不可推步")
            n = conn.execute(
                "SELECT COALESCE(MAX(step_no),0)+1 AS n FROM handshake_steps WHERE session_id=?",
                (body.session_id,),
            ).fetchone()["n"]
            result = "通过" if body.ok else "失败"
            cur = conn.execute(
                "INSERT INTO handshake_steps(session_id, step_no, result, at, detail) VALUES (?,?,?,?,?)",
                (body.session_id, n, result, now_iso(), body.detail or ""),
            )
            if not body.ok:
                conn.execute(
                    "UPDATE join_sessions SET status='握手失败', detail=? WHERE id=?",
                    (f"第{n}步失败", body.session_id),
                )
            elif n >= FINAL_STEP:
                from app.services.peer_touch import propagate_session_touch
                propagate_session_touch(conn, s)
                # 末步满步：与关闸同一把写锁，交错在此裁决
                authority = get_authority(conn)
                complete_join(conn, s, inject=body.inject_fail_at)
                close_rec = latest_receipt(conn, s["id"], "关闸回执")
                if close_rec and close_rec["role"] == "旁证":
                    # 听握手·关先握后：关闸回执早已记为旁证，末步满步即唯一权威
                    _, step_at = record_receipt(conn, s["id"], "末步回执", "主裁", "握手满步·听握手")
                    vid, _ = write_verdict(
                        conn, s,
                        authority=authority, ordering="关先握后", winner="握手", verdict="已入网",
                        step_receipt_at=step_at, close_receipt_at=close_rec["at"],
                        close_role="旁证", cred_fate="凭证保有效",
                        detail="关闸回执仅作旁证，入网以末步回执为准",
                    )
                    row = row_dict(conn.execute("SELECT * FROM handshake_steps WHERE id=?", (cur.lastrowid,)).fetchone())
                    return {**row, "交错裁决": vid}
                record_receipt(conn, s["id"], "末步回执", "满步", "握手满步·无交错")
            else:
                conn.execute(
                    "UPDATE join_sessions SET status='握手中', detail=? WHERE id=?",
                    (f"已至第{n}步", body.session_id),
                )
            return row_dict(conn.execute("SELECT * FROM handshake_steps WHERE id=?", (cur.lastrowid,)).fetchone())
    except InjectedFault as e:
        # 半截失败：事务已整体回滚，水位回到交错前
        return JSONResponse(status_code=500, content={"detail": str(e), "注错": True, "水位": "已回交错前"})
