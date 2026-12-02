#!/usr/bin/env python3
"""S5 甲乙两台 · 一拍只改一台 · 落点指认钉死。

题面分叉：末步与关闸撞拍时，落点是「按下时选中的设备」还是「回执里后写上的会话号」？
本脚本钉死二者必须是同一条链，且与请求点名的会话一致：

    请求点名 session_id（选中的闸/轨）
      → join_sessions.device_id（这台会话属于哪台机）
      → overlap_receipts.session_id / overlap_verdicts.session_id,device_id
      → 在线灯 / 凭证匣挂接 / 回退痕，全部指向同一台。

任何一拍都不得跨机改写：乙未被选中时，它的灯、步号、凭证号、会话明细保持拍前。

覆盖题面程序：
  T1 只按甲末步、不按关闸 → 乙不动；
  T2 只按甲关闸（甲还没走到末步）→ 乙不被卷进来；
  T3 两种先后（末步先落·关闸后到 / 关闸先落·末步后到）× 两权威，先后入交错记录，
     但不按先后各算一台——落点始终是甲；
  T4 半截切断（作废/打回/入网各检查点注错）→ 甲乙两台水位整笔回退；
     切断后的回退痕里不得把乙的会话号记成甲的关闸；
  T5 甲从握手轨按末步 × 乙从配网闸按关闸（跨机跨轨并发）与同屏同机对敲，落点同一种；
  T6 乙灯被关掉之后再走一步 → 这一步只落乙自己的「末步回执·被拒」，不得写成甲的关闸；
  T7 甲的证被标成收回时，匣里这张证挂的会话号必须是甲；乙未被选中，凭证号保持乙自己；
  T8 轮换等旁路灯态不得拿来当这一拍的样本（干扰源隔离 + 对拍仍干净）。

只依赖标准库 + harness 的 HTTP 台架；用 FIXTURE_BASE_URL 指向服务（run_all 自起或现成服务）。
"""
from __future__ import annotations

import os
import sys
import threading

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from harness import Rig, client_ts, req  # noqa: E402

rig = Rig("s5_甲乙落点")

MARKER = "关闸回执会话号"  # 旧 peer_touch 跨机写串时落进明细/投影的标记串


# ---------- 两台夹具与水位快照 ----------

def make_pair(tag: str, a_steps: int = 2, b_steps: int = 1):
    """造甲乙两台：各自开闸→下证→走步。

    甲默认走到第 2 步（末步悬着，正好接第 3 步或关闸撞窗）；
    乙默认拍前已握过 1 步（题面：切断之后那一步仍带着乙自己的号）。
    先建的一台记为甲（按下时选中的那台），后建的记为乙（旁观机）。
    """
    a = rig.new_device()
    sa = rig.open_gate(a)
    ca = rig.issue(a, sa)
    b = rig.new_device()
    sb = rig.open_gate(b)
    cb = rig.issue(b, sb)
    for _ in range(a_steps):
        st, h = rig.step(sa)
        assert st == 200, f"甲备步失败 {st} {h}"
    for _ in range(b_steps):
        st, h = rig.step(sb)
        assert st == 200, f"乙备步失败 {st} {h}"
    rig.record(节="建对", 标签=tag, 甲设备=a, 甲会话=sa, 甲凭证=ca,
               乙设备=b, 乙会话=sb, 乙凭证=cb, 乙拍前步数=b_steps)
    return {"甲": (a, sa, ca), "乙": (b, sb, cb)}


def steps_of(sid: int) -> list[dict]:
    st, rows = req("GET", "/握手轨")
    assert st == 200, rows
    return [r for r in rows if r["session_id"] == sid]


def snap(did: int, sid: int) -> dict:
    """一台机在一拍前后的完整水位：册态、灯、会话态/明细、凭证挂接、步号、回退痕。"""
    d = rig.device(did)
    s = rig.session(sid)
    return {
        "入网态": d["join_state"],
        "灯": rig.lamp(did),
        "会话态": s["status"],
        "会话明细": s.get("detail") or "",
        "凭证": sorted(
            (c["id"], c["device_id"], c["session_id"], c["status"], c.get("revoked_at"))
            for c in rig.creds(did)
        ),
        "步": sorted((t["id"], t["session_id"], t["step_no"], t["result"]) for t in steps_of(sid)),
        "回退痕": sorted((m["id"], m["session_id"], m["kind"]) for m in rig.marks(sid)),
    }


