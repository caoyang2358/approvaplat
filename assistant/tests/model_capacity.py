"""Remote capacity negative control. Production admission is separately tested on its exact boundary."""

import asyncio
import os
from time import monotonic

from openai import APIStatusError

from assistant.model import ModelAdapter, request_body


async def main():
    adapter = ModelAdapter(os.environ["DEEPSEEK_API_KEY"])
    # Unique alternating word boundaries limit compression into repeated multi-word tokens.
    text = " ".join(f"x{i:06x}" for i in range(450_000))
    context = {"messages": [{"role": "user", "content": text}]}
    body = request_body(context, window=10_000_000, output=8)
    start = monotonic()
    try:
        result = await adapter.sdk.chat.completions.create(**body, timeout=45)
        raise AssertionError(f"Remote service accepted request; usage={result.usage}")
    except APIStatusError as failure:
        reason = failure.message.lower()
        print(
            f"HTTP={failure.status_code} code={failure.code} contextReason={'context' in reason} "
            f"inputBytes={len(text)} elapsedSeconds={monotonic() - start:.2f}"
        )
        assert failure.status_code == 400 and ("context" in reason or "token" in reason)
    finally:
        await adapter.sdk.close()


if __name__ == "__main__":
    asyncio.run(main())
