#!/usr/bin/env python3
"""S6 服务重新拉起后的指认：关闸回执上的会话号 ↔ 在线灯 ↔ 设备 必须指向同一台。

做法（不依赖外部 docker）：
  1. 用独立临时目录里的持久 SQLite（NETBOND_DB）自起一个 uvicorn（独立端口）；
  2. 造甲乙两对：
       对一 · 听关闸 · 关先握后：甲的关闸主裁作废、迟到末步被拒（甲灯熄、证收回挂甲会话）；
              乙拍前已握 1 步，全程旁观；
       对二 · 听握手 · 握先关后：甲末步满步入网、关闸仅旁证（甲灯亮、证有效挂甲会话）；
              乙拍前已握 1 步，全程旁观；
  3. 记下重启前的灯/会话/回执/裁决/乙步号链；
  4. 杀掉服务进程，用同一个 DB 文件、同一个端口重新拉起；
  5. 重启后【先读两台灯】，再读关闸回执上的会话号，逐条解析
     回执.session_id → join_sessions.device_id → 灯/册态/凭证，断言号与灯指向同一台；
     乙拍前那一步在重启后仍挂乙自己的会话号；关闸回执号不得再指着乙。

找不到带 fastapi/uvicorn 的解释器时打印 SKIP 并返回 0（例如只打现成 docker 服务、
且运行夹具的解释器没装后端依赖的场合）；正常 run_all（含装了依赖的解释器）会真跑。
"""
from __future__ import annotations

import os
import subprocess
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import harness  # noqa: E402
from harness import Rig, req  # noqa: E402
from run_all import ROOT, wait_health  # noqa: E402

PORT = int(os.environ.get("FIXTURE_RESTART_PORT", "18401"))
BACKEND_DIR = os.path.join(ROOT, "backend")


def pick_server_python() -> str | None:
    candidates = [
        os.environ.get("FIXTURE_SERVER_PY"),
        sys.executable,
        "/workspace/.venv/bin/python",
    ]
    for py in candidates:
        if not py or not os.path.exists(py):
            continue
        probe = subprocess.run([py, "-c", "import fastapi, uvicorn"], capture_output=True)
        if probe.returncode == 0:
            return py
    return None


def start_server(db_path: str, port: int, py: str, logf):
    env = {**os.environ, "NETBOND_DB": db_path}
    proc = subprocess.Popen(
        [py, "-m", "uvicorn", "app.main:app", "--port", str(port)],
        cwd=BACKEND_DIR,
        env=env,
        stdout=logf,
        stderr=subprocess.STDOUT,
    )
    base = f"http://127.0.0.1:{port}/api"
    if not wait_health(base, timeout=30):
        proc.kill()
        proc.wait()
        return None, base
    return proc, base


def stop_server(proc) -> None:
    if proc is None:
        return
    proc.terminate()
    try:
        proc.wait(8)
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.wait(5)


def build_pair(rig: Rig, tag: str):
    """甲走到第2步悬末步；乙拍前先走 1 步。返回各 id 与凭证 id。"""
    a = rig.new_device()
    sa = rig.open_gate(a)
    ca = rig.issue(a, sa)
    b = rig.new_device()
    sb = rig.open_gate(b)
    cb = rig.issue(b, sb)
    assert rig.step(sb)[0] == 200
    for _ in range(2):
        assert rig.step(sa)[0] == 200
    rig.record(节="s6建对", 标签=tag, 甲设备=a, 甲会话=sa, 甲凭证=ca,
               乙设备=b, 乙会话=sb, 乙凭证=cb)
    return {"甲": (a, sa, ca), "乙": (b, sb, cb)}


def chain_of(sid: int) -> dict:
    """重启前/后通用的指认链快照（全部走 HTTP 现读）。"""
    _, sessions = req("GET", "/配网闸")
    sess = next(r for r in sessions if r["id"] == sid)
    st_r, receipts = req("GET", f"/核读廊/回执?session_id={sid}")
    assert st_r == 200, receipts
    _, vrows = req("GET", "/核读廊/交错行")
    vs = [v for v in vrows if v["session_id"] == sid]
    _, lamps = req("GET", "/在线灯")
    lamp = next((r["lamp"] for r in lamps if r["device_id"] == sess["device_id"]), "无灯行")
    _, steps = req("GET", "/握手轨")
    own_steps = [(t["id"], t["session_id"], t["step_no"]) for t in steps if t["session_id"] == sid]
    return {
        "sid": sid,
        "device": sess["device_id"],
        "session_status": sess["status"],
        "lamp": lamp,
        "receipts": sorted((r["id"], r["kind"], r["role"], r["session_id"]) for r in receipts),
        "verdicts": sorted((v["id"], v["session_id"], v["device_id"], v["winner"], v["verdict"]) for v in vs),
        "steps": sorted(own_steps),
    }


