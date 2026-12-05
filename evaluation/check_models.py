"""Which Bedrock models this account can use: one short call to each, nothing else is run.

    PYTHONPATH=backend python -m evaluation.check_models --region us-west-2 \\
        --models us.meta.llama3-3-70b-instruct-v1:0,anthropic.claude-opus-5-5,anthropic.claude-haiku-5-5,qwen.qwen3-32b-v1:0

Prints, per model: ok (with the reply and the seconds), or the error (no access, wrong id, wrong region, ...), and
whether it took a temperature setting. Credentials as for the run: AWS_BEARER_TOKEN_BEDROCK, --bedrock-key-file, or
the usual AWS credentials."""
from __future__ import annotations

import argparse
import asyncio
import os
from pathlib import Path

from evaluation.common import DEFAULTS, BedrockChat


async def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--models", required=True, help="comma-separated Bedrock model ids or inference profile ids")
    ap.add_argument("--region", default=DEFAULTS["bedrock_region"])
    ap.add_argument("--bedrock-key-file", default="")
    a = ap.parse_args()
    if a.bedrock_key_file:
        os.environ["AWS_BEARER_TOKEN_BEDROCK"] = Path(a.bedrock_key_file).expanduser().read_text().strip()
    chat = BedrockChat(a.region)
    ok = 0
    for m in [x.strip() for x in a.models.split(",") if x.strip()]:
        try:
            r = await chat(m, [{"role": "user", "content": "Reply with the word OK."}], max_tokens=300, purpose="check")
            note = "  (rejects temperature: default sampling)" if m in chat.no_temperature else ""
            print(f"ok    {m}: {r['text'][:30]!r} in {r['seconds']} s{note}", flush=True)
            ok += 1
        except Exception as e:
            print(f"FAIL  {m}: {str(e)[:220]}", flush=True)
    print(f"{ok} usable in {a.region}")


if __name__ == "__main__":
    asyncio.run(main())
