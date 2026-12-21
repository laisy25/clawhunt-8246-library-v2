#!/usr/bin/env python
"""一键复跑全部证据（在交付仓库根目录执行）。

按顺序运行 5 个候选：
  solution         参考解 → 应全部通过（evidence/tests.txt + evidence/ui/）
  starter          初始 workspace（v1）→ 应失败（evidence/starter-fail.txt）
  negative/empty   空提交（无 run.py）→ 应失败（evidence/empty-fail.txt）
  negative/partial 部分实现 + 硬编码 + 缺页面联动 → 应失败（evidence/partial-fail.txt）
  alternate        不同内部实现（前端/存储/排序）→ 应全部通过（evidence/alternate-pass.txt + evidence/ui-alt/）

用法：python scripts/run_evidence.py [--only solution,starter,...]
总耗时约 15–20 分钟（取决于机器）；每个候选的完整原始输出写入 evidence/。
"""
from __future__ import annotations

import argparse
import subprocess
import sys
import time
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
VERIFIER = REPO_ROOT / "verifier" / "run_verifier.py"

RUNS = [
    ("solution", "tests.txt", ["--screenshots", "evidence/ui"]),
    ("starter", "starter-fail.txt", []),
    ("negative/empty", "empty-fail.txt", []),
    ("negative/partial", "partial-fail.txt", []),
    ("alternate", "alternate-pass.txt", ["--screenshots", "evidence/ui-alt"]),
]


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--only", default=None, help="逗号分隔，只跑指定候选（如 solution,starter）")
    args = parser.parse_args()
    only = set(args.only.split(",")) if args.only else None
    results = []
    for target, out, extra in RUNS:
        if only and target not in only:
            continue
        out_path = REPO_ROOT / "evidence" / out
        cmd = [
            sys.executable,
            str(VERIFIER),
            "--target",
            str(REPO_ROOT / target),
            "--out",
            str(out_path),
            *extra,
        ]
        print(f"\n=== [{target}] -> evidence/{out} ===", flush=True)
        started = time.time()
        proc = subprocess.run(cmd, cwd=str(REPO_ROOT))
        elapsed = time.time() - started
        results.append((target, out, proc.returncode, elapsed))
        print(f"--- [{target}] exit={proc.returncode} elapsed={elapsed:.1f}s", flush=True)

    print("\n=== 汇总 ===")
    for target, out, rc, elapsed in results:
        print(f"{target:18s} exit={rc}  {elapsed:6.1f}s  evidence/{out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
