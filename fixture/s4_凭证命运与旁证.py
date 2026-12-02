#!/usr/bin/env python3
"""S4 听关闸凭证命运 · 听握手关闸旁证 · 空闲关闸 · 规读与回退痕水位。

三份可复跑校验的后两份（同时落脏态翻核读在 S3）：
  听关闸下已下发凭证命运（收回凭证 / 废标留行）；
  听握手下关闸回执只能记旁证（不动凭证、不留回退痕）。
另钉：空闲无末步点关闸不得冒充交错权威；已裁决会话不许事后改口。
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from harness import Rig

rig = Rig("s4_凭证命运与旁证")

print("== 听关闸 · 凭证命运=收回凭证 ==")
rig.set_rules(overlap_authority="听关闸", rollback_default="收回凭证")
did, sid, cid = rig.prep_mid()
marks0 = len(rig.marks(sid))
st, r = rig.close(sid)
c = next(x for x in rig.creds(did) if x["id"] == cid)
rig.check("已下发凭证被收回且落收回时刻", c["status"] == "已收回" and bool(c["revoked_at"]), str(c))
vs = rig.verdicts(sid)
rig.check("裁决落账凭证命运=收回凭证", bool(vs) and vs[0]["cred_fate"] == "收回凭证", str(vs[0] if vs else None))
rig.check("回退痕水位 +1", len(rig.marks(sid)) == marks0 + 1, f"{marks0}→{len(rig.marks(sid))}")
rig.record(臂="听关闸", 序="关先握后", 设备=did, 会话=sid, **rig.receipts_of(sid))

print("\n== 听关闸 · 凭证命运=废标留行 ==")
rig.set_rules(rollback_default="废标留行")
did, sid, cid = rig.prep_mid()
st, r = rig.close(sid)
c = next(x for x in rig.creds(did) if x["id"] == cid)
rig.check("已下发凭证废标留行", c["status"] == "废标留行", str(c))
vs = rig.verdicts(sid)
rig.check("裁决落账凭证命运=废标留行", bool(vs) and vs[0]["cred_fate"] == "废标留行")
rig.set_rules(rollback_default="收回凭证")
rig.record(臂="听关闸", 序="关先握后·废标留行", 设备=did, 会话=sid, **rig.receipts_of(sid))

print("\n== 听握手 · 关闸回执只记旁证 ==")
rig.set_rules(overlap_authority="听握手")
did, sid, cid = rig.prep_mid()
marks0 = len(rig.marks(sid))
st, r = rig.close(sid)
rig.check("关闸 200 旁证、会话仍握手中", st == 200 and r.get("关闸回执") == "旁证" and rig.session(sid)["status"] == "握手中", str(r))
st, r = rig.step(sid)
rig.check("末步满步入网", st == 200, f"st={st}")
c = next(x for x in rig.creds(did) if x["id"] == cid)
rig.check("凭证保有效不动", c["status"] == "有效", str(c))
vs = rig.verdicts(sid)
rig.check("裁决：关闸角色=旁证、凭证命运=凭证保有效",
          bool(vs) and vs[0]["close_role"] == "旁证" and vs[0]["cred_fate"] == "凭证保有效",
          str(vs[0] if vs else None))
rig.check("旁证不留回退痕", len(rig.marks(sid)) == marks0, f"{marks0}→{len(rig.marks(sid))}")
rec = rig.receipts_of(sid)
rig.check("关闸回执在册且先于末步回执",
          bool(rec["关闸回执_at"]) and bool(rec["末步回执_at"]) and rec["关闸回执_at"] <= rec["末步回执_at"],
          f"关闸={rec['关闸回执_at']} 末步={rec['末步回执_at']}")
rig.record(臂="听握手", 序="关先握后", 设备=did, 会话=sid, **rec)

print("\n== 不许事后改口 ==")
st, r = rig.close(sid)
rig.check("已裁决会话再关闸 409", st == 409, f"st={st} {r}")
rig.check("裁决仍恰一行", len(rig.verdicts(sid)) == 1)

print("\n== 空闲关闸：无末步不得冒充交错权威 ==")
rig.set_rules(overlap_authority="听关闸")
did = rig.new_device()
sid = rig.open_gate(did)
st, r = rig.close(sid)
rig.check("空闲关闸 200 已关闸", st == 200 and r.get("status") == "已关闸", str(r))
rig.check("空闲关闸不落裁决", len(rig.verdicts(sid)) == 0)
rig.check("回执角色=空闲关闸（非权威）", r.get("关闸回执") == "空闲关闸", str(r))
rig.record(臂="听关闸", 序="空闲关闸", 设备=did, 会话=sid, 结论="非权威·不入交错账")
rig.check("对拍干净", rig.duipai()["干净"])

print("\n== 配网规现读 ==")
cur = rig.rules()
rig.check("现读 overlap_authority=听关闸（末次设置）", cur["overlap_authority"] == "听关闸", str(cur))

sys.exit(rig.summary())