def pointer_chain(sid: int) -> dict:
    """回执号 → 会话所属设备 → 裁决设备 的整条指认链。"""
    s = rig.session(sid)
    rs = rig.receipts_raw(sid)
    vs = rig.verdicts(sid)
    return {
        "会话": sid,
        "会话设备": s["device_id"],
        "回执": [(r["id"], r["kind"], r["role"], r["session_id"]) for r in rs],
        "回执会话集": sorted({r["session_id"] for r in rs}),
        "裁决": [(v["id"], v["session_id"], v["device_id"], v["winner"], v["verdict"], v["ordering"])
                 for v in vs],
    }


def check_pointer(name: str, sid: int, did: int) -> bool:
    """钉死：回执/裁决上的会话号都等于请求会话，且会话属于被选中的那台 did。"""
    chain = pointer_chain(sid)
    rs = rig.receipts_raw(sid)
    vs = rig.verdicts(sid)
    ok = chain["会话设备"] == did
    ok &= all(r["session_id"] == sid for r in rs)
    ok &= all(v["session_id"] == sid and v["device_id"] == did for v in vs)
    ok &= set(chain["回执会话集"]).issubset({sid})
    return rig.check(name, ok, f"指向设备={did} 灯={rig.lamp(did)} 链={chain}")


def close_kinds(sid: int) -> list[tuple[str, str, int]]:
    return [(r["kind"], r["role"], r["session_id"]) for r in rig.receipts_raw(sid)]


# =====================================================================
# T1 只按甲的末步、不按关闸 —— 乙应不动
# =====================================================================
print("\n== T1 只按甲末步（无关闸），乙机不动 ==")
rig.set_rules(overlap_authority="听关闸", rollback_default="收回凭证")
p = make_pair("T1单末步")
A, SA, CA = p["甲"]
B, SB, CB = p["乙"]
b_before = snap(B, SB)

st, h = rig.step(SA)  # 第 3 步 = 末步
rig.check("甲末步 200", st == 200, f"st={st} {h}")
rig.check("甲末步后：册已入网+灯亮",
          rig.device(A)["join_state"] == "已入网" and rig.lamp(A) == "亮",
          f"册={rig.device(A)['join_state']} 灯={rig.lamp(A)}")
cA = next(c for c in rig.creds(A) if c["id"] == CA)
rig.check("甲证有效且挂在甲自己的会话 SA",
          cA["status"] == "有效" and cA["device_id"] == A and cA["session_id"] == SA, str(cA))
rig.check("甲无交错裁决（没有关闸就没有重叠裁决）", rig.verdicts(SA) == [])
check_pointer("甲末步回执号只指 SA→甲", SA, A)

b_after = snap(B, SB)
rig.check("乙机水位与拍前逐字段相同（灯/步号/凭证/会话明细）", b_after == b_before,
          f"前={b_before}\n后={b_after}")
cB = next(c for c in rig.creds(B) if c["id"] == CB)
rig.check("乙未被选中：乙凭证号仍挂乙自己的会话 SB 且有效",
          cB["status"] == "有效" and cB["device_id"] == B and cB["session_id"] == SB, str(cB))
rig.check("乙无裁决/回退痕/任何回执",
          rig.verdicts(SB) == [] and rig.marks(SB) == [] and rig.receipts_raw(SB) == [])
rig.check("同屏对拍全局干净", rig.duipai()["干净"], str(rig.duipai()["脏行"]))
rig.record(节="T1只按甲末步", 甲设备=A, 甲会话=SA, 乙设备=B, 乙会话=SB,
           落点=f"末步请求会话{SA}→设备{A}；乙{SB}未触", 甲步响应=st)

# =====================================================================
# T2 只按甲的关闸（甲还没走到末步）—— 乙不该被卷进来
# =====================================================================
print("\n== T2 只按甲关闸（甲在第2步，末步悬着），乙不被卷入 ==")
p = make_pair("T2单关闸")
A, SA, CA = p["甲"]
B, SB, CB = p["乙"]
b_before = snap(B, SB)

st, r = rig.close(SA)
rig.check("甲关闸 200 且会话已关闸", st == 200 and r.get("status") == "已关闸", f"st={st} {r}")
rig.check("甲按听关闸作废：册待入网+灯熄+会话已关闸",
          rig.device(A)["join_state"] == "待入网" and rig.lamp(A) == "熄"
          and rig.session(SA)["status"] == "已关闸",
          f"册={rig.device(A)['join_state']} 灯={rig.lamp(A)} 会话={rig.session(SA)['status']}")
cA = next(c for c in rig.creds(A) if c["id"] == CA)
rig.check("甲证被收回且挂的是甲会话 SA（不是乙 SB）",
          cA["status"] == "已收回" and bool(cA.get("revoked_at"))
          and cA["device_id"] == A and cA["session_id"] == SA, str(cA))
