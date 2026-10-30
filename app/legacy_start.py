#!/usr/bin/env python3
"""启动/停止本包的独立演示实例；不接管其它目录的工作台。"""
from pathlib import Path
import argparse
import json
import os
import signal
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
import uuid
import webbrowser

PACKAGE_ROOT = Path(__file__).resolve().parent
RUNTIME = PACKAGE_ROOT / 'runtime'
PROCESS_FILE = RUNTIME / '服务进程.json'
APP_ID = 'fde-demo-workbench'


def health(url):
    try:
        with urllib.request.urlopen(url + '/health', timeout=.5) as response:
            value = json.load(response)
            return value if isinstance(value, dict) else None
    except (OSError, ValueError, urllib.error.URLError):
        return None


def owned(value):
    return bool(value and value.get('app') == APP_ID
                and value.get('instance_root') == str(PACKAGE_ROOT.resolve())
                and value.get('data_root') == str(RUNTIME.resolve()))


def port_available(port):
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        probe.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            probe.bind(('127.0.0.1', port))
            return True
        except OSError:
            return False


def stop_existing(fallback_url):
    meta = None
    if PROCESS_FILE.is_file() and not PROCESS_FILE.is_symlink():
        try:
            meta = json.loads(PROCESS_FILE.read_text())
        except (OSError, ValueError):
            pass
    url = meta.get('url', fallback_url) if isinstance(meta, dict) else fallback_url
    value = health(url)
    if not value:
        print('本包演示服务未运行，保存记录仍保留。')
        return
    if not owned(value):
        raise SystemExit('该地址由其它程序或其它解压目录使用，未停止它。请核对启动地址。')
    pid = value.get('pid')
    if not isinstance(pid, int) or pid <= 1 or (meta and meta.get('pid') != pid):
        raise SystemExit('本包服务进程无法核对，未发送停止指令。')
    os.kill(pid, signal.SIGTERM)
    for _ in range(40):
        if not health(url):
            print('本包演示服务已停止，runtime 中的保存记录仍保留。')
            return
        time.sleep(.1)
    raise SystemExit('停止尚未完成，请稍后核对本包服务进程。')


def main():
    parser = argparse.ArgumentParser(description='独立 FDE 演示；管理动作仅保存到本包模拟副本')
    parser.add_argument('--port', type=int, default=8776)
    parser.add_argument('--no-browser', action='store_true')
    parser.add_argument('--stop', action='store_true', help='停止本包实例，保留记录')
    parser.add_argument('--reset', action='store_true', help='停止本包服务，将旧 runtime 另存后重建模拟项目')
    args = parser.parse_args()
    if not 1024 <= args.port <= 65535:
        raise SystemExit('端口应在 1024–65535 之间。')
    if args.stop and args.reset:
        raise SystemExit('--stop 和 --reset 分别使用。')
    if RUNTIME.is_symlink():
        raise SystemExit('runtime 不能是符号链接，请使用本包内的实际目录。')
    url = f'http://127.0.0.1:{args.port}'
    if args.stop or args.reset:
        stop_existing(url)
        if args.stop:
            return
        if RUNTIME.exists():
            archives = PACKAGE_ROOT / '保存的演示记录'
            if archives.is_symlink():
                raise SystemExit('保存的演示记录目录不能是符号链接。')
            archives.mkdir(exist_ok=True)
            destination = archives / ('重置前-' + uuid.uuid4().hex[:10])
            RUNTIME.rename(destination)
            print('旧记录已另存：' + str(destination))
    RUNTIME.mkdir(exist_ok=True)
    if PROCESS_FILE.is_file() and not PROCESS_FILE.is_symlink():
        try:
            previous = json.loads(PROCESS_FILE.read_text())
        except (OSError, ValueError):
            previous = {}
        previous_url = previous.get('url') if isinstance(previous, dict) else None
        if previous_url and previous_url != url and owned(health(previous_url)):
            raise SystemExit('本包已在 ' + previous_url + '/ 运行。请先 --stop，再更换端口；不同时写同一套记录。')
    value = health(url)
    if value and not owned(value):
        raise SystemExit('端口已被其它程序或其它解压目录占用，未打开它。可使用 --port 指定另一端口。')
    if not value:
        if not port_available(args.port):
            raise SystemExit('端口已被其它程序占用，未停止或打开它。可使用 --port 指定另一端口。')
        with (RUNTIME / '服务日志.txt').open('ab') as log:
            process = subprocess.Popen([sys.executable, str(PACKAGE_ROOT / 'app' / 'server.py'),
                                        '--port', str(args.port)], cwd=PACKAGE_ROOT,
                                       stdin=subprocess.DEVNULL, stdout=log, stderr=log,
                                       start_new_session=True)
        for _ in range(100):
            value = health(url)
            if owned(value):
                PROCESS_FILE.write_text(json.dumps({'pid': process.pid, 'url': url,
                                                    'instance_root': str(PACKAGE_ROOT.resolve())},
                                                   ensure_ascii=False, indent=2) + '\n')
                break
            if process.poll() is not None:
                raise SystemExit('演示服务未启动，端口可能已被占用或输入材料缺失。请检查 runtime/服务日志.txt。')
            time.sleep(.1)
        else:
            process.terminate()
            raise SystemExit('演示服务启动超时，请检查 runtime/服务日志.txt。')
    print('独立演示已启动：' + url + '/')
    print('仅操作本包 runtime/演示项目 内的模拟项目，未接入真实客户目录。')
    print('停止：python3 start.py --stop；重置并另存旧记录：python3 start.py --reset')
    if not args.no_browser:
        webbrowser.open(url + '/')


if __name__ == '__main__':
    main()
