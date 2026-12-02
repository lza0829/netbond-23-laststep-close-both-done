#!/usr/bin/env python3
"""S2 两侧同时落：末步与关闸并发对敲。

同一重叠窗里入网成败只能一个权威：并发 N 轮，裁决恒跟权威走，
与落锁先后无关；交错行必须能指出冲突双方（末步回执 + 关闸回执）。
"""
import os
import sys
import threading

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from harness import Rig, client_ts, req

rig = Rig("s2_同时落")
ROUNDS = 5

EXPECT = {
    "听关闸": {"结论": "作废", "入网态": "待入网", "灯": "熄", "会话": "已关闸"},
    "听握手": {"结论": "已入网", "入网态": "已入网", "灯": "亮", "会话": "已入网"},
}

for authority in ("听关闸", "听握手"):
    exp = EXPECT[authority]
    rig.set_rules(overlap_authority=authority)
    seen_orders = set()
    verdicts_seen = set()
    for rnd in range(1, ROUNDS + 1):
        did, sid, _ = rig.prep_mid()
        barrier = threading.Barrier(2)
        out = {}

        def do_step():
            barrier.wait()
            out["step_ts"] = client_ts()
            out["step"] = req("POST", "/握手轨/推进一步", {"session_id": sid})

        def do_close():
            barrier.wait()
            out["close_ts"] = client_ts()
            out["close"] = req("POST", f"/配网闸/{sid}/关闸")

        t1 = threading.Thread(target=do_step)
        t2 = threading.Thread(target=do_close)
        t1.start()
        t2.start()
        t1.join()
        t2.join()

        vs = rig.verdicts(sid)
        tag = f"[{authority} R{rnd}]"
        if not rig.check(f"{tag} 恰一行权威裁决", len(vs) == 1, f"verdicts={len(vs)}"):
            continue
        v = vs[0]
        seen_orders.add(v["ordering"])
        verdicts_seen.add(v["verdict"])
        rig.check(f"{tag} 裁决={exp['结论']}（跟权威不跟锁序）", v["verdict"] == exp["结论"],
                  f"服务端序={v['ordering']} 胜方={v['winner']}")
        lvl = rig.water_level(did, sid)
        rig.check(f"{tag} 入网态={exp['入网态']}·灯={exp['灯']}·会话={exp['会话']}",
                  lvl["入网态"] == exp["入网态"] and lvl["灯"] == exp["灯"] and lvl["会话"] == exp["会话"],
                  str(lvl))
        kinds = sorted(r["kind"] for r in v["回执"])
        rig.check(f"{tag} 交错行指出冲突双方", kinds == ["末步回执", "关闸回执"] or kinds == ["关闸回执", "末步回执"],
                  "双方=" + " vs ".join(v["冲突双方"]))
        rig.check(f"{tag} 对拍干净", rig.duipai()["干净"])
        rig.record(臂=authority, 序="同时落", 轮=rnd, 设备=did, 会话=sid,
                   客户端末步发出=out.get("step_ts"), 客户端关闸发出=out.get("close_ts"),
                   末步响应=out["step"][0], 关闸响应=out["close"][0],
                   **rig.receipts_of(sid))
    rig.check(f"[{authority}] {ROUNDS} 轮结论一致不改口", verdicts_seen == {exp["结论"]},
              f"见过结论={verdicts_seen} 见过锁序={seen_orders}")

sys.exit(rig.summary())