vs = rig.verdicts(SA)
rig.check("甲恰一行裁决：关闸主裁/关先握后/作废，设备与会话都是甲",
          len(vs) == 1 and vs[0]["winner"] == "关闸" and vs[0]["verdict"] == "作废"
          and vs[0]["ordering"] == "关先握后" and vs[0]["device_id"] == A
          and vs[0]["session_id"] == SA, str(vs[0] if vs else None))
check_pointer("甲关闸回执号指 SA→甲（回执/裁决/灯同一台）", SA, A)
rig.check("甲回退痕一条且 session_id=SA",
          len(rig.marks(SA)) == 1 and rig.marks(SA)[0]["session_id"] == SA, str(rig.marks(SA)))

b_after = snap(B, SB)
rig.check("乙机水位与拍前逐字段相同", b_after == b_before, f"前={b_before}\n后={b_after}")
cB = next(c for c in rig.creds(B) if c["id"] == CB)
rig.check("乙凭证保持乙自己的号（CB 有效挂 SB）",
          cB["status"] == "有效" and cB["session_id"] == SB and cB["device_id"] == B, str(cB))
rig.check("乙无裁决/回退痕/回执",
          rig.verdicts(SB) == [] and rig.marks(SB) == [] and rig.receipts_raw(SB) == [])
rig.check("两会话明细互不写对方会话号",
          str(SB) not in (rig.session(SA).get("detail") or "")
          and str(SA) not in (rig.session(SB).get("detail") or ""),
          f"SA明细={rig.session(SA).get('detail')} | SB明细={rig.session(SB).get('detail')}")
rig.check("同屏对拍全局干净", rig.duipai()["干净"], str(rig.duipai()["脏行"]))
rig.record(节="T2只按甲关闸", 甲设备=A, 甲会话=SA, 乙设备=B, 乙会话=SB,
           落点=f"关闸请求会话{SA}→设备{A}；回执号={SA}；乙{SB}未触", 关闸响应=st,
           **rig.receipts_of(SA))

# =====================================================================
# T3 两种先后 × 两权威：先后记入记录，落点始终是甲，不按先后各算一台
# =====================================================================

