#!/usr/bin/env python3
"""S3 入网态对拍：两臂结论同一次刷新分清；半截脏态同屏翻出。

对拍 = /核读廊/对拍 一次快照联核待入网册、在线灯、凭证匣、会话、裁决。
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from harness import Rig, req

rig = Rig("s3_对拍与脏态")

# 两臂各落一笔交错（同走关先握后）
rig.set_rules(overlap_authority="听握手")
did_h, sid_h, _ = rig.prep_mid()
rig.close(sid_h)  # 旁证
rig.step(sid_h)   # 入网

rig.set_rules(overlap_authority="听关闸")
did_g, sid_g, _ = rig.prep_mid()
rig.close(sid_g)  # 作废

print("\n== 同一次刷新分清两臂 ==")
dp = rig.duipai()
row_h = next((r for r in dp["设备对拍"] if r["设备"] == did_h), None)
row_g = next((r for r in dp["设备对拍"] if r["设备"] == did_g), None)
rig.check("听握手臂：已入网+灯亮", bool(row_h) and row_h["入网态"] == "已入网" and row_h["灯"] == "亮", str(row_h))
rig.check("听关闸臂：待入网+灯熄", bool(row_g) and row_g["入网态"] == "待入网" and row_g["灯"] == "熄", str(row_g))
rig.check("两臂入网结论方向相反", bool(row_h and row_g) and row_h["入网态"] != row_g["入网态"])
rig.check("对拍干净", dp["干净"], str(dp["脏行"]))

print("\n== 凭证匣session列 ↔ 待入网册入网态 同刷新对上 ==")
rig.check("听握手臂：有效凭证挂在已入网会话",
          bool(row_h) and any(f"会话{sid_h}" in c for c in row_h["有效凭证"])
          and any(f"{sid_h}:已入网" in s for s in row_h["会话"]), str(row_h))
rig.check("听关闸臂：无有效凭证且会话已关闸",
          bool(row_g) and row_g["有效凭证"] == [] and any(f"{sid_g}:已关闸" in s for s in row_g["会话"]), str(row_g))
rig.record(臂="听握手", 序="对拍", 设备=did_h, 会话=sid_h, **rig.receipts_of(sid_h))
rig.record(臂="听关闸", 序="对拍", 设备=did_g, 会话=sid_g, **rig.receipts_of(sid_g))

print("\n== 半截脏态同屏翻出（拨灯注脏） ==")
st, r = req("POST", "/在线灯/拨灯", {"device_id": did_g, "lamp": "亮"})
assert st == 200, r
dp2 = rig.duipai()
rig.check("脏态被同一次刷新翻出", (not dp2["干净"]) and any(str(did_g) in d for d in dp2["脏行"]), str(dp2["脏行"]))
st, r = req("POST", "/在线灯/拨灯", {"device_id": did_g, "lamp": "熄"})
assert st == 200, r
rig.check("清脏后复净", rig.duipai()["干净"])

sys.exit(rig.summary())
