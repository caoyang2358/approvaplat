"""P prepares a single proposal. X consumes only the already committed request."""

from copy import deepcopy
from uuid import uuid4

from jsonschema import ValidationError, validate


def prepare(call, proposal, entry, event):
    try:
        validate(call["args"], entry.model_input)
    except ValidationError:
        return None, "INVALID_ARGUMENTS"
    if entry.access == "agent":
        return None, None
    if entry.access != "guarded":
        return None, "UNAVAILABLE"
    changed = deepcopy(proposal)
    target = next(item for item in changed["toolCalls"] if item["id"] == call["id"])
    request = {**target["args"], "requestKey": str(uuid4())}
    try:
        validate(request, entry.java_input)
    except ValidationError:
        return None, "INVALID_ARGUMENTS"
    target["writeBinding"] = {"inputEventId": event, "request": request}
    return changed, None


def admitted(call, entry, step):
    if entry is None or step["projection"].get(call["name"]) != entry.digest:
        return False
    if entry.access == "agent":
        return "writeBinding" not in call and step["attempt"] == 1
    binding = call.get("writeBinding", {})
    return (
        entry.access == "guarded"
        and binding.get("inputEventId") == step["event"]
        and bool(binding.get("request", {}).get("requestKey"))
        and step["attempt"] in (1, 2)
    )
