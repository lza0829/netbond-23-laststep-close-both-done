from __future__ import annotations
from fastapi import APIRouter, HTTPException
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from app.db import db, db_immediate
from app.services.common import now_iso, row_dict
from app.services.overlap import (
    InjectedFault,
    get_authority,
    get_rules,
    latest_receipt,
    latest_verdict,
    record_receipt,
    void_session,
    write_verdict,
)

router = APIRouter(tags=["配网闸"])


class OpenIn(BaseModel):
    device_id: int
    window_sec: int | None = None


class CloseIn(BaseModel):
    inject_fail_at: str | None = None  # 夹具专用：半截注错点


@router.get("/配网闸")
def list_sessions():
    with db() as conn:
        rows = conn.execute("SELECT * FROM join_sessions ORDER BY id DESC").fetchall()
        return [row_dict(r) for r in rows]


@router.post("/配网闸/开闸")
def open_session(body: OpenIn):
    with db() as conn:
        d = conn.execute("SELECT * FROM devices WHERE id=?", (body.device_id,)).fetchone()
        if not d:
            raise HTTPException(404, "设备不存在")
        if d["join_state"] == "已撤":
            raise HTTPException(409, "已撤设备不可开闸")
        rules = conn.execute("SELECT * FROM join_rules WHERE id=1").fetchone()
        contend = rules["contend"] if rules else "互斥拒开"
        existing = conn.execute(
            "SELECT id FROM join_sessions WHERE device_id=? AND status IN ('开闸中','握手中')",
            (body.device_id,),
        ).fetchone()
        if existing and contend == "互斥拒开":
            raise HTTPException(409, "已有开闸会话，互斥拒开")
        win = body.window_sec or (rules["window_sec"] if rules else 120)
        # 交错前水位快照：作废/打回按此退回
        lamp = conn.execute("SELECT lamp FROM online_lamps WHERE device_id=?", (body.device_id,)).fetchone()
        cur = conn.execute(
            """INSERT INTO join_sessions(device_id, status, window_sec, opened_at, detail, pre_join_state, pre_lamp)
               VALUES (?,?,?,?,?,?,?)""",
            (body.device_id, "开闸中", win, now_iso(), "配网窗已开", d["join_state"], lamp["lamp"] if lamp else None),
        )
        sid = cur.lastrowid
        conn.execute(
            "INSERT INTO verify_proj(kind, ref_id, projection, at) VALUES (?,?,?,?)",
            ("会话", sid, f"开闸中·窗{win}s", now_iso()),
        )
        return row_dict(conn.execute("SELECT * FROM join_sessions WHERE id=?", (sid,)).fetchone())


@router.post("/配网闸/{session_id}/关闸")
def close_session(session_id: int, body: CloseIn | None = None):
    inject = body.inject_fail_at if body else None
    try:
        with db_immediate() as conn:
            s = conn.execute("SELECT * FROM join_sessions WHERE id=?", (session_id,)).fetchone()
            if not s:
                raise HTTPException(404, "会话不存在")
            if s["status"] in ("已关闸", "已回退"):
                raise HTTPException(409, "会话已收口")
            if latest_verdict(conn, session_id):
                raise HTTPException(409, "会话已有交错裁决，不许事后改口")
            authority = get_authority(conn)
            rules = get_rules(conn)
            # 关闸落点只认路径上的本会话 s（其设备为 s["device_id"]）：
            # 关闸回执、裁决、凭证、在线灯、回退痕都挂这同一个会话/设备，
            # 不查找、不改写任何别的设备的会话——一拍只改一台，回执号必须能指到被改的那台。

            if s["status"] == "握手中":
                # 交错：末步在途，关闸与末步撞窗
                if authority == "听关闸":
                    _, close_at = record_receipt(conn, session_id, "关闸回执", "主裁", "交错·听关闸·作废会话")
                    fate = void_session(conn, s, rules, inject=inject, note="关闸作废·交错主裁")
                    vid, _ = write_verdict(
                        conn, s,
                        authority=authority, ordering="关先握后", winner="关闸", verdict="作废",
                        step_receipt_at=None, close_receipt_at=close_at,
                        close_role="主裁", cred_fate=fate,
                        detail="末步在途被关闸作废，末步再到只记被拒",
                    )
                    row = row_dict(conn.execute("SELECT * FROM join_sessions WHERE id=?", (session_id,)).fetchone())
                    return {**row, "交错裁决": vid}
                # 听握手：关闸只记旁证，闸不闭，等末步满步
                record_receipt(conn, session_id, "关闸回执", "旁证", "交错·听握手·闸仍开")
                row = row_dict(conn.execute("SELECT * FROM join_sessions WHERE id=?", (session_id,)).fetchone())
                return {**row, "关闸回执": "旁证", "说明": "听握手：关闸仅记旁证，会话仍握手中，待末步裁决"}

            if s["status"] == "已入网":
                step_rec = latest_receipt(conn, session_id, "末步回执")
                step_at = step_rec["at"] if step_rec else None
                if authority == "听关闸":
                    # 握先关后·听关闸：打回入网，退回交错前水位
                    _, close_at = record_receipt(conn, session_id, "关闸回执", "主裁", "交错·听关闸·打回入网")
                    fate = void_session(conn, s, rules, inject=inject, note="关闸打回·交错主裁")
                    vid, _ = write_verdict(
                        conn, s,
                        authority=authority, ordering="握先关后", winner="关闸", verdict="作废",
                        step_receipt_at=step_at, close_receipt_at=close_at,
                        close_role="主裁", cred_fate=fate,
                        detail="满步已入网被关闸打回，水位退回交错前",
                    )
                    row = row_dict(conn.execute("SELECT * FROM join_sessions WHERE id=?", (session_id,)).fetchone())
                    return {**row, "交错裁决": vid}
                # 握先关后·听握手：关闸回执只记旁证，入网不动
                _, close_at = record_receipt(conn, session_id, "关闸回执", "旁证", "交错·听握手·已入网")
                vid, _ = write_verdict(
                    conn, s,
                    authority=authority, ordering="握先关后", winner="握手", verdict="已入网",
                    step_receipt_at=step_at, close_receipt_at=close_at,
                    close_role="旁证", cred_fate="凭证保有效",
                    detail="关闸回执仅作旁证，入网以末步回执为准",
                )
                return JSONResponse(
                    status_code=409,
                    content={"detail": "会话已入网：关闸回执仅记旁证，不作废", "verdict_id": vid, "关闸回执": "旁证"},
                )

            # 开闸中 / 握手失败：无末步交错，空闲关闸——不是交错权威，不落裁决
            record_receipt(conn, session_id, "关闸回执", "空闲关闸", "无末步交错·非权威")
            conn.execute(
                "UPDATE join_sessions SET status='已关闸', closed_at=? WHERE id=?",
                (now_iso(), session_id),
            )
            row = row_dict(conn.execute("SELECT * FROM join_sessions WHERE id=?", (session_id,)).fetchone())
            return {**row, "关闸回执": "空闲关闸", "说明": "无末步交错，空闲关闸不入交错账"}
    except InjectedFault as e:
        # 半截失败：事务已整体回滚，水位回到交错前
        return JSONResponse(status_code=500, content={"detail": str(e), "注错": True, "水位": "已回交错前"})
