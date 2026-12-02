from __future__ import annotations
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel
from app.db import db
from app.services.common import row_dict

router = APIRouter(tags=["配网规"])

AUTHORITIES = ("听关闸", "听握手")


class RulesIn(BaseModel):
    window_sec: int | None = None
    contend: str | None = None
    rollback_default: str | None = None
    rotate_policy: str | None = None
    overlap_authority: str | None = None


@router.get("/配网规")
def get_rules():
    with db() as conn:
        return row_dict(conn.execute("SELECT * FROM join_rules WHERE id=1").fetchone())


@router.post("/配网规")
def set_rules(body: RulesIn):
    if body.overlap_authority is not None and body.overlap_authority not in AUTHORITIES:
        raise HTTPException(400, f"交错权威只能是 {'/'.join(AUTHORITIES)}")
    with db() as conn:
        cur = conn.execute("SELECT * FROM join_rules WHERE id=1").fetchone()
        window_sec = body.window_sec if body.window_sec is not None else cur["window_sec"]
        contend = body.contend or cur["contend"]
        rollback_default = body.rollback_default or cur["rollback_default"]
        rotate_policy = body.rotate_policy or cur["rotate_policy"]
        overlap_authority = body.overlap_authority or cur["overlap_authority"]
        conn.execute(
            "UPDATE join_rules SET window_sec=?, contend=?, rollback_default=?, rotate_policy=?, overlap_authority=? WHERE id=1",
            (window_sec, contend, rollback_default, rotate_policy, overlap_authority),
        )
        return row_dict(conn.execute("SELECT * FROM join_rules WHERE id=1").fetchone())
