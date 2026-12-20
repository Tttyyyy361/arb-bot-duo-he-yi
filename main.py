#!/usr/bin/env python3
"""多平台可选极速高频价差监控 & 自动交易系统（多合一版）。

  python main.py serve  [--host 0.0.0.0] [--port 8920] [--internal-port 18921]
  python main.py passwd [--generate]
"""
from __future__ import annotations

import argparse
import asyncio
import getpass
import logging
import os
import secrets
import signal
import ssl
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))


def setup_logging(level: str = "INFO") -> None:
    logging.basicConfig(
        level=getattr(logging, level, logging.INFO),
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
        datefmt="%m-%d %H:%M:%S",
        stream=sys.stdout,
    )
    logging.Formatter.converter = lambda *args: time.gmtime(time.time() + 8 * 3600)
    logging.getLogger("aiohttp.access").setLevel(logging.WARNING)


def cmd_passwd(args: argparse.Namespace) -> int:
    from duobot.config import ConfigError
    from duobot.web import Auth

    os.makedirs(args.data, mode=0o700, exist_ok=True)
    auth = Auth(os.path.join(args.data, "auth.json"))
    if args.generate:
        password = secrets.token_urlsafe(15)
    else:
        password = getpass.getpass("新的面板密码（至少 8 位）：")
        if password != getpass.getpass("再输一遍："):
            print("两次输入不一致，未修改。")
            return 2
    try:
        auth.set_password(password)
    except ConfigError as exc:
        print(f"未修改：{exc}")
        return 2
    if args.generate:
        print(f"面板密码：{password}")
        print("请妥善保存此密码；忘记后可运行 ./install.sh --reset-password 重置。")
    else:
        print("面板密码已更新。")
    return 0


async def cmd_serve(args: argparse.Namespace) -> int:
    from duobot import __version__
    from duobot.supervisor import EngineSupervisor
    from duobot.web import LOCAL_HOSTS, Auth, DuoPanel

    log = logging.getLogger("duobot")
    os.makedirs(args.data, mode=0o700, exist_ok=True)
    auth = Auth(os.path.join(args.data, "auth.json"))
    if not auth.configured:
        print("尚未设置面板密码，请先运行：python main.py passwd --generate")
        return 2

    cert = args.cert or os.path.join(args.data, "tls", "cert.pem")
    key = args.key or os.path.join(args.data, "tls", "key.pem")
    context = None
    if not args.no_tls and os.path.exists(cert) and os.path.exists(key):
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.minimum_version = ssl.TLSVersion.TLSv1_2
        context.load_cert_chain(cert, key)
    if context is None and args.host not in LOCAL_HOSTS:
        why = "指定了 --no-tls" if args.no_tls else f"缺少 TLS 证书（{cert}）"
        print(
            f"拒绝启动：监听 {args.host} 对外网开放，但{why}。\n"
            "私钥与密码必须经由 HTTPS 加密传输。请重新运行 ./install.sh 生成证书，或使用 --host 127.0.0.1。"
        )
        return 2

    sup = EngineSupervisor(
        data_dir=args.data,
        engine_bin=args.engine_bin,
        signer_lib=args.signer,
        internal_port=args.internal_port,
    )
    panel = DuoPanel(sup, auth, args.host, args.port, context)
    log.info("多合一极速价差对冲 v%s ｜ 数据目录 %s ｜ 内部引擎端口 %d", __version__, args.data, args.internal_port)
    try:
        await panel.start()
    except OSError as exc:
        print(f"面板监听失败（端口 {args.port} 被占用？）：{exc}")
        return 2
    await sup.start()

    loop = asyncio.get_running_loop()
    stopping = asyncio.Event()
    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(sig, stopping.set)
        except NotImplementedError:
            pass
    await stopping.wait()
    log.info("正在优雅停机：先停面板，再等待高频引擎排空在途订单…")
    await panel.stop()
    await sup.shutdown()
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("command", nargs="?", default="serve", choices=["serve", "passwd"])
    parser.add_argument("--data", default=os.path.join(HERE, "data"), help="持久化数据目录")
    parser.add_argument("--host", default="0.0.0.0")
    parser.add_argument("--port", type=int, default=8920)
    parser.add_argument("--internal-port", type=int, default=18921)
    parser.add_argument("--cert", default="")
    parser.add_argument("--key", default="")
    parser.add_argument("--no-tls", action="store_true")
    parser.add_argument("--engine-bin", default=os.path.join(HERE, "bin", "arb-web"))
    parser.add_argument("--signer", default=os.path.join(HERE, "lib", "lighter-signer-linux-amd64.so"))
    parser.add_argument("--generate", action="store_true")
    args = parser.parse_args()
    os.umask(0o077)
    if args.command == "passwd":
        return cmd_passwd(args)
    setup_logging()
    try:
        return asyncio.run(cmd_serve(args))
    except KeyboardInterrupt:
        return 130


if __name__ == "__main__":
    sys.exit(main())
