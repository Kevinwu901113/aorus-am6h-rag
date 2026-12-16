"""Unified entry point for the local AM6H assistant."""
import argparse
from contextlib import contextmanager
from datetime import datetime, timezone
import json
from pathlib import Path
import sys
from time import perf_counter
from uuid import uuid4

from .config import ARCH, PORT, ROOT
from .transport import HOST, StreamError, client_events, make_server


def _port(text):
    port = int(text)
    if not 1 <= port <= 65535:
        raise argparse.ArgumentTypeError("端口范围为 1–65535")
    return port


def parser():
    p = argparse.ArgumentParser(prog="am6h", description="AM6H 本地硬件助手，默认进入交互问答")
    sub = p.add_subparsers(dest="command")
    sub.add_parser("profile", help="查看已冻结的推理与检索配置")
    sub.add_parser("doctor", help="检查依赖、知识清单、模型指纹和本地引擎文件")
    prep = sub.add_parser("prepare", help="导入已有权重，或显式下载固定版本")
    prep.add_argument("--gguf", type=Path, help="本机 Qwen3.5-2B Q4_K_M GGUF 文件")
    prep.add_argument("--e5-dir", type=Path, help="含 model.onnx 与 tokenizer.json 的目录")
    prep.add_argument("--download", action="store_true", help="仅从固定公开地址补齐缺失权重")
    chat = sub.add_parser("chat", help="加载一次，连续提问，每题独立")
    ask = sub.add_parser("ask", help="单次问答，默认自动加载、退出时释放")
    ask.add_argument("question", help="繁体中文、英文或混合问题")
    serve = sub.add_parser("serve", help="启动本机网页和 HTTP SSE 服务")
    serve.add_argument("--port", type=_port, default=PORT)
    for command in (ask, chat):
        command.add_argument("--port", type=_port, help="连接已启动的本地服务，避免重复加载模型")
        command.add_argument("--timing", action="store_true", help="显示首段和结束耗时")
    for command in (serve, ask, chat):
        command.add_argument("--audit", action="store_true", help="在本地追加无原文的审计记录")
    sub.add_parser("test", help="运行本地测试，无需 GPU")
    smoke = sub.add_parser("smoke", help="用本地 GPU 实测问答、拒答和串流，输出逐帧记录")
    smoke.add_argument("--rounds", type=int, choices=range(1, 11), default=1)
    smoke.add_argument("--out", type=Path, help="结果写入新文件，默认在 runs/ 下")
    check = sub.add_parser("check", help="从 smoke 结果独立复算客户端时间")
    check.add_argument("path", type=Path)
    return p


def _json(obj):
    print(json.dumps(obj, ensure_ascii=False, indent=2))


def _with_audit(run, file):
    """Only server-side, structured decisions. No question or generated text."""
    def record(question, emit):
        req_id = uuid4().hex
        row = {"id": req_id, "at": datetime.now(timezone.utc).isoformat(), "profile": ARCH.profile}
        try:
            audit = run(question, emit)
            row.update(audit)
            return audit
        except Exception as exc:
            row.update(getattr(exc, "am6h_audit", {}))
            row["error"] = type(exc).__name__
            raise
        finally:
            row["id"] = row.get("request_id", req_id)
            file.write(json.dumps(row, ensure_ascii=False, separators=(",", ":")) + "\n")
            file.flush()
    return record


@contextmanager
def _runner(args):
    if args.command != "serve" and args.port is not None:
        if args.audit:
            raise ValueError("连接已有服务时，请在 serve 端启用 --audit")
        def remote(q, emit):
            for frame in client_events(q, args.port):
                emit(frame)
        yield remote
        return
    from .app import Assistant
    from .runtime import runtime
    print(f"启动 {ARCH.profile} …", file=sys.stderr, flush=True)
    with runtime() as (engine, model):
        run = Assistant(engine, model).run
        if args.audit:
            directory = ROOT / "runs"
            directory.mkdir(exist_ok=True)
            with (directory / "audit.jsonl").open("a", encoding="utf-8") as file:
                yield _with_audit(run, file)
        else:
            yield run


def _answer(run, question, timing):
    start = perf_counter()
    first = None
    count = 0
    done = None

    def receive(event):
        nonlocal first, count, done
        elapsed = (perf_counter() - start) * 1000
        if event["type"] == "delta":
            if first is None:
                first = elapsed
            print(event["text"], end="", flush=True)
            count += 1
        elif event["type"] == "done" and count:
            print(flush=True)
            done = event
            if timing:
                print(f"segments={count} first={first:.1f}ms total={elapsed:.1f}ms action={event['action']}",
                      file=sys.stderr)
        else:
            raise StreamError("响应未完成，后续内容已停止显示")

    run(question, receive)
    if not done:
        raise StreamError("未收到结束事件")
    return 2 if done["partial"] else 0


def _interact(args):
    with _runner(args) as run:
        if args.command == "serve":
            with make_server(run, args.port) as server:
                print(f"本机问答 http://{HOST}:{server.server_port}/", flush=True)
                print(f"POST http://{HOST}:{server.server_port}/ask", flush=True)
                server.serve_forever(poll_interval=0.2)
        elif args.command == "ask":
            return _answer(run, args.question, args.timing)
        else:
            print("AM6H 已就绪。每题独立，输入 /exit 退出。", file=sys.stderr)
            while True:
                try:
                    q = input("AM6H > " if sys.stdin.isatty() else "").strip()
                except EOFError:
                    break
                if q == "/exit":
                    break
                if q:
                    try:
                        _answer(run, q, args.timing)
                    except (ValueError, StreamError) as exc:
                        print(f"\n{exc}", file=sys.stderr)
    return 0


def main(argv=None):
    if argv is None:
        # Windows pipes may default to a legacy code page even in UTF-8 shells.
        for stream in (sys.stdin, sys.stdout, sys.stderr):
            if hasattr(stream, "reconfigure"):
                stream.reconfigure(encoding="utf-8")
        argv = sys.argv[1:]
    args = parser().parse_args(argv or ["chat"])
    try:
        if args.command == "prepare":
            from .assets import prepare
            prepare(args.gguf, args.e5_dir, args.download)
            print("生成模型与 E5 权重校验通过。")
        elif args.command in ("profile", "doctor"):
            from .runtime import doctor, profile, verify_profile
            verify_profile()
            _json(profile() if args.command == "profile" else doctor())
        elif args.command == "test":
            import unittest
            suite = unittest.defaultTestLoader.discover(str(ROOT / "tests"))
            if suite.countTestCases() == 0:
                raise RuntimeError("未找到测试")
            return int(not unittest.TextTestRunner(verbosity=2).run(suite).wasSuccessful())
        elif args.command == "smoke":
            from .smoke import smoke
            from .check import check
            output = args.out or ROOT / "runs" / f"smoke-{uuid4().hex[:12]}.json"
            smoke(output, args.rounds)
            _json({"path": str(output.resolve()), "result": check(output)["all"]})
        elif args.command == "check":
            from .check import check
            _json(check(args.path))
        else:
            return _interact(args)
    except KeyboardInterrupt:
        return 130
    except (OSError, ValueError, RuntimeError, ImportError, AssertionError, KeyError) as exc:
        print(f"\nAM6H {args.command} 失败 ({type(exc).__name__}) {exc}", file=sys.stderr)
        return 1
    return 0
