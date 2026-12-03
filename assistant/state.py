"""Application State v2. Only trusted adapters construct message deltas."""

import json
from copy import deepcopy
from pathlib import Path
from typing import Annotated, TypedDict

from jsonschema import Draft7Validator

_schema = (
    Path(__file__).resolve().parents[1] / "docs/specs/travel-expense-assistant/application-state.schema.json"
)
STATE = Draft7Validator(json.loads(_schema.read_text(encoding="utf-8")))


class StateConflict(ValueError):
    """The durable record and the proposed update disagree."""


def _same(left, right):
    # Python equality treats True and 1 as interchangeable in a frozen request.
    return json.dumps(left, sort_keys=True, allow_nan=False) == json.dumps(
        right, sort_keys=True, allow_nan=False
    )


def merge_messages(existing: list, delta: list) -> list:
    STATE.validate({"schemaVersion": 2, "messages": delta})
    messages = list(existing)
    by_id = {msg["id"]: index for index, msg in enumerate(messages)}
    receipts = {msg["toolCallId"]: msg for msg in messages if msg["role"] == "tool"}
    calls = {call["id"] for msg in messages for call in msg.get("toolCalls", [])}
    for incoming in delta:
        msg = deepcopy(incoming)
        index = by_id.get(msg["id"])
        if index is not None:
            old = messages[index]
            if _same(old, msg):
                continue
            if not old.get("toolCalls") or len(old["toolCalls"]) != len(msg.get("toolCalls", [])):
                raise StateConflict("Existing message changed")
            updated = deepcopy(old)
            for original, candidate in zip(updated["toolCalls"], msg["toolCalls"], strict=True):
                if "writeBinding" in original and "writeBinding" not in candidate:
                    # A duplicate of the original unbound proposal can arrive after P.
                    candidate["writeBinding"] = original["writeBinding"]
                if "writeBinding" not in original and "writeBinding" in candidate:
                    trigger = next((m["id"] for m in reversed(messages[:index]) if m["role"] == "user"), None)
                    if candidate["writeBinding"]["inputEventId"] != trigger or original["id"] in receipts:
                        raise StateConflict("Invalid write binding origin")
                    original["writeBinding"] = candidate["writeBinding"]
            if not _same(updated, msg):
                raise StateConflict("Frozen proposal or request changed")
            messages[index] = updated
            continue
        if "replyTo" in msg and msg["replyTo"] not in by_id:
            raise StateConflict("Reply target outside this history")
        for call in msg.get("toolCalls", []):
            if call["id"] in calls or "writeBinding" in call:
                raise StateConflict("Expected a new, unbound tool proposal")
            calls.add(call["id"])
        if "toolCallId" in msg:
            call_id = msg["toolCallId"]
            if call_id not in calls:
                raise StateConflict("Receipt without original call")
            if call_id in receipts:
                if not _same(receipts[call_id]["result"], msg["result"]):
                    raise StateConflict("Conflicting receipts require reconciliation")
                continue
            receipts[call_id] = msg
        by_id[msg["id"]] = len(messages)
        messages.append(msg)
    return messages


class ApplicationState(TypedDict):
    schemaVersion: int
    messages: Annotated[list, merge_messages]
