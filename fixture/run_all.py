#!/usr/bin/env python3
"""一把复跑：自起服务（或沿用 FIXTURE_BASE_URL 指向的服务），顺序跑 S1–S4。

  python fixture/run_all.py                 # 自起 uvicorn + 临时库
  FIXTURE_BASE_URL=http://127.0.0.1:12500/api python fixture/run_all.py   # 打 docker 起的服务
"""
import os
import subprocess
import sys
import tempfile
import time
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FIXTURE = os.path.join(ROOT, "fixture")
SCRIPTS = [
    "s1_两序与半截.py",
    "s2_同时落.py",
    "s3_对拍与脏态.py",
    "s4_凭证命运与旁证.py",
    "s5_甲乙落点.py",
    "s6_重启指认.py",
]
HEALTH = "/%E5%81%A5%E5%BA%B7"  # base 已含 /api


def wait_health(base: str, timeout: float = 25) -> bool:
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            with urllib.request.urlopen(base + HEALTH, timeout=2) as r:
                if r.status == 200:
                    return True
        except Exception:
            time.sleep(0.4)
    return False


def main() -> int:
    base = os.environ.get("FIXTURE_BASE_URL")
    server = None
    if not base:
        port = int(os.environ.get("FIXTURE_PORT", "18399"))
        base = f"http://127.0.0.1:{port}/api"
        tmpdb = os.path.join(tempfile.mkdtemp(prefix="netbond-fixture-"), "fixture.db")
        server = subprocess.Popen(
            [sys.executable, "-m", "uvicorn", "app.main:app", "--port", str(port)],
            cwd=os.path.join(ROOT, "backend"),
            env={**os.environ, "NETBOND_DB": tmpdb},
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        if not wait_health(base):
            print("服务拉起失败（需要 fastapi/uvicorn 环境，或改用 FIXTURE_BASE_URL 打现成服务）")
            server.kill()
            return 1
        print(f"夹具自起服务 {base}（临时库 {tmpdb}）")
    env = {**os.environ, "FIXTURE_BASE_URL": base}
    rc = 0
    try:
        for s in SCRIPTS:
            print(f"\n===== {s} =====")
            p = subprocess.run([sys.executable, os.path.join(FIXTURE, s)], env=env)
            rc = rc or p.returncode
    finally:
        if server:
            server.terminate()
            try:
                server.wait(5)
            except Exception:
                server.kill()
    print("\n===== 总评:", "全部通过" if rc == 0 else "有失败", "=====")
    print(f"夹具记录（末步/关闸回执时间戳顺序）: {os.path.join(FIXTURE, 'out', '交错记录.jsonl')}")
    return rc


if __name__ == "__main__":
    sys.exit(main())
