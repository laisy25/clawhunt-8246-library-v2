"""启动入口：python run.py [--host 127.0.0.1] [--port 8000]

环境变量：
  LIB_CONFIG    配置文件路径（默认 config/library.json）
  LIB_DATA_DIR  数据目录（默认 data/；数据库 library.db）
  LIB_TODAY     业务日期 YYYY-MM-DD（默认取服务器本地日期）
"""
from __future__ import annotations

import argparse
import os

import uvicorn

from app.main import create_app


def main() -> None:
    parser = argparse.ArgumentParser(description="青禾社区图书馆借阅系统")
    parser.add_argument("--host", default=os.environ.get("LIB_HOST", "127.0.0.1"))
    parser.add_argument("--port", type=int, default=int(os.environ.get("LIB_PORT", "8000")))
    args = parser.parse_args()
    uvicorn.run(create_app(), host=args.host, port=args.port, log_level="warning")


if __name__ == "__main__":
    main()