def main() -> int:
    py = pick_server_python()
    if not py:
        print("[s6_重启指认] SKIP：找不到带 fastapi/uvicorn 的解释器，重启指认需自起服务")
        return 0

    tmpdir = tempfile.mkdtemp(prefix="netbond-restart-")
    db_path = os.path.join(tmpdir, "restart.db")
    log_path = os.path.join(tmpdir, "server.log")
    logf = open(log_path, "wb")
    proc = None
    proc2 = None
    rig = Rig("s6_重启指认")
    try:
        proc, base = start_server(db_path, PORT, py, logf)
        if proc is None:
            print(f"[s6_重启指认] 首次服务拉起失败，日志：{log_path}")
            return 1
        harness.BASE = base.rstrip("/")
        print(f"[s6] 私有服务 {base}（持久库 {db_path}，解释器 {py}）")

        # ---------- 重启前：跑两对交错拍 ----------
        rig.set_rules(overlap_authority="听关闸", rollback_default="收回凭证")
        p1 = build_pair(rig, "对一·听关闸关先握后")
        d1, s1, c1 = p1["甲"]
        e1, b1s, b1c = p1["乙"]
        st, r = rig.close(s1)
        rig.check("对一 甲关闸 200 主裁作废", st == 200 and r.get("status") == "已关闸", f"{st} {r}")
        st, r = rig.step(s1)
        rig.check("对一 甲迟到末步 409 被拒", st == 409, f"{st} {r}")

        rig.set_rules(overlap_authority="听握手")
        p2 = build_pair(rig, "对二·听握手握先关后")
        d2, s2, c2 = p2["甲"]
        e2, b2s, b2c = p2["乙"]
        st, h = rig.step(s2)  # 末步先落（此时无关闸）→ 满步入网
        rig.check("对二 甲末步先落 200 入网", st == 200 and rig.device(d2)["join_state"] == "已入网", f"{st} {h}")
        st, r = rig.close(s2)  # 关闸后到 → 仅旁证 + 裁决
        rig.check("对二 甲关闸后到 409 旁证", st == 409 and r.get("关闸回执") == "旁证", f"{st} {r}")

        before = {sid: chain_of(sid) for sid in (s1, b1s, s2, b2s)}
        _, cred_rows = req("GET", "/凭证匣")
        cred_before = {c["id"]: (c["device_id"], c["session_id"], c["status"]) for c in cred_rows}
        rig.record(节="重启前快照", 对一甲=(d1, s1, c1), 对一乙=(e1, b1s, b1c),
                   对二甲=(d2, s2, c2), 对二乙=(e2, b2s, b2c),
                   链={k: {kk: vv for kk, vv in v.items()} for k, v in before.items()})

        # ---------- 杀进程，同库同端口重新拉起 ----------
        print("[s6] 停止服务进程，模拟服务重新拉起 …")
        stop_server(proc)
        proc = None
        logf.flush()
        logf2 = open(log_path, "ab")
        proc2, base2 = start_server(db_path, PORT, py, logf2)
        if proc2 is None:
            print(f"[s6_重启指认] 重启服务失败，日志：{log_path}")
            return 1
        harness.BASE = base2.rstrip("/")
        print(f"[s6] 服务已用同一数据库重新拉起 {base2}")

        # ---------- 重启后：先读两台灯（题面顺序） ----------
        st, lamps = req("GET", "/在线灯")
        rig.check("重启后读在线灯 200", st == 200, f"st={st}")
        lamp_map = {r["device_id"]: r["lamp"] for r in lamps}
        print(f"[s6] 重启后灯表：{lamp_map}")
        rig.check("对一甲（关闸作废）重启后灯仍熄", lamp_map.get(d1) == "熄", f"d1={d1} lamp={lamp_map.get(d1)}")
        rig.check("对二甲（末步入网）重启后灯仍亮", lamp_map.get(d2) == "亮", f"d2={d2} lamp={lamp_map.get(d2)}")
        rig.check("两台旁观乙机从未被写灯（无灯行）", d1 and e1 not in lamp_map and e2 not in lamp_map,
                  f"乙设备={e1},{e2} 灯表键={sorted(lamp_map)}")

        # ---------- 再读关闸回执上的会话号，逐条指认 ----------
        _, sessions = req("GET", "/配网闸")
        sess_dev = {r["id"]: r["device_id"] for r in sessions}
        _, dev_rows = req("GET", "/待入网册")
        dev_state = {r["id"]: r["join_state"] for r in dev_rows}
        after = {sid: chain_of(sid) for sid in (s1, b1s, s2, b2s)}

        rig.check("重启后会话→设备映射不变：s1→甲1、s2→甲2、乙会话仍→乙",
                  sess_dev.get(s1) == d1 and sess_dev.get(s2) == d2
                  and sess_dev.get(b1s) == e1 and sess_dev.get(b2s) == e2,
                  f"sess_dev={ {k: sess_dev.get(k) for k in (s1,b1s,s2,b2s)} } 期望=({d1},{d2},{e1},{e2})")
        rig.check("重启后册态不变：甲1待入网、甲2已入网",
                  dev_state.get(d1) == "待入网" and dev_state.get(d2) == "已入网",
                  f"d1={dev_state.get(d1)} d2={dev_state.get(d2)}")

        # 指认链重启前后完全一致（持久化，不是内存假象）
        for sid in (s1, b1s, s2, b2s):
            rig.check(f"会话{sid} 重启前后指认链一致", after[sid] == before[sid],
                      f"前={before[sid]}\n后={after[sid]}")

        # 关闸回执号必须指向被改的那台（甲），绝不能指着旁观乙机
        _, all_receipts = req("GET", "/核读廊/回执")
        close_receipts = [r for r in all_receipts if r["kind"] == "关闸回执"
                          and r["session_id"] in (s1, s2)]
        rig.check("重启后读到两笔甲关闸回执", len(close_receipts) == 2,
                  str([(r["id"], r["session_id"], r["role"]) for r in close_receipts]))
        for cr in close_receipts:
            cr_sid = cr["session_id"]
            pointed_dev = sess_dev.get(cr_sid)
            rig.check(f"关闸回执#{cr['id']} 会话号{cr_sid} 解析到被改的甲机（非乙）",
                      pointed_dev in (d1, d2) and pointed_dev != e1 and pointed_dev != e2,
                      f"回执={cr['kind']}/{cr['role']} session={cr_sid}→device={pointed_dev}")
            # 号和灯指向同一台：作废关闸→该台灯熄且册待入网；旁证关闸（听握手）→该台灯亮且册已入网
            if cr["role"] == "主裁":
                rig.check(f"主裁关闸回执{cr_sid}：号→设备{pointed_dev} 的灯熄、册待入网",
                          lamp_map.get(pointed_dev) == "熄" and dev_state.get(pointed_dev) == "待入网",
                          f"灯={lamp_map.get(pointed_dev)} 册={dev_state.get(pointed_dev)}")
            else:
                rig.check(f"旁证关闸回执{cr_sid}：号→设备{pointed_dev} 的灯亮、册已入网",
                          lamp_map.get(pointed_dev) == "亮" and dev_state.get(pointed_dev) == "已入网",
                          f"灯={lamp_map.get(pointed_dev)} 册={dev_state.get(pointed_dev)}")

        # 乙机在这一拍里没有被选中：重启后乙会话无任何回执/裁决，乙拍前那一步仍带乙自己的号
        for bs, be, bc in ((b1s, e1, b1c), (b2s, e2, b2c)):
            br = [r for r in all_receipts if r["session_id"] == bs]
            rig.check(f"乙会话{bs} 重启后仍无任何回执（关闸号没有指过来）", br == [], str(br))
            bchain = after[bs]
            rig.check(f"乙会话{bs} 拍前那一步重启后仍在，且 step 行挂的是乙自己的会话号",
                      len(bchain["steps"]) == 1 and bchain["steps"][0][1] == bs and bchain["steps"][0][2] == 1,
                      str(bchain["steps"]))
        _, cred_rows2 = req("GET", "/凭证匣")
        cred_after = {c["id"]: (c["device_id"], c["session_id"], c["status"]) for c in cred_rows2}
        for cid, expect in ((c1, (d1, s1, "已收回")), (c2, (d2, s2, "有效")),
                            (b1c, (e1, b1s, "有效")), (b2c, (e2, b2s, "有效"))):
            rig.check(f"凭证#{cid} 重启后挂接/命运不变 {expect}", cred_after.get(cid) == expect,
                      f"前={cred_before.get(cid)} 后={cred_after.get(cid)}")

        dp = rig.duipai()
        rig.check("重启后同刷对拍干净（灯/册/证/会话/裁决全部自洽）", dp["干净"], str(dp["脏行"]))
        rig.record(节="重启后指认", 重启=True, 灯表=lamp_map,
                   关闸回执指认=[(r["id"], r["session_id"], sess_dev.get(r["session_id"]), r["role"])
                                 for r in close_receipts],
                   对拍干净=dp["干净"])
        return rig.summary()
    finally:
        stop_server(proc2)
        stop_server(proc)
        try:
            logf.close()
        except Exception:
            pass


if __name__ == "__main__":
    sys.exit(main())