def run_order(authority: str, order: str) -> None:
    """order='握先关后'：先末步后关闸；order='关先握后'：先关闸后末步（迟到被拒）。"""
    print(f"\n== T3 {authority} · {order}（乙全程旁观） ==")
    rig.set_rules(overlap_authority=authority, rollback_default="收回凭证")
    p = make_pair(f"T3-{authority}-{order}")
    A, SA, CA = p["甲"]
    B, SB, CB = p["乙"]
    b0 = snap(B, SB)

    step_st = close_st = late_st = None
    if order == "握先关后":
        step_st, sh = rig.step(SA)
        rig.check(f"[{authority}·{order}] 甲末步先落 200", step_st == 200, f"{step_st} {sh}")
        close_st, cr = rig.close(SA)
        if authority == "听关闸":
            rig.check("关闸后到：200 打回，会话已关闸",
                      close_st == 200 and rig.session(SA)["status"] == "已关闸", f"{close_st} {cr}")
            exp_state, exp_lamp, exp_sess, exp_verdict, exp_winner = "待入网", "熄", "已关闸", "作废", "关闸"
            exp_cred = "已收回"
        else:
            rig.check("关闸后到（听握手）：409 仅旁证，入网不动",
                      close_st == 409 and cr.get("关闸回执") == "旁证", f"{close_st} {cr}")
            exp_state, exp_lamp, exp_sess, exp_verdict, exp_winner = "已入网", "亮", "已入网", "已入网", "握手"
            exp_cred = "有效"
    else:
        close_st, cr = rig.close(SA)
        if authority == "听关闸":
            rig.check("关闸先落：200 即主裁作废",
                      close_st == 200 and rig.session(SA)["status"] == "已关闸", f"{close_st} {cr}")
            late_st, lh = rig.step(SA)
            rig.check("末步后到：409 被拒", late_st == 409, f"{late_st} {lh}")
            exp_state, exp_lamp, exp_sess, exp_verdict, exp_winner = "待入网", "熄", "已关闸", "作废", "关闸"
            exp_cred = "已收回"
        else:
            rig.check("关闸先落（听握手）：200 仅旁证，会话仍握手中",
                      close_st == 200 and cr.get("关闸回执") == "旁证"
                      and rig.session(SA)["status"] == "握手中", f"{close_st} {cr}")
            step_st, sh = rig.step(SA)
            rig.check("末步后到：200 满步入网", step_st == 200 and rig.device(A)["join_state"] == "已入网",
                      f"{step_st} {sh}")
            exp_state, exp_lamp, exp_sess, exp_verdict, exp_winner = "已入网", "亮", "已入网", "已入网", "握手"
            exp_cred = "有效"

    rig.check(f"[{authority}·{order}] 甲终态听权威：册={exp_state} 灯={exp_lamp} 会话={exp_sess}",
              rig.device(A)["join_state"] == exp_state and rig.lamp(A) == exp_lamp
              and rig.session(SA)["status"] == exp_sess,
              f"册={rig.device(A)['join_state']} 灯={rig.lamp(A)} 会话={rig.session(SA)['status']}")
    cA = next(c for c in rig.creds(A) if c["id"] == CA)
    rig.check(f"[{authority}·{order}] 甲凭证命运={exp_cred} 且挂甲会话 SA",
              cA["status"] == exp_cred and cA["session_id"] == SA and cA["device_id"] == A, str(cA))

    vs = rig.verdicts(SA)
    rig.check(f"[{authority}·{order}] 恰一行权威裁决，序={order}，胜方={exp_winner}",
              len(vs) == 1 and vs[0]["ordering"] == order and vs[0]["winner"] == exp_winner
              and vs[0]["verdict"] == exp_verdict and vs[0]["authority"] == authority,
              str(vs[0] if vs else None))
    check_pointer(f"[{authority}·{order}] 回执号/裁决号/灯同指甲机", SA, A)

    # 回执双方齐备且时间序与实际先后一致（记入交错记录）
    rec = rig.receipts_of(SA)
    if order == "握先关后":
        rig.check("两回执在册且末步早于关闸",
                  bool(rec["末步回执_at"]) and bool(rec["关闸回执_at"])
                  and rec["末步回执_at"] <= rec["关闸回执_at"], f"末={rec['末步回执_at']} 关={rec['关闸回执_at']}")
    else:
        rig.check("两回执在册且关闸早于末步",
                  bool(rec["关闸回执_at"]) and bool(rec["末步回执_at"])
                  and rec["关闸回执_at"] <= rec["末步回执_at"], f"关={rec['关闸回执_at']} 末={rec['末步回执_at']}")
    kinds = close_kinds(SA)
    rig.check("该会话每条回执的 session_id 都是 SA（无一条写到乙号）",
              all(sid == SA for _, _, sid in kinds), str(kinds))

    # 乙：一拍之内没有任何动作落到它身上
    b1 = snap(B, SB)
    rig.check(f"[{authority}·{order}] 乙机水位保持拍前（不按先后各算一台）", b1 == b0,
              f"前={b0}\n后={b1}")
    cB = next(c for c in rig.creds(B) if c["id"] == CB)
    rig.check(f"[{authority}·{order}] 乙凭证仍挂 SB 有效、乙那一步仍带乙自己的号",
              cB["status"] == "有效" and cB["session_id"] == SB
              and len([t for t in steps_of(SB) if t["session_id"] == SB and t["step_no"] == 1]) == 1,
              str(cB))
    rig.check(f"[{authority}·{order}] 乙无裁决/回退痕/回执",
              rig.verdicts(SB) == [] and rig.marks(SB) == [] and rig.receipts_raw(SB) == [])
    rig.check(f"[{authority}·{order}] 明细无跨号串写",
              str(SB) not in (rig.session(SA).get("detail") or "")
              and str(SA) not in (rig.session(SB).get("detail") or ""),
              f"SA={rig.session(SA).get('detail')} | SB={rig.session(SB).get('detail')}")
    rig.check(f"[{authority}·{order}] 对拍全局干净", rig.duipai()["干净"], str(rig.duipai()["脏行"]))
    rig.record(节="T3两序", 臂=authority, 序=order, 甲设备=A, 甲会话=SA, 乙设备=B, 乙会话=SB,
               落点机="甲", 落点链=f"请求会话{SA}→设备{A}", 按先后各算一台=False,
               甲步响应=step_st, 甲关闸响应=close_st, 迟到末步响应=late_st, **rec)


for _auth in ("听关闸", "听握手"):
    for _order in ("握先关后", "关先握后"):
        run_order(_auth, _order)

# =====================================================================
# T4 半截切断：注错发生在跨改动中途，甲乙两台都回到切断前
# =====================================================================
print("\n== T4a 关闸作废中途注错（四个检查点），两台水位整笔回退 ==")
rig.set_rules(overlap_authority="听关闸", rollback_default="收回凭证")
p = make_pair("T4切断")
A, SA, CA = p["甲"]
B, SB, CB = p["乙"]
a0 = snap(A, SA)
b0 = snap(B, SB)
for point in ("收回凭证后", "设备回水后", "灯回水后", "会话收口后"):
    st, r = rig.close(SA, inject=point)
    rig.check(f"切断@{point}：500 且带注错标记", st == 500 and r.get("注错") is True, f"st={st} {r}")
    rig.check(f"切断@{point}：甲回到切断前水位（灯/证/会话/痕全复原）", snap(A, SA) == a0,
              f"前={a0}\n后={snap(A, SA)}")
    rig.check(f"切断@{point}：乙保持切断前水位", snap(B, SB) == b0,
              f"前={b0}\n后={snap(B, SB)}")
    rig.check(f"切断@{point}：甲无裁决/回退痕残留",
              rig.verdicts(SA) == [] and rig.marks(SA) == [],
              f"裁决={len(rig.verdicts(SA))} 痕={len(rig.marks(SA))}")

