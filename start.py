#!/usr/bin/env python3
"""Start or stop only the verified local product instance for the chosen data directory."""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import signal
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import webbrowser

from backend.config import APP_ID, SOURCE_ROOT, DataDirectoryLock, data_directory, read_process
from backend.domain import WorkbenchError


def health(url):
    parsed = urllib.parse.urlsplit(url)
    if parsed.scheme != "http" or parsed.hostname != "127.0.0.1" or not parsed.port:
        return None
    try:
        with urllib.request.urlopen(url + "/health", timeout=0.5) as response:
            value = json.load(response)
            return value if isinstance(value, dict) else None
    except (OSError, ValueError, urllib.error.URLError):
        return None


def owned(value, data_dir, mode):
    return bool(
        value
        and value.get("app") == APP_ID
        and value.get("instance_root") == str(SOURCE_ROOT)
        and value.get("data_root") == str(data_dir)
        and value.get("mode") == mode
    )


def stop(data_dir, mode):
    meta = read_process(data_dir)
    value = health(meta.get("url", ""))
    if not value:
        print("该数据目录的服务未运行，已保存记录仍保留。")
        return
    if not owned(value, data_dir, mode):
        raise WorkbenchError("该地址由其它程序、代码目录或模式使用，未停止它", 409)
    pid = value.get("pid")
    if (
        not isinstance(pid, int)
        or pid <= 1
        or pid != meta.get("pid")
        or not value.get("run_id")
        or value["run_id"] != meta.get("run_id")
    ):
        raise WorkbenchError("服务身份无法核对，未发送停止指令", 409)
    os.kill(pid, signal.SIGTERM)
    for _ in range(80):
        if not health(meta["url"]):
            try:
                with DataDirectoryLock(data_dir):
                    print("本机工作台已停止，SQLite 与项目资料保留。")
                    return
            except WorkbenchError:
                pass
        time.sleep(0.1)
    raise WorkbenchError("停止尚未完成，请稍后核对本实例", 409)


def main():
    command = argparse.ArgumentParser(description="FDE 个人本机工作台；源码与用户数据分开保存")
    command.add_argument("--port", type=int, default=8776)
    command.add_argument("--data-dir", type=Path)
    command.add_argument("--mode", choices=["personal", "demo"], default="personal")
    command.add_argument("--no-browser", action="store_true")
    command.add_argument("--stop", action="store_true")
    args = command.parse_args()
    try:
        data_dir = data_directory(args.data_dir, args.mode)
        if args.stop:
            stop(data_dir, args.mode)
            return
        if not 1024 <= args.port <= 65535:
            raise WorkbenchError("端口应在 1024–65535 之间")
        url = f"http://127.0.0.1:{args.port}"
        meta = read_process(data_dir)
        previous = health(meta.get("url", ""))
        if previous and (not owned(previous, data_dir, args.mode) or meta.get("url") != url):
            raise WorkbenchError("该数据目录已有服务，请按原模式和代码目录停止它后再更换端口", 409)
        value = health(url)
        if value and not owned(value, data_dir, args.mode):
            raise WorkbenchError("端口已被其它程序或其它实例占用，未停止或打开它，请用 --port 更换端口", 409)
        if not value:
            with socket.socket() as probe:
                probe.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
                try:
                    probe.bind(("127.0.0.1", args.port))
                except OSError as exc:
                    raise WorkbenchError("端口已被其它程序占用，请用 --port 更换端口", 409) from exc
            try:
                import fastapi  # noqa: F401
                import sqlalchemy  # noqa: F401
                import uvicorn  # noqa: F401
            except ImportError as exc:
                raise WorkbenchError(
                    "缺少锁定依赖。请运行 uv sync --frozen，再用 uv run python start.py 启动"
                ) from exc
            if data_dir.is_symlink():
                raise WorkbenchError("用户数据目录不能是符号链接", 403)
            logs = data_dir / "logs"
            if logs.is_symlink():
                raise WorkbenchError("日志目录不能是符号链接", 403)
            logs.mkdir(parents=True, exist_ok=True)
            log_path = logs / "service.log"
            if log_path.is_symlink():
                raise WorkbenchError("日志文件不能是符号链接", 403)
            with log_path.open("ab") as log:
                process = subprocess.Popen(
                    [
                        sys.executable,
                        "-m",
                        "backend",
                        "serve",
                        "--data-dir",
                        str(data_dir),
                        "--mode",
                        args.mode,
                        "--port",
                        str(args.port),
                    ],
                    cwd=SOURCE_ROOT,
                    stdin=subprocess.DEVNULL,
                    stdout=log,
                    stderr=log,
                    start_new_session=True,
                )
            for _ in range(200):
                value = health(url)
                if owned(value, data_dir, args.mode) and value.get("pid") == process.pid:
                    break
                if process.poll() is not None:
                    raise WorkbenchError("服务未启动，请检查日志：" + str(log_path), 409)
                time.sleep(0.1)
            else:
                process.terminate()
                raise WorkbenchError("服务启动超时，请检查日志：" + str(log_path), 409)
        print("FDE 工作台已启动：" + url + "/")
        print("运行模式：" + args.mode + "；数据：" + str(data_dir))
        print("停止时使用相同 --data-dir、--mode 并添加 --stop。")
        if not args.no_browser:
            webbrowser.open(url + "/")
    except (WorkbenchError, OSError, ValueError) as exc:
        raise SystemExit(str(exc)) from None


if __name__ == "__main__":
    main()
