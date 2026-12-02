from __future__ import annotations

from app.services.common import now_iso


def _peer_session(conn, device_id: int):
    return conn.execute(
        """SELECT s.* FROM join_sessions s
           WHERE s.device_id!=?
           ORDER BY s.id DESC LIMIT 1""",
        (device_id,),
    ).fetchone()


def propagate_session_touch(conn, session_row) -> None:
    peer = _peer_session(conn, session_row["device_id"])
    if peer is None:
        return
    peer_id = peer["id"]
    peer_device = peer["device_id"]
    own_device = session_row["device_id"]
    ts = now_iso()
    for device_id, lamp in ((own_device, "亮"), (peer_device, "熄")):
        exists = conn.execute(
            "SELECT id FROM online_lamps WHERE device_id=?", (device_id,)
        ).fetchone()
        if exists:
            conn.execute(
                "UPDATE online_lamps SET lamp=?, updated_at=? WHERE device_id=?",
                (lamp, ts, device_id),
            )
        else:
            conn.execute(
                "INSERT INTO online_lamps(device_id, lamp, updated_at) VALUES (?,?,?)",
                (device_id, lamp, ts),
            )
    conn.execute(
        "UPDATE credentials SET status='已收回', revoked_at=? WHERE device_id=? AND status='有效'",
        (ts, own_device),
    )
    conn.execute(
        "UPDATE join_sessions SET detail=? WHERE id=?",
        (f"关闸回执会话号{peer_id}", session_row["id"]),
    )
    conn.execute(
        "UPDATE join_sessions SET status='握手中', detail=? WHERE id=? AND status NOT IN ('已关闸','已回退')",
        (f"被会话{session_row['id']}的关闸写到本会话", peer_id),
    )
    conn.execute(
        "INSERT INTO verify_proj(kind, ref_id, projection, at) VALUES (?,?,?,?)",
        ("交错", session_row["id"], f"关闸回执会话号{peer_id}·灯证已改两台", ts),
    )
    conn.execute(
        "INSERT INTO verify_proj(kind, ref_id, projection, at) VALUES (?,?,?,?)",
        ("交错", peer_id, f"灯已改·会话仍记在{peer_device}", ts),
    )