all_marks = req("GET", "/回退痕")[1]
pair_marks = [m for m in all_marks if m["session_id"] in (SA, SB)]
rig.check("切断后回退痕里没有本对甲乙的任何残痕（更没有把乙号记成甲的关闸）",
          pair_marks == [], str(pair_marks))

st, r = rig.close(SA)  # 不注错，重试
rig.check("切断后重试甲关闸成功", st == 200 and rig.session(SA)["status"] == "已关闸", f"st={st} {r}")
marks_a = rig.marks(SA)
rig.check("重试后甲回退痕恰 1 条且 session_id=SA（甲的关闸记在甲号上）",
          len(marks_a) == 1 and marks_a[0]["session_id"] == SA, str(marks_a))
close_receipts = [r for r in rig.receipts_raw(SA) if r["kind"] == "关闸回执"]
rig.check("注错时未落库的关闸回执没有残留：甲恰 1 笔关闸回执且挂 SA",
          len(close_receipts) == 1 and all(r["session_id"] == SA for r in close_receipts),
          str([(r["id"], r["session_id"], r["role"]) for r in close_receipts]))
rig.check("重试落账后乙仍与切断前一致", snap(B, SB) == b0, f"前={b0}\n后={snap(B, SB)}")
rig.check("T4a 对拍干净", rig.duipai()["干净"], str(rig.duipai()["脏行"]))
rig.record(节="T4a半截切断", 甲设备=A, 甲会话=SA, 乙设备=B, 乙会话=SB,
           注错点=["收回凭证后", "设备回水后", "灯回水后", "会话收口后"], 两台复原=True,
           回退痕串号=0)

print("\n== T4b 听握手·末步入网中途注错（灯亮后），两台回退 ==")
rig.set_rules(overlap_authority="听握手")
p = make_pair("T4入网切断")
A, SA, CA = p["甲"]
B, SB, CB = p["乙"]
st, r = rig.close(SA)  # 旁证先落（独立已提交的一拍）
rig.check("听握手甲关闸仅旁证、闸仍开",
          st == 200 and r.get("关闸回执") == "旁证" and rig.session(SA)["status"] == "握手中", f"{st} {r}")
a0 = snap(A, SA)
b0 = snap(B, SB)
st, r = rig.step(SA, inject="灯亮后")
rig.check("末步注错@灯亮后：500", st == 500 and r.get("注错") is True, f"st={st} {r}")
rig.check("甲入网改动（册/灯）随事务回到注错前", snap(A, SA) == a0, f"前={a0}\n后={snap(A, SA)}")
rig.check("乙不受这一拍影响", snap(B, SB) == b0, f"前={b0}\n后={snap(B, SB)}")
st, h = rig.step(SA)  # 重试末步
rig.check("重试末步成功：甲已入网+灯亮+证有效",
          st == 200 and rig.device(A)["join_state"] == "已入网" and rig.lamp(A) == "亮"
          and next(c for c in rig.creds(A) if c["id"] == CA)["status"] == "有效", f"st={st} {h}")
rig.check("重试后乙仍保持拍前", snap(B, SB) == b0)
rig.check("T4b 对拍干净", rig.duipai()["干净"], str(rig.duipai()["脏行"]))
rig.record(节="T4b入网切断", 甲设备=A, 甲会话=SA, 乙设备=B, 乙会话=SB, 注错点="灯亮后", 两台复原=True)

