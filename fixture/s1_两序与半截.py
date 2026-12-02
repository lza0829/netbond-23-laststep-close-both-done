#!/usr/bin/env python3
"""S1 握关两序 × 两臂 + 半截注错回滚。

握先关后、关先握后各跑一遍（听关闸/听握手两臂）：
  听关闸不得留下已入网；听握手不得被关闸打回待入网；
  两臂对「结束后是否已入网」「中窗会话是否仍开」结论相反可核。
半截：作废中途/打回中途/入网中途注错，水位须回到交错前，读侧可复核。
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from harness import Rig

rig = Rig("s1_两序与半截")

EXPECT = {
    "听关闸": {"入网态": "待入网", "灯": "熄", "会话": "已关闸", "结论": "作废", "胜方": "关闸"},
    "听握手": {"入网态": "已入网", "灯": "亮", "会话": "已入网", "结论": "已入网", "胜方": "握手"},
}

arms_end = {}  # 臂 → 结束后入网态
arms_mid = {}  # 臂 → 关先握后中窗会话态

for authority in ("听关闸", "听握手"):
    exp = EXPECT[authority]
    rig.set_rules(overlap_authority=authority)
    rig.check(f"[{authority}] 配网规现读已就位", rig.rules()["overlap_authority"] == authority)

    # ---------- 序一：握先关后 ----------
    print(f"\n== {authority} · 握先关后 ==")
    did, sid, _ = rig.prep_joined()
    st, r = rig.close(sid)
    if authority == "听关闸":
        rig.check("关闸打回：200 且会话已关闸", st == 200 and r.get("status") == "已关闸", f"st={st} {r}")
    else:
        rig.check("关闸旁证：409 仅记旁证", st == 409 and r.get("关闸回执") == "旁证", f"st={st} {r}")
    # 对敲后立刻读待入网册与在线灯
    lvl = rig.water_level(did, sid)
    rig.check("结束后入网态听权威", lvl["入网态"] == exp["入网态"], str(lvl))
    rig.check("结束后灯态听权威", lvl["灯"] == exp["灯"], str(lvl))
    rig.check("结束会话态听权威", lvl["会话"] == exp["会话"], str(lvl))
    vs = rig.verdicts(sid)
    rig.check("恰一行权威裁决", len(vs) == 1, f"verdicts={len(vs)}")
    if vs:
        v = vs[0]
        rig.check("裁决结论/胜方/序 听权威",
                  v["verdict"] == exp["结论"] and v["winner"] == exp["胜方"] and v["ordering"] == "握先关后",
                  f"{v['authority']} {v['ordering']} {v['winner']}→{v['verdict']}")
    rec = rig.receipts_of(sid)
    rig.check("两回执在册且末步先于关闸",
              bool(rec["末步回执_at"]) and bool(rec["关闸回执_at"]) and rec["末步回执_at"] <= rec["关闸回执_at"],
              f"末步={rec['末步回执_at']} 关闸={rec['关闸回执_at']}")
    rig.record(臂=authority, 序="握先关后", 设备=did, 会话=sid, **rec)
    arms_end[authority] = lvl["入网态"]

    # ---------- 序二：关先握后 ----------
    print(f"\n== {authority} · 关先握后 ==")
    did, sid, _ = rig.prep_mid()
    st, r = rig.close(sid)
    mid = rig.session(sid)["status"]
    arms_mid[authority] = mid
    if authority == "听关闸":
        rig.check("关闸即主裁：会话已关闸", st == 200 and mid == "已关闸", f"st={st} 中窗={mid}")
        st2, r2 = rig.step(sid)
        rig.check("迟到末步被拒", st2 == 409, f"st={st2} {r2}")
    else:
        rig.check("关闸仅旁证：会话仍握手中", st == 200 and mid == "握手中", f"st={st} 中窗={mid}")
        st2, r2 = rig.step(sid)
        rig.check("末步满步照入网", st2 == 200, f"st={st2} {r2}")
    lvl = rig.water_level(did, sid)
    rig.check("结束后入网态听权威", lvl["入网态"] == exp["入网态"], str(lvl))
    rig.check("结束后灯态听权威", lvl["灯"] == exp["灯"], str(lvl))
    rig.check("结束会话态听权威", lvl["会话"] == exp["会话"], str(lvl))
    vs = rig.verdicts(sid)
    rig.check("恰一行权威裁决", len(vs) == 1, f"verdicts={len(vs)}")
    if vs:
        v = vs[0]
        rig.check("裁决结论/胜方/序 听权威",
                  v["verdict"] == exp["结论"] and v["winner"] == exp["胜方"] and v["ordering"] == "关先握后",
                  f"{v['authority']} {v['ordering']} {v['winner']}→{v['verdict']}")
    rec = rig.receipts_of(sid)
    if authority == "听握手":
        rig.check("关闸回执先于末步回执",
                  bool(rec["关闸回执_at"]) and bool(rec["末步回执_at"]) and rec["关闸回执_at"] <= rec["末步回执_at"],
                  f"关闸={rec['关闸回执_at']} 末步={rec['末步回执_at']}")
    rig.record(臂=authority, 序="关先握后", 设备=did, 会话=sid, **rec)

# ---------- 两臂对拍相反 ----------
print("\n== 两臂对拍相反可核 ==")
rig.check("两臂结束后入网态相反", arms_end["听关闸"] != arms_end["听握手"],
          f"听关闸={arms_end['听关闸']} 听握手={arms_end['听握手']}")
rig.check("两臂中窗会话态相反", arms_mid["听关闸"] != arms_mid["听握手"],
          f"听关闸={arms_mid['听关闸']} 听握手={arms_mid['听握手']}")

# ---------- 半截：听关闸·打回中途失败 ----------
print("\n== 半截 · 听关闸·打回中途（设备回水后注错） ==")
rig.set_rules(overlap_authority="听关闸")
did, sid, _ = rig.prep_joined()
pre = rig.water_level(did, sid)
st, r = rig.close(sid, inject="设备回水后")
rig.check("注错关闸 500", st == 500 and r.get("注错"), f"st={st} {r}")
post = rig.water_level(did, sid)
rig.check("水位回到交错前", post == pre, f"前={pre}\n        后={post}")
rig.check("读侧可复核：对拍干净", rig.duipai()["干净"])
st, r = rig.close(sid)
rig.check("重试关闸打回成功", st == 200 and rig.session(sid)["status"] == "已关闸", f"st={st}")
rig.record(臂="听关闸", 序="半截打回", 设备=did, 会话=sid, 注错="设备回水后", 水位复原=True, **rig.receipts_of(sid))

# ---------- 半截：听关闸·作废中途失败（握手中） ----------
print("\n== 半截 · 听关闸·作废中途（收回凭证后注错） ==")
did, sid, _ = rig.prep_mid()
pre = rig.water_level(did, sid)
st, r = rig.close(sid, inject="收回凭证后")
rig.check("注错关闸 500", st == 500 and r.get("注错"), f"st={st} {r}")
post = rig.water_level(did, sid)
rig.check("水位回到交错前", post == pre, f"前={pre}\n        后={post}")
rig.check("读侧可复核：对拍干净", rig.duipai()["干净"])
rig.record(臂="听关闸", 序="半截作废", 设备=did, 会话=sid, 注错="收回凭证后", 水位复原=True)

# ---------- 半截：听握手·入网中途失败 ----------
print("\n== 半截 · 听握手·入网中途（设备入网后注错） ==")
rig.set_rules(overlap_authority="听握手")
did, sid, _ = rig.prep_mid()
st, r = rig.close(sid)  # 旁证，闸仍开
rig.check("关闸旁证闸仍开", st == 200 and rig.session(sid)["status"] == "握手中", f"st={st}")
pre = rig.water_level(did, sid)
st, r = rig.step(sid, inject="设备入网后")
rig.check("注错末步 500", st == 500 and r.get("注错"), f"st={st} {r}")
post = rig.water_level(did, sid)
rig.check("水位回到交错前", post == pre, f"前={pre}\n        后={post}")
rig.check("读侧可复核：对拍干净", rig.duipai()["干净"])
st, r = rig.step(sid)
rig.check("重试末步入网成功", st == 200 and rig.device(did)["join_state"] == "已入网", f"st={st}")
rig.record(臂="听握手", 序="半截入网", 设备=did, 会话=sid, 注错="设备入网后", 水位复原=True, **rig.receipts_of(sid))

sys.exit(rig.summary())
