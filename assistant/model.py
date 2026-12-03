import json
import logging
import re
import time

from openai import AsyncOpenAI, BadRequestError

from .context import encode


class CapacityError(ValueError):
    pass


def request_body(context, window=1_000_000, output=2048):
    body = dict(
        context,
        model="deepseek-flash",
        stream=False,
        max_tokens=output,
        extra_body={"thinking": {"type": "disabled"}},
    )
    # Conservative local admission estimate, including schemas and output reserve.
    estimate = len(encode(body).encode("utf-8")) + 16 * len(body["messages"]) + output
    if estimate > window:
        raise CapacityError("完整会话超过本次模型容量")
    return body


def strict_object(pairs):
    value = dict(pairs)
    if len(value) != len(pairs):
        raise ValueError("Duplicate JSON member")
    return value


def parse_answer(choice, message_id, previous_ids):
    message = choice.message
    answer = {"role": "assistant", "id": message_id}
    if message.content and message.content.strip():
        if re.search(r"<[｜|]{1,2}DSML[｜|]{1,2}", message.content, flags=re.IGNORECASE):
            raise ValueError("Unstructured model tool syntax")
        answer["content"] = message.content
    calls = message.tool_calls or []
    if choice.finish_reason == "stop" and not calls and "content" in answer:
        return answer
    if choice.finish_reason != "tool_calls" or not calls:
        raise ValueError("Incomplete model response")
    seen = set(previous_ids)
    answer["toolCalls"] = []
    for call in calls:
        if call.type != "function" or not re.fullmatch(r"[a-zA-Z0-9_-]{1,128}", call.id) or call.id in seen:
            raise ValueError("Invalid or duplicate tool call ID")
        if not re.fullmatch(r"[a-zA-Z0-9_-]{1,64}", call.function.name):
            raise ValueError("Invalid tool name")
        args = json.loads(call.function.arguments, object_pairs_hook=strict_object)
        if not isinstance(args, dict):
            raise ValueError("Tool arguments must be an object")
        encode(args)  # reject non-finite JSON numbers
        seen.add(call.id)
        answer["toolCalls"].append({"id": call.id, "name": call.function.name, "args": args})
    return answer


class ModelAdapter:
    def __init__(self, key):
        self.sdk = AsyncOpenAI(api_key=key, base_url="https://api.deepseek.com", max_retries=0)

    async def ask(self, body, timeout, message_id, previous_ids):
        started = time.monotonic()
        log = logging.getLogger(__name__)
        log.info("model dispatch message=%s tool_mode=%s", message_id, bool(body.get("tools")))
        try:
            result = await self.sdk.chat.completions.create(**body, timeout=timeout)
        except BadRequestError as error:
            if error.code == "context_length_exceeded" or "context length" in str(error).lower():
                raise CapacityError("Model context capacity exceeded") from error
            raise
        if len(result.choices) != 1:
            raise ValueError("Expected one complete model response")
        usage = result.usage
        log.info(
            "model response message=%s duration_ms=%d input_tokens=%s output_tokens=%s",
            message_id,
            round(1000 * (time.monotonic() - started)),
            usage.prompt_tokens if usage else None,
            usage.completion_tokens if usage else None,
        )
        return parse_answer(result.choices[0], message_id, previous_ids)