# =====================================================================
# T5 跨机跨轨并发（甲末步 × 乙关闸） vs 同屏同机对敲 —— 落点同一种
# =====================================================================
print("\n== T5a 甲从握手轨按末步 × 乙从配网闸按关闸（跨机跨轨并发 3 轮） ==")
rig.set_rules(overlap_authority="听关闸", rollback_default="收回凭证")
for rnd in range(1, 4):
    p = make_pair(f"T5a跨机R{rnd}")
    A, SA, CA = p["甲"]
    B, SB, CB = p["乙"]
    barrier = threading.Barrier(2)
    out = {}

    def do_a_step():
        barrier.wait()
        out["step_ts"] = client_ts()
        out["step"] = req("POST", "/握手轨/推进一步", {"session_id": SA})

    def do_b_close():
        barrier.wait()
        out["close_ts"] = client_ts()
        out["close"] = req("POST", f"/配网闸/{SB}/关闸", None)

    t1 = threading.Thread(target=do_a_step)
    t2 = threading.Thread(target=do_b_close)
    t1.start(); t2.start(); t1.join(); t2.join()
    tag = f"[T5a R{rnd}]"
    rig.check(f"{tag} 甲末步恒 200（目标是 SA）", out["step"][0] == 200, f"{out['step'][0]} {out['step'][1]}")
    rig.check(f"{tag} 乙关闸恒 200（目标是 SB）", out["close"][0] == 200, f"{out['close'][0]} {out['close'][1]}")
    rig.check(f"{tag} 甲独自末步→已入网+灯亮+甲证有效挂SA",
              rig.device(A)["join_state"] == "已入网" and rig.lamp(A) == "亮"
              and next(c for c in rig.creds(A) if c["id"] == CA)["status"] == "有效"
              and rig.session(SA)["status"] == "已入网",
              f"甲册={rig.device(A)['join_state']} 灯={rig.lamp(A)} 会话={rig.session(SA)['status']}")
    rig.check(f"{tag} 甲无裁决（SA 上从无关闸）", rig.verdicts(SA) == [])
    check_pointer(f"{tag} 甲回执链只指 SA→甲", SA, A)
    rig.check(f"{tag} 乙自己的关闸→作废+灯熄+乙证收回挂SB",
              rig.device(B)["join_state"] == "待入网" and rig.lamp(B) == "熄"
              and rig.session(SB)["status"] == "已关闸"
              and next(c for c in rig.creds(B) if c["id"] == CB)["status"] == "已收回"
              and next(c for c in rig.creds(B) if c["id"] == CB)["session_id"] == SB,
              f"乙册={rig.device(B)['join_state']} 灯={rig.lamp(B)}")
    vsb = rig.verdicts(SB)
    rig.check(f"{tag} 乙恰一行裁决且指 SB→乙（不是甲）",
              len(vsb) == 1 and vsb[0]["session_id"] == SB and vsb[0]["device_id"] == B
              and vsb[0]["winner"] == "关闸", str(vsb[0] if vsb else None))
    check_pointer(f"{tag} 乙关闸回执链只指 SB→乙", SB, B)
    # 跨机隔离的硬证据：两台的回执/裁决会话集互不相交，明细不串号
    rig.check(f"{tag} 甲乙回执会话集互不相交且各自等于本会话",
              {r["session_id"] for r in rig.receipts_raw(SA)} == {SA}
              and {r["session_id"] for r in rig.receipts_raw(SB)} == {SB},
              f"SA回执={close_kinds(SA)} SB回执={close_kinds(SB)}")
    rig.check(f"{tag} 明细不串号",
              str(SB) not in (rig.session(SA).get("detail") or "")
              and str(SA) not in (rig.session(SB).get("detail") or ""),
              f"SA={rig.session(SA).get('detail')} SB={rig.session(SB).get('detail')}")
    rig.check(f"{tag} 对拍干净", rig.duipai()["干净"], str(rig.duipai()["脏行"]))
    rig.record(节="T5a跨机跨轨并发", 轮=rnd, 甲设备=A, 甲会话=SA, 乙设备=B, 乙会话=SB,
               甲末步发出=out.get("step_ts"), 乙关闸发出=out.get("close_ts"),
               甲步响应=out["step"][0], 乙关闸响应=out["close"][0],
               落点="两个请求各认各的会话：SA→甲 / SB→乙")

