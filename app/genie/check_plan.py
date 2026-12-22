"""Local walkthrough. Use the sample profile and message only, never its expected answer."""
import argparse
import asyncio
import json
import os
from dataclasses import asdict
from types import SimpleNamespace

import httpx

from .check_intent import sample
from .client import connect
from .intent import IntentError, extract
from .planner import plan


async def demo(row, extraction):
    if os.getenv("TWIGGY_MCP_URL", "http://127.0.0.1:8000/mcp") != "http://127.0.0.1:8000/mcp":
        raise SystemExit("This demo requires the local MCP endpoint.")
    async with httpx.AsyncClient(base_url="http://127.0.0.1:8000", trust_env=False) as http:
        response = await http.post("/api/eval/token", json=row["profile"])
        token = response.raise_for_status().json()["token"]
        response = await http.get("/api/profile", headers={"Authorization": f"Bearer {token}"})
        profile = SimpleNamespace(**response.raise_for_status().json())
    async with connect(token) as client:
        state = await plan(client, profile, extraction.intent)
        output = {k: state[k] for k in ("status", "message", "options", "cart") if k in state}
        if "preview" in state:
            output["selected"] = output.pop("options")[0]
            output["next_action"] = state["preview"]["next_action"]
        return dict(output, intent=extraction.intent.model_dump(exclude_none=True),
                    trace=[asdict(t) for t in client.trace], llm_latency_ms=extraction.latency_ms)


async def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--sample", type=int, default=1, choices=range(1, 41))
    parser.add_argument("--text", help="Use a custom demo request with this sample profile")
    args = parser.parse_args()
    row = sample(args.sample)
    try:
        result = await extract(row["text"] if args.text is None else args.text)
        print(json.dumps(await demo(row, result), indent=2))
    except IntentError as exc:
        raise SystemExit(str(exc)) from None
    except httpx.HTTPError:
        raise SystemExit("Check that python dev.py is running on port 8000.") from None


if __name__ == "__main__":
    asyncio.run(main())
