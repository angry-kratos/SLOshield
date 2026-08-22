from __future__ import annotations

import argparse
import asyncio
import subprocess
from pathlib import Path

from loadgen.runner import run_workload
from loadgen.scenarios import WorkloadConfig


def _commit() -> str:
    result = subprocess.run(
        ["git", "rev-parse", "HEAD"],
        check=False,
        capture_output=True,
        text=True,
    )
    return result.stdout.strip() if result.returncode == 0 else "unknown"


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Bounded SLOShield load generator")
    parser.add_argument("--url", default=WorkloadConfig.url)
    parser.add_argument("--requests", type=int, default=100)
    parser.add_argument("--concurrency", type=int, default=20)
    parser.add_argument("--tenants", default="default")
    parser.add_argument("--prompt-characters", type=int, default=64)
    parser.add_argument("--max-tokens", type=int, default=64)
    parser.add_argument("--timeout", type=float, default=120.0)
    parser.add_argument("--stream", action="store_true")
    parser.add_argument("--output", type=Path)
    return parser


async def _main() -> None:
    args = _parser().parse_args()
    report = await run_workload(
        WorkloadConfig(
            url=args.url,
            requests=args.requests,
            concurrency=args.concurrency,
            tenants=tuple(value.strip() for value in args.tenants.split(",")),
            stream=args.stream,
            prompt_characters=args.prompt_characters,
            maximum_output_tokens=args.max_tokens,
            timeout_seconds=args.timeout,
        ),
        commit=_commit(),
    )
    if args.output is not None:
        report.write(args.output)
    print(report.as_json())


def main() -> None:
    asyncio.run(_main())


if __name__ == "__main__":
    main()