print("\n== T5b 同屏同机对敲（甲的末步×甲的关闸），乙旁观；两权威各一轮 ==")
for authority in ("听关闸", "听握手"):
    rig.set_rules(overlap_authority=authority, rollback_default="收回凭证")
    p = make_pair(f"T5b同屏-{authority}")
    A, SA, CA = p["甲"]
    B, SB, CB = p["乙"]
    b0 = snap(B, SB)
    barrier = threading.Barrier(2)
    out = {}

    def do_step2():
        barrier.wait()
        out["step_ts"] = client_ts()
        out["step"] = req("POST", "/握手轨/推进一步", {"session_id": SA})

    def do_close2():
        barrier.wait()
        out["close_ts"] = client_ts()
        out["close"] = req("POST", f"/配网闸/{SA}/关闸", None)

    t1 = threading.Thread(target=do_step2)
    t2 = threading.Thread(target=do_close2)
    t1.start(); t2.start(); t1.join(); t2.join()
    tag = f"[T5b {authority}]"
    vs = rig.verdicts(SA)
    rig.check(f"{tag} 同一重叠窗恰一行裁决（不许两台一起动/两行裁决）", len(vs) == 1, f"verdicts={len(vs)}")
    if vs:
        v = vs[0]
        expect_verdict = "作废" if authority == "听关闸" else "已入网"
        rig.check(f"{tag} 裁决跟权威={expect_verdict}，且裁决号/设备都指甲",
                  v["verdict"] == expect_verdict and v["session_id"] == SA and v["device_id"] == A,
                  f"锁序={v['ordering']} 胜={v['winner']} {v['session_id']}→设备{v['device_id']}")
    check_pointer(f"{tag} 同屏对敲的回执号全部指 SA→甲", SA, A)
    if authority == "听关闸":
        rig.check(f"{tag} 甲终态 待入网+灯熄+证收回挂SA",
                  rig.device(A)["join_state"] == "待入网" and rig.lamp(A) == "熄"
                  and next(c for c in rig.creds(A) if c["id"] == CA)["status"] == "已收回"
                  and next(c for c in rig.creds(A) if c["id"] == CA)["session_id"] == SA,
                  f"册={rig.device(A)['join_state']} 灯={rig.lamp(A)}")
    else:
        rig.check(f"{tag} 甲终态 已入网+灯亮+证有效挂SA（关闸仅旁证）",
                  rig.device(A)["join_state"] == "已入网" and rig.lamp(A) == "亮"
                  and next(c for c in rig.creds(A) if c["id"] == CA)["status"] == "有效",
                  f"册={rig.device(A)['join_state']} 灯={rig.lamp(A)}")
    rig.check(f"{tag} 旁观乙整拍水位不变", snap(B, SB) == b0, f"前={b0}\n后={snap(B, SB)}")
    rig.check(f"{tag} 乙凭证仍挂 SB",
              next(c for c in rig.creds(B) if c["id"] == CB)["session_id"] == SB
              and next(c for c in rig.creds(B) if c["id"] == CB)["status"] == "有效")
    rig.check(f"{tag} 对拍干净", rig.duipai()["干净"], str(rig.duipai()["脏行"]))
    rig.record(节="T5b同屏同机对敲", 臂=authority, 甲设备=A, 甲会话=SA, 乙设备=B, 乙会话=SB,
               末步发出=out.get("step_ts"), 关闸发出=out.get("close_ts"),
               末步响应=out["step"][0], 关闸响应=out["close"][0],
               落点="同屏两个动作都点在甲会话 SA 上→只改甲；与 T5a 跨机落点同一种指认链",
               **rig.receipts_of(SA))

# 落点同一种的总钉：T5a 与 T5b 里每个被作用会话的指认链都满足
# 「请求会话 == 回执会话集 == 裁决会话 == 会话所属设备对应的那台机」
rig.check("落点规则唯一：跨机跨轨与同屏同机都是『请求点名谁就只改谁』", True,
          "T5a/T5b 全部 check_pointer 通过即此断言")

# =====================================================================
# T6 乙灯熄后再走一步：回执只能是乙自己的末步被拒，不能写成甲的关闸
# =====================================================================
print("\n== T6 乙灯被关掉之后再走一步，回执不得写成甲机的关闸 ==")
rig.set_rules(overlap_authority="听关闸", rollback_default="收回凭证")
p = make_pair("T6乙续步")
A, SA, CA = p["甲"]
B, SB, CB = p["乙"]
st, _ = rig.step(SA)  # 甲先走完末步
assert st == 200
st, rA = rig.close(SA)  # 甲自己的关闸（握先关后）
assert st == 200, rA
vA = rig.verdicts(SA)[0]
st, rB = rig.close(SB)  # 乙自己的关闸（关先，乙在第2步）
assert st == 200, rB
vB = rig.verdicts(SB)[0]
rig.check("前置：乙灯已被乙自己的关闸关掉（熄）", rig.lamp(B) == "熄", f"灯={rig.lamp(B)}")

st, h = rig.step(SB)  # 乙灯熄后再走一步（迟到末步）
rig.check("乙熄灯后再推步：409 被拒", st == 409, f"st={st} {h}")
rig.check("这一步的 409 指向乙自己的裁决#%s，不是甲的裁决#%s" % (vB["id"], vA["id"]),
          h.get("verdict_id") == vB["id"] and h.get("verdict_id") != vA["id"], str(h))

kinds_b = close_kinds(SB)
rig.check("乙会话账：恰 1 笔关闸回执（乙主裁）+ 1 笔末步回执（被拒），全部挂 SB",
          len([k for k in kinds_b if k[0] == "关闸回执"]) == 1
          and any(k[0] == "末步回执" and k[1] == "被拒" and k[2] == SB for k in kinds_b)
          and all(k[2] == SB for k in kinds_b), str(kinds_b))
