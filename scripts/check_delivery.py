#!/usr/bin/env python
"""交付物合规自检（来源/授权/隐私/快照指纹/证据计数/用例收集）。

用法：python scripts/check_delivery.py [--out evidence/delivery-check.txt]
退出码 0 = 全部通过；1 = 有失败项。
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import sqlite3
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DEPENDENCIES = {
    "Python": "PSF",
    "FastAPI": "MIT",
    "Starlette": "BSD",
    "Pydantic": "MIT",
    "Uvicorn": "BSD",
    "pytest": "MIT",
    "httpx": "BSD",
    "Playwright": "Apache",
}
REQUIRED_FILES = [
    "task/TASK.md",
    "starter/run.py",
    "starter/scripts/seed.py",
    "starter/data/library.db",
    "starter/tests/test_v1.py",
    "solution/run.py",
    "solution/app/service.py",
    "verifier/run_verifier.py",
    "verifier/oracle.py",
    "verifier/model_oracle.py",
    "verifier/fixtures/library-v1.db",
    "verifier/README.md",
    "verifier/DESIGN.md",
    "negative/empty/README.md",
    "negative/partial/run.py",
    "alternate/run.py",
    "README.md",
    "LICENSE",
    "SOURCE_AND_LICENSE.md",
    "evidence/tests.txt",
    "evidence/starter-fail.txt",
    "evidence/empty-fail.txt",
    "evidence/partial-fail.txt",
    "evidence/alternate-pass.txt",
    "evidence/summary.md",
    "evidence/review-independent.md",
    "evidence/env.txt",
    "evidence/delivery-check.txt",
    "scripts/run_evidence.py",
]
EXPECTED_TEST_COUNT = 80
SUSPICIOUS_PATTERNS = {
    "email": re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}"),
    "cn_mobile": re.compile(r"(?<!\d)1[3-9]\d{9}(?!\d)"),
    "id_card": re.compile(r"(?<!\d)\d{17}[\dXx](?!\d)"),
    "api_key": re.compile(r"(sk-[A-Za-z0-9]{16,}|ghp_[A-Za-z0-9]{20,}|AKIA[0-9A-Z]{16})"),
    "password_assign": re.compile(r"(?i)(password|passwd|secret|token)\s*[:=]\s*['\"][^'\"]{8,}['\"]"),
}
SCAN_DIRS = ["task", "starter", "solution", "verifier", "scripts", "negative", "alternate"]
SCAN_FILES = ["README.md", "LICENSE", "SOURCE_AND_LICENSE.md"]


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    h.update(path.read_bytes())
    return h.hexdigest()


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", default=str(ROOT / "evidence" / "delivery-check.txt"))
    args = parser.parse_args()

    lines: list[str] = []
    failures: list[str] = []

    def emit(text: str = "") -> None:
        print(text, flush=True)
        lines.append(text)

    def check(name: str, ok: bool, detail: str = "") -> None:
        emit(f"{'PASS' if ok else 'FAIL'}  {name}" + (f" — {detail}" if detail else ""))
        if not ok:
            failures.append(name)

    emit(f"# 交付物合规自检 · {time.strftime('%Y-%m-%d %H:%M:%S')}")
    emit(f"# repo = {ROOT}")
    emit("")

    # 1) 文件齐全
    missing = [f for f in REQUIRED_FILES if not (ROOT / f).is_file()]
    check("必需文件齐全", not missing, f"缺 {missing}" if missing else f"{len(REQUIRED_FILES)} 个文件均在")

    # 2) 授权文本
    license_text = (ROOT / "LICENSE").read_text(encoding="utf-8")
    check("LICENSE 为 MIT", "MIT License" in license_text and "Copyright (c) 2026" in license_text)
    src_text = (ROOT / "SOURCE_AND_LICENSE.md").read_text(encoding="utf-8")
    missing_deps = [f"{name}/{lic}" for name, lic in DEPENDENCIES.items() if not (name in src_text and lic in src_text)]
    check("依赖许可证清单完整", not missing_deps, f"缺 {missing_deps}" if missing_deps else f"{len(DEPENDENCIES)} 项")
    check("授权覆盖 AI 训练与评测", "AI 模型训练" in src_text and "MIT" in src_text and "改写" in src_text)
    check("来源声明为原创合成数据", "原创" in src_text and "合成数据" in src_text and "真实生产数据" in src_text)

    # 3) 快照指纹
    starter_db = ROOT / "starter/data/library.db"
    fixture_db = ROOT / "verifier/fixtures/library-v1.db"
    h_starter = sha256(starter_db)
    h_fixture = sha256(fixture_db)
    check("快照与迁移 fixture 同哈希", h_starter == h_fixture, f"{h_starter[:16]}…")

    # 4) seed.py 可重建同哈希快照（确定性）
    with tempfile.TemporaryDirectory(prefix="seedcheck-") as td:
        out = Path(td) / "library.db"
        proc = subprocess.run(
            [sys.executable, str(ROOT / "starter/scripts/seed.py"), "--out", str(out)],
            cwd=str(ROOT / "starter"),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
        seeded_ok = proc.returncode == 0 and out.exists() and sha256(out) == h_starter
        check("seed.py 可重建同哈希快照", seeded_ok, (proc.stderr or proc.stdout).strip()[-120:] if not seeded_ok else h_starter[:16] + "…")

    # 5) 合成数据：读者/题名/借阅为虚构；无手机号/邮箱/身份证/凭证
    conn = sqlite3.connect(starter_db)
    conn.row_factory = sqlite3.Row
    members = conn.execute("SELECT card_no, name, tier FROM members ORDER BY id").fetchall()
    books = conn.execute("SELECT isbn, title, author FROM books ORDER BY id").fetchall()
    loans = conn.execute("SELECT COUNT(*) AS n FROM loans").fetchone()["n"]
    copies = conn.execute("SELECT COUNT(*) AS n FROM copies").fetchone()["n"]
    conn.close()
    check(
        "快照规模符合说明（8/6/11/8）",
        len(members) == 8 and len(books) == 6 and copies == 11 and loans == 8,
        f"members={len(members)} books={len(books)} copies={copies} loans={loans}",
    )
    db_dump = "\n".join(
        [f"{m['card_no']}|{m['name']}|{m['tier']}" for m in members]
        + [f"{b['isbn']}|{b['title']}|{b['author']}" for b in books]
    )
    db_hits = {name: pat.findall(db_dump) for name, pat in SUSPICIOUS_PATTERNS.items()}
    db_hits = {k: v for k, v in db_hits.items() if v}
    check("快照数据无手机号/邮箱/身份证/凭证", not db_hits, str(db_hits) if db_hits else "0 命中")

    # 6) 仓库文本扫描（排除 evidence 原始日志与 .git）
    hits: dict[str, list[str]] = {}
    scan_paths: list[Path] = [ROOT / f for f in SCAN_FILES]
    for d in SCAN_DIRS:
        for p in (ROOT / d).rglob("*"):
            if not p.is_file():
                continue
            if p.suffix.lower() in {".pyc", ".png", ".jpg", ".db", ".pyo"} or "__pycache__" in p.parts or ".pytest_cache" in p.parts:
                continue
            scan_paths.append(p)
    for p in scan_paths:
        try:
            text = p.read_text(encoding="utf-8", errors="ignore")
        except Exception:  # noqa: BLE001
            continue
        for name, pat in SUSPICIOUS_PATTERNS.items():
            for m in pat.findall(text):
                # 允许测试用例里故意构造的“非法 Idempotency-Key”等；这里只记录可疑项
                hits.setdefault(name, []).append(f"{p.relative_to(ROOT)}: {m[:40]}")
    check("源码/文档无手机号/邮箱/身份证/凭证", not hits, str({k: v[:3] for k, v in hits.items()}) if hits else f"扫描 {len(scan_paths)} 个文件，0 命中")

    # 7) 测试文件数与用例收集数
    test_files = sorted((ROOT / "verifier/tests").glob("test_*.py"))
    check("测试文件为 11 个", len(test_files) == 11, str([p.name for p in test_files]))
    import os as _os

    env = _os.environ.copy()
    env["PYTHONPATH"] = str(ROOT / "verifier") + _os.pathsep + env.get("PYTHONPATH", "")
    env["PYTHONIOENCODING"] = "utf-8"
    proc = subprocess.run(
        [sys.executable, "-m", "pytest", str(ROOT / "verifier/tests"), "--collect-only", "-q", "-p", "no:randomly", "-p", "no:cacheprovider"],
        cwd=str(ROOT),
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    collect_out = (proc.stdout or "") + "\n" + (proc.stderr or "")
    m = re.search(r"(\d+)\s+tests?\s+collected", collect_out)
    collected = int(m.group(1)) if m else -1
    check(f"verifier 用例收集数 = {EXPECTED_TEST_COUNT}", collected == EXPECTED_TEST_COUNT, f"collected={collected}" if collected >= 0 else collect_out.strip()[-200:])

    # 8) 证据计数与退出码
    def read(name: str) -> str:
        return (ROOT / "evidence" / name).read_text(encoding="utf-8", errors="replace")

    tests_txt = read("tests.txt")
    check("参考解证据：80 passed 且 exit=0", "80 passed" in tests_txt and "verifier exit=0" in tests_txt, tests_txt.splitlines()[-3] if tests_txt else "")
    alt_txt = read("alternate-pass.txt")
    check("alternate 证据：80 passed 且 exit=0", "80 passed" in alt_txt and "verifier exit=0" in alt_txt, alt_txt.splitlines()[-3] if alt_txt else "")
    empty_txt = read("empty-fail.txt")
    check("空提交证据：候选不可用且 exit=1", "候选目录不可用" in empty_txt and "verifier exit=1" in empty_txt)
    for label, name in (("starter", "starter-fail.txt"), ("partial", "partial-fail.txt")):
        txt = read(name)
        m2 = re.search(r"(\d+) failed, (\d+) passed", txt)
        check(f"{label} 证据：有失败且 exit=1", bool(m2) and "verifier exit=1" in txt, m2.group(0) if m2 else "未找到 failed/passed 汇总")

    # 9) 交付包内无真实客户/生产数据声明
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    check("README 说明全合成数据与仓库地址", ("全合成" in readme or "合成数据" in readme) and "github.com/laisy25/clawhunt-8246-library-v2" in readme)

    emit("")
    emit(f"# 结论: {'全部通过' if not failures else '失败项: ' + ', '.join(failures)}")
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text("\n".join(lines) + "\n", encoding="utf-8")
    emit(f"# 输出已写入 {out}")
    return 0 if not failures else 1


if __name__ == "__main__":
    sys.exit(main())
