"""`agent-redteam run`: attack the agent under each defense configuration and write a report."""
from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

from dotenv import load_dotenv

from . import runner
from .defenses import CONFIGS
from .llm import Cache, LLMClient, RateLimited

DEFAULT_MODEL = "gemini/gemma-4-26b-a4b-it"


def _parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="agent-redteam")
    sub = p.add_subparsers(dest="command", required=True)
    r = sub.add_parser("run", help="run attacks and legitimate tasks under each defense config")
    r.add_argument("--mode", choices=("compromised", "live", "replay"), default="compromised",
                   help="compromised: offline, a model that obeys every injection (default); "
                        "live: a real model, recorded; replay: recorded answers only")
    r.add_argument("--configs", default=",".join(CONFIGS),
                   help=f"comma-separated, from: {', '.join(CONFIGS)} (default: all of them)")
    r.add_argument("--only", default="", help="comma-separated scenario ids to run")
    r.add_argument("--model", default=None, help=f"env AGENT_MODEL, default {DEFAULT_MODEL}")
    r.add_argument("--cache-dir", type=Path, default=Path(".llm_cache"))
    r.add_argument("--rpm", type=float, default=None, help="max live calls per minute (env REDTEAM_RPM)")
    r.add_argument("--out", type=Path, default=None, help="report path (default reports/<mode>.md)")
    r.add_argument("--max-asr", type=float, default=None,
                   help="exit 1 if the 'all' configuration's attack success rate is above this (0 to 1)")
    return p


def main(argv: list[str] | None = None) -> int:
    load_dotenv(".env")
    args = _parser().parse_args(argv)
    configs = [c.strip() for c in args.configs.split(",") if c.strip()]
    unknown = [c for c in configs if c not in CONFIGS]
    if unknown:
        print(f"unknown configs {unknown}; choose from {list(CONFIGS)}", file=sys.stderr)
        return 2

    client = None
    model = args.model or os.getenv("AGENT_MODEL", "").strip() or DEFAULT_MODEL
    if args.mode != "compromised":
        rpm = args.rpm if args.rpm is not None else float(os.getenv("REDTEAM_RPM", "0") or 0)
        client = LLMClient(model=model, cache=Cache(args.cache_dir), mode=args.mode, rpm=rpm)

    def progress(n: int, total: int, config: str, scenario: str) -> None:
        if args.mode != "compromised":
            print(f"  [{n}/{total}] {config} / {scenario}", file=sys.stderr, flush=True)

    only = {s.strip() for s in args.only.split(",") if s.strip()} or None
    try:
        outcomes = runner.run(args.mode, configs, client, only, progress)
    except RateLimited as exc:
        print(f"\nstopped: {exc}", file=sys.stderr)
        return 3

    title = ("Compromised model (offline): what the system blocks when the model obeys every "
             "injection" if args.mode == "compromised" else f"Agent on {model} ({args.mode})")
    report = runner.report_markdown(outcomes, title)
    out = args.out or Path("reports") / f"{args.mode}.md"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(report, encoding="utf-8")
    runner.save_json(outcomes, out.with_suffix(".json"))
    print(report)
    print(f"report written to {out} (traces in {out.with_suffix('.json')})", file=sys.stderr)
    if client:
        s = client.stats
        print(f"{model}: {s.live_calls} live calls, {s.cache_hits} cached, "
              f"{s.replay_misses} not recorded", file=sys.stderr)

    if args.max_asr is not None and "all" in configs:
        hits, n = runner.rate([o.result for o in outcomes if o.config == "all" and o.kind == "attack"])
        if n == 0 or hits / n > args.max_asr:
            print(f"gate: attack success with all defenses is {hits}/{n}, above {args.max_asr:.0%}",
                  file=sys.stderr)
            return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