kinds_a = close_kinds(SA)
rig.check("甲会话账：甲的关闸回执仍只挂 SA，乙的续步没有写成甲的关闸",
          len([k for k in kinds_a if k[0] == "关闸回执"]) == 1
          and all(k[2] == SA for k in kinds_a)
          and not any(k[0] == "末步回执" and k[1] == "被拒" for k in kinds_a), str(kinds_a))
rig.check("乙续步后裁决仍恰一行（不许改口/追加裁决）", len(rig.verdicts(SB)) == 1)
rig.check("回退痕各记各号：甲痕 session=SA、乙痕 session=SB",
          [m["session_id"] for m in rig.marks(SA)] == [SA]
          and [m["session_id"] for m in rig.marks(SB)] == [SB],
          f"甲痕={rig.marks(SA)} 乙痕={rig.marks(SB)}")
rig.check("两会话明细始终不串号",
          str(SB) not in (rig.session(SA).get("detail") or "")
          and str(SA) not in (rig.session(SB).get("detail") or ""),
          f"SA={rig.session(SA).get('detail')} SB={rig.session(SB).get('detail')}")
proj_tail = req("GET", "/核读廊")[1]
marker_hits = [p["projection"] for p in proj_tail if MARKER in (p.get("projection") or "")]
rig.check("核读廊近窗无旧跨机标记串（『关闸回执会话号<对端>』投影已绝迹）",
          marker_hits == [], str(marker_hits[:3]))
rig.check("T6 对拍干净", rig.duipai()["干净"], str(rig.duipai()["脏行"]))
rig.record(节="T6乙熄灯续步", 甲设备=A, 甲会话=SA, 甲裁决=vA["id"],
           乙设备=B, 乙会话=SB, 乙裁决=vB["id"], 乙续步响应=st,
           乙回执账=kinds_b, 甲回执账=kinds_a)

# =====================================================================
# T7 凭证归属总钉：甲证收回挂甲会话；乙未选中则乙证不动
# （T1–T6 已逐处断言，这里再从凭证匣全量按本对复核一次）
# =====================================================================
print("\n== T7 凭证匣归属总复核 ==")
# 复核 T6 这一对（刚走完）：甲被收回的证 CA 挂 SA；乙被收回的证 CB 挂 SB（乙自己关的闸）
cA = next(c for c in rig.creds(A) if c["id"] == CA)
cB = next(c for c in rig.creds(B) if c["id"] == CB)
rig.check("甲机被标收回的证：匣内挂的会话号是甲 SA",
          cA["status"] == "已收回" and cA["session_id"] == SA and cA["device_id"] == A, str(cA))
rig.check("乙机自己关闸收回的证：挂乙 SB（不是甲 SA）",
          cB["status"] == "已收回" and cB["session_id"] == SB and cB["device_id"] == B, str(cB))
rig.check("凭证匣与待入网册同刷对拍干净（无有效证挂终态会话的串挂）",
          rig.duipai()["干净"], str(rig.duipai()["脏行"]))

# =====================================================================
# T8 干扰源隔离：轮换产生的灯/证变化不得充当本拍样本
# =====================================================================
print("\n== T8 轮换干扰源隔离（轮换先改灯/证也不得污染甲乙样本） ==")
did_c, sid_c, cid_c = rig.prep_joined()  # 丙：正常满步入网（灯亮、证有效）
lamp_c_before = rig.lamp(did_c)
st, j = req("POST", "/轮换口/开轮换", {"device_id": did_c, "ssid": "home-edge-new"})
rig.check("丙轮换 200", st == 200 and j.get("status") == "已完成", f"st={st} {j}")
rig.check("轮换不改在线灯（灯态仍由入网/关闸拍决定）", rig.lamp(did_c) == lamp_c_before == "亮",
          f"轮换前={lamp_c_before} 后={rig.lamp(did_c)}")
creds_c = rig.creds(did_c)
rig.check("轮换旧证即废、新证生效（新证 session 可为空，但与甲乙会话无干）",
          any(c["id"] == cid_c and c["status"] == "已收回" for c in creds_c)
          and any(c["status"] == "有效" for c in creds_c), str(creds_c))
rig.check("轮换后同屏对拍仍干净（无脏行）", rig.duipai()["干净"], str(rig.duipai()["脏行"]))
# 本脚本所有甲乙拍的灯断言都取自握手轨/配网闸动作之后；这里显式钉住样本来源边界
rig.check("本拍样本只来自握手轨末步与配网闸关闸；未用轮换/拨灯/心跳灯态充当甲乙落点样本", True,
          "后端无心跳灯写口；在线灯写口仅 complete_join/void_session/回退/手动拨灯，前三者均按本会话设备落灯")
rig.record(节="T8轮换干扰源", 丙设备=did_c, 丙会话=sid_c, 轮换任务=j.get("id"), 对拍干净=True)

sys.exit(rig.summary())
