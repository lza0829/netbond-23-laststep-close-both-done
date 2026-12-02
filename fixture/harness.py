"""夹具公共台架：HTTP 客户端、水位快照、对拍读取、夹具记录。

只依赖标准库；服务地址用 FIXTURE_BASE_URL 指定（默认 http://127.0.0.1:18231/api）。
"""
from __future__ import annotations

import json
import os
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from datetime import datetime, timezone

BASE = os.environ.get("FIXTURE_BASE_URL", "http://127.0.0.1:18231/api").rstrip("/")
OUT_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "out")
os.makedirs(OUT_DIR, exist_ok=True)

RUN_ID = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ") + "-" + uuid.uuid4().hex[:6]
RECORD_FILE = os.path.join(OUT_DIR, "交错记录.jsonl")


class Fail(AssertionError):
    pass


def req(method: str, path: str, body: dict | None = None) -> tuple[int, dict]:
    # safe 放行查询串分隔符，使 "/路径?k=v" 的 query 不被编码进 path
    url = BASE + urllib.parse.quote(path, safe="/?=&")
    data = json.dumps(body).encode() if body is not None else None
    r = urllib.request.Request(url, data=data, method=method, headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(r, timeout=30) as resp:
            raw = resp.read()
            return resp.status, (json.loads(raw) if raw else {})
    except urllib.error.HTTPError as e:
        raw = e.read()
        try:
            return e.code, (json.loads(raw) if raw else {})
        except json.JSONDecodeError:
            return e.code, {"raw": raw.decode("utf-8", "replace")}


def client_ts() -> str:
    n = datetime.now(timezone.utc)
    return n.strftime("%Y-%m-%dT%H:%M:%S.") + f"{n.microsecond // 1000:03d}Z"


class Rig:
    """一台夹具：动作封装 + 水位快照 + 断言收集 + 交错记录。"""

    def __init__(self, scenario: str):
        self.scenario = scenario
        self.checks: list[tuple[str, bool, str]] = []

    # ---------- 断言 ----------
    def check(self, name: str, cond: bool, detail: str = "") -> bool:
        self.checks.append((name, bool(cond), detail))
        print(f"  {'PASS' if cond else 'FAIL'}  {name}" + (f"  | {detail}" if detail else ""))
        return cond

    def summary(self) -> int:
        bad = [c for c in self.checks if not c[1]]
        print(f"\n[{self.scenario}] 共 {len(self.checks)} 断言，失败 {len(bad)}")
        return 1 if bad else 0

    # ---------- 夹具记录（末步回执/关闸回执时间戳顺序必须记入夹具） ----------
    def record(self, **kw):
        row = {"run": RUN_ID, "scenario": self.scenario, "记于": client_ts(), **kw}
        with open(RECORD_FILE, "a", encoding="utf-8") as f:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")

    # ---------- 基础动作 ----------
    def new_device(self) -> int:
        st, d = req("POST", "/待入网册", {"name": f"夹具-{self.scenario}", "serial": "FX-" + uuid.uuid4().hex[:10]})
        assert st == 200, d
        return d["id"]

    def open_gate(self, did: int) -> int:
        st, s = req("POST", "/配网闸/开闸", {"device_id": did})
        assert st == 200, s
        return s["id"]

    def issue(self, did: int, sid: int) -> int:
        st, c = req("POST", "/凭证匣/下发", {"device_id": did, "session_id": sid})
        assert st == 200, c
        return c["id"]

    def step(self, sid: int, inject: str | None = None) -> tuple[int, dict]:
        body = {"session_id": sid}
        if inject:
            body["inject_fail_at"] = inject
        return req("POST", "/握手轨/推进一步", body)

    def close(self, sid: int, inject: str | None = None) -> tuple[int, dict]:
        body = {"inject_fail_at": inject} if inject else None
        return req("POST", f"/配网闸/{sid}/关闸", body)

    def set_rules(self, **kw) -> dict:
        st, r = req("POST", "/配网规", kw)
        assert st == 200, r
        return r

    def rules(self) -> dict:
        st, r = req("GET", "/配网规")
        assert st == 200, r
        return r

    # ---------- 组合动作 ----------
    def prep_mid(self) -> tuple[int, int, int]:
        """备到「末步在途」：开闸→下证→两步，末步悬着。"""
        did = self.new_device()
        sid = self.open_gate(did)
        cid = self.issue(did, sid)
        for _ in range(2):
            st, h = self.step(sid)
            assert st == 200, h
        return did, sid, cid

    def prep_joined(self) -> tuple[int, int, int]:
        """备到「末步已落」：满三步已入网。"""
        did, sid, cid = self.prep_mid()
        st, h = self.step(sid)
        assert st == 200, h
        return did, sid, cid

    # ---------- 读侧 ----------
    def device(self, did: int) -> dict:
        st, rows = req("GET", "/待入网册")
        assert st == 200
        return next(r for r in rows if r["id"] == did)

    def lamp(self, did: int) -> str:
        st, rows = req("GET", "/在线灯")
        assert st == 200
        row = next((r for r in rows if r["device_id"] == did), None)
        return row["lamp"] if row else "无灯行"

    def session(self, sid: int) -> dict:
        st, rows = req("GET", "/配网闸")
        assert st == 200
        return next(r for r in rows if r["id"] == sid)

    def creds(self, did: int) -> list[dict]:
        st, rows = req("GET", "/凭证匣")
        assert st == 200
        return [r for r in rows if r["device_id"] == did]

    def marks(self, sid: int) -> list[dict]:
        st, rows = req("GET", "/回退痕")
        assert st == 200
        return [r for r in rows if r["session_id"] == sid]

    def verdicts(self, sid: int) -> list[dict]:
        st, rows = req("GET", "/核读廊/交错行")
        assert st == 200
        return [r for r in rows if r["session_id"] == sid]

    def receipts_raw(self, sid: int | None = None) -> list[dict]:
        """回执底账逐笔（含每条回执自己的 session_id 原字段）。"""
        path = "/核读廊/回执"
        if sid is not None:
            path += f"?session_id={sid}"
        st, rows = req("GET", path)
        assert st == 200, rows
        return rows

    def duipai(self) -> dict:
        st, r = req("GET", "/核读廊/对拍")
        assert st == 200
        return r

    # ---------- 水位 ----------
    def water_level(self, did: int, sid: int) -> dict:
        """交错水位：入网态、灯、会话、凭证、回退痕数、裁决数、规现读。"""
        return {
            "入网态": self.device(did)["join_state"],
            "灯": self.lamp(did),
            "会话": self.session(sid)["status"],
            "凭证": sorted((c["id"], c["status"]) for c in self.creds(did)),
            "回退痕数": len(self.marks(sid)),
            "裁决数": len(self.verdicts(sid)),
            "规": self.rules()["overlap_authority"],
        }

    # ---------- 交错记录辅助 ----------
    def receipts_of(self, sid: int) -> dict:
        """从交错行取末步/关闸回执时间戳（服务端权威）。"""
        vs = self.verdicts(sid)
        receipts = vs[0]["回执"] if vs else []
        out = {"末步回执_at": None, "关闸回执_at": None}
        for r in receipts:
            if r["kind"] == "末步回执":
                out["末步回执_at"] = r["at"]
            elif r["kind"] == "关闸回执" and out["关闸回执_at"] is None:
                out["关闸回执_at"] = r["at"]
        if vs:
            v = vs[0]
            out.update({"裁决": v["id"], "权威": v["authority"], "裁决序": v["ordering"],
                        "胜方": v["winner"], "结论": v["verdict"], "关闸角色": v["close_role"],
                        "凭证命运": v["cred_fate"]})
        return out
