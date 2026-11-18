"""命令行：python -m tcmagent.cli "发热恶寒，无汗而喘，脉浮紧" [--user u1] [--session xxx]"""
from __future__ import annotations

import argparse
import json

from .core.agent import get_agent
from .models import AskRequest


def main() -> None:
    ap = argparse.ArgumentParser(description="TCMRx Agent CLI")
    ap.add_argument("question", nargs="?")
    ap.add_argument("--user", default="cli")
    ap.add_argument("--session", default=None)
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--trace", action="store_true")
    args = ap.parse_args()
    agent = get_agent()
    sid = args.session

    def run(q: str) -> None:
        nonlocal sid
        r = agent.ask(AskRequest(question=q, user_id=args.user, session_id=sid))
        sid = r.session_id
        if args.json:
            print(r.model_dump_json(indent=2))
            return
        print(r.answer)
        if args.trace:
            print("\n--- 轨迹")
            for t in r.trace:
                print(f"[{t.ms:>4}ms] {t.step} ({t.tool}) {t.summary}")
        print(f"\n[风险 {r.risk} | 意图 {r.intent} | 会话 {sid}]")

    if args.question:
        run(args.question)
    else:
        print("交互模式（Ctrl+C 退出）")
        while True:
            try:
                q = input("\n你> ").strip()
            except (EOFError, KeyboardInterrupt):
                break
            if q:
                run(q)


if __name__ == "__main__":
    main()
