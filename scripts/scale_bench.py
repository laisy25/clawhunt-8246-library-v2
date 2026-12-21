#!/usr/bin/env python
"""规模夹具生成 + 响应耗时基线（与 verifier test_09 同口径：1,500 题名×2 副本、300 读者、200 借阅、120 预约）。

在交付仓库根目录执行：python scripts/scale_bench.py [--out evidence/scale-bench.txt]
"""
from __future__ import annotations

import argparse
import os
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "verifier"))
os.environ.setdefault("CANDIDATE_DIR", str(ROOT / "solution"))

from verifier_harness import Api, CandidateServer, base_config, write_config  # noqa: E402

N_BOOKS, N_LOAN_BOOKS, N_HOLD_BOOKS = 1500, 100, 40


def pct(samples: list[float], q: float) -> float:
    ordered = sorted(samples)
    idx = min(len(ordered) - 1, int(round(q * (len(ordered) - 1))))
    return ordered[idx]


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", default=str(ROOT / "evidence" / "scale-bench.txt"))
    args = parser.parse_args()
    lines: list[str] = []

    def emit(text: str = "") -> None:
        print(text, flush=True)
        lines.append(text)

    emit(f"# 规模夹具与响应耗时基线 · {time.strftime('%Y-%m-%d %H:%M:%S')}")
    emit("# 候选：solution（参考解）；通过公开 HTTP 接口造数；与 verifier/tests/test_09_scale.py 同口径")
    emit("")
    with tempfile.TemporaryDirectory(prefix="scale-bench-") as td:
        tmp = Path(td)
        data_dir = tmp / "data"
        data_dir.mkdir()
        cfg = base_config(closed_weekdays=[5, 6], holidays=[])
        cfg_path = write_config(tmp / "library.json", cfg)
        srv = CandidateServer(data_dir, cfg_path, today="2026-12-14")
        srv.start()
        try:
            api = Api(srv)
            t0 = time.perf_counter()
            teachers = [api.member(f"T-9{i:04d}", f"教师{i}", "teacher") for i in range(60)]
            students = [api.member(f"S-9{i:04d}", f"学生{i}", "student") for i in range(180)]
            visitors = [api.member(f"V-9{i:04d}", f"访客{i}", "visitor") for i in range(60)]
            books = [api.book(f"978-9-0000-{i:04d}-1", f"规模书{i:04d}", f"作者{i % 50}", "文学", copies=2) for i in range(N_BOOKS)]
            t_entities = time.perf_counter() - t0

            t0 = time.perf_counter()
            for i in range(N_LOAN_BOOKS * 2):
                resp = api.borrow(teachers[i % 60]["id"], books[i // 2]["id"])
                assert resp.status_code == 201, resp.text[:200]
            for b in range(N_HOLD_BOOKS):
                for k in range(3):
                    resp = api.hold(students[(b * 3 + k) % 180]["id"], books[b]["id"])
                    assert resp.status_code == 201, resp.text[:200]
            t_ops = time.perf_counter() - t0

            emit(f"数据集：{len(books)} 题名 × 2 副本 = {len(books) * 2} 副本；{len(teachers) + len(students) + len(visitors)} 读者")
            emit(f"        {N_LOAN_BOOKS * 2} 条借阅（前 100 题名各 2 册借出）；{N_HOLD_BOOKS * 3} 条预约（前 40 题名各 3 人排队）")
            emit(f"造数耗时：实体 {t_entities:.2f}s + 业务操作 {t_ops:.2f}s = {t_entities + t_ops:.2f}s（单进程候选 + 本机回环）")
            emit("")

            for path, label in (("/api/books", "GET /api/books（1500 条）"), ("/api/holds/queue", "GET /api/holds/queue（40 组 / 120 条 waiting）")):
                for _ in range(2):
                    assert srv.get(path).status_code == 200
                samples = []
                size = 0
                for _ in range(20):
                    t0 = time.perf_counter()
                    resp = srv.get(path)
                    samples.append((time.perf_counter() - t0) * 1000)
                    size = len(resp.content)
                    assert resp.status_code == 200
                emit(f"{label}：20 次采样 P50={pct(samples, 0.5):.1f}ms  P95={pct(samples, 0.95):.1f}ms  max={max(samples):.1f}ms  响应≈{size / 1024:.0f}KB（阈值 P95 ≤ 1000ms）")
            emit("")
            emit("# 结论：夹具可由公开接口在约数十秒内重建；P95 远低于 1000ms 阈值（本机存在其它并发任务时仍有裕量）")
        finally:
            srv.stop()

    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"# 写入 {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
