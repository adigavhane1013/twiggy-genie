"""Send one public sample or a supplied message to Groq, without any MCP calls."""
import argparse
import asyncio
import json
from dataclasses import asdict
from pathlib import Path
from types import SimpleNamespace
from zipfile import ZipFile

from .constraints import question, resolve
from .intent import IntentError, extract


def sample(number):
    path = Path(__file__).resolve().parents[2] / "data" / "twiggy_genie_v1.zip"
    with ZipFile(path) as archive:
        rows = json.loads(archive.read("twiggy_genie_v1/intents.json"))
    return next(row for row in rows if row["id"] == number)


async def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--sample", type=int, default=1, choices=range(1, 41))
    parser.add_argument("--text", help="Replace the sample message, retaining its profile")
    parser.add_argument("--diagnose", action="store_true",
                        help="Show limited HTTP 400 details for public samples only")
    args = parser.parse_args()
    if args.diagnose and args.text is not None:
        parser.error("--diagnose only supports public samples")
    row = sample(args.sample)
    profile = SimpleNamespace(**({"budget": 500} | row["profile"]))
    try:
        result = await extract(row["text"] if args.text is None else args.text,
                               diagnose=args.diagnose)
        limits = resolve(result.intent, profile)
    except (IntentError, ValueError) as exc:
        raise SystemExit(str(exc)) from None
    print(json.dumps({
        "sample_profile": args.sample,
        "intent": result.intent.model_dump(exclude_none=True),
        "effective_limits": asdict(limits),
        "question_with_empty_cart": question(result.intent, []),
        "model": result.model, "latency_ms": result.latency_ms,
        "prompt_tokens": result.prompt_tokens, "completion_tokens": result.completion_tokens,
    }, indent=2))


if __name__ == "__main__":
    asyncio.run(main())
