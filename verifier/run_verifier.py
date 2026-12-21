#!/usr/bin/env python
"""独立 verifier 入口。

用法（在交付仓库根目录）：
  python verifier/run_verifier.py --target starter --out evidence/tests.txt
  python verifier/run_verifier.py --target solution --out evidence/solution-verifier.txt --screenshots evidence/ui
  python verifier/run_verifier.py --target starter --out evidence/starter-fail.txt
  python verifier/run_verifier.py --target negative/partial --out evidence/partial-fail.txt

退出码：0 = 全部检查通过；1 = 有失败或候选不可用；2 = 用法错误。
"""
from __future__ import annotations

import argparse
import os
import subprocess
import sys
import time
from pathlib import Path

VERIFIER_DIR = Path(__file__).resolve().parent
REPO_ROOT = VERIFIER_DIR.parent
PYTHON = sys.executable


def main() -> int:
    parser = argparse.ArgumentParser(description="青禾图书馆 v2 独立 verifier")
    parser.add_argument("--target", default=str(REPO_ROOT / "starter"), help="候选工作区目录（含 run.py）")
    parser.add_argument("--out", default=None, help="把完整原始输出写入该文件（UTF-8）")
    parser.add_argument("--screenshots", default=None, help="UI 截图保存目录")
    parser.add_argument("--keyword", default=None, help="只跑匹配的 pytest 用例（调试用）")
    parser.add_argument("--timeout", type=int, default=1200, help="整体超时秒数")
    args = parser.parse_args()

    target = Path(args.target).resolve()
    lines: list[str] = []

    def emit(text: str = "") -> None:
        print(text, flush=True)
        lines.append(text)

    emit(f"# 青禾社区图书馆 v2 · 独立 verifier")
    emit(f"# 运行时间: {time.strftime('%Y-%m-%d %H:%M:%S')}")
    emit(f"# 候选工作区: {target}")
    emit("")

    if not target.is_dir() or not (target / "run.py").is_file():
        emit(f"FAIL: 候选目录不可用（不存在或缺少 run.py）：{target}")
        emit("")
        emit("# verifier exit=1")
        if args.out:
            out = Path(args.out)
            out.parent.mkdir(parents=True, exist_ok=True)
            out.write_text("\n".join(lines) + "\n", encoding="utf-8")
        return 1

    env = os.environ.copy()
    env.update(
        {
            "CANDIDATE_DIR": str(target),
            "PYTHONPATH": str(VERIFIER_DIR) + os.pathsep + env.get("PYTHONPATH", ""),
            "PYTHONIOENCODING": "utf-8",
            "PYTHONUNBUFFERED": "1",
        }
    )
    if args.screenshots:
        shots = Path(args.screenshots).resolve()
        shots.mkdir(parents=True, exist_ok=True)
        env["VERIFIER_SCREENSHOTS"] = str(shots)

    cmd = [
        PYTHON,
        "-m",
        "pytest",
        str(VERIFIER_DIR / "tests"),
        "-q",
        "--tb=short",
        "-p",
        "no:randomly",
        "-p",
        "no:cacheprovider",
    ]
    if args.keyword:
        cmd += ["-k", args.keyword]

    started = time.time()
    try:
        proc = subprocess.run(
            cmd,
            cwd=str(REPO_ROOT),
            env=env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=args.timeout,
        )
        raw = (proc.stdout or "") + (("\n[stderr]\n" + proc.stderr) if proc.stderr and proc.stderr.strip() else "")
        rc = proc.returncode
    except subprocess.TimeoutExpired as exc:
        raw = f"TIMEOUT after {args.timeout}s\n" + (exc.stdout or "") + "\n" + (exc.stderr or "")
        rc = 1

    for line in raw.splitlines():
        print(line, flush=True)
        lines.append(line)

    elapsed = time.time() - started
    emit("")
    emit(f"# verifier exit={rc} elapsed={elapsed:.1f}s")
    if rc == 0:
        emit("# 结论: 全部检查通过")
    else:
        emit("# 结论: 存在失败检查项（未通过）")

    if args.out:
        out = Path(args.out)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text("\n".join(lines) + "\n", encoding="utf-8")
        emit(f"# 原始输出已写入 {out}")
    return 0 if rc == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
