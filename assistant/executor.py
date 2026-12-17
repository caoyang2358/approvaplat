"""P prepares a single proposal. X consumes only the already committed request."""

from copy import deepcopy
from uuid import uuid4

from jsonschema import FormatChecker, ValidationError, validate

from .registry import LOCAL


DRAFT_WRITES = {"create_draft", "patch_draft", "prepare_review"}


def observations_before(history, proposal):
    # Results completed later in this same batch were not available to this model.
    names = {}
    for message in history:
        if message["id"] == proposal["id"]:
            break
        for call in message.get("toolCalls", []):
            names[call["id"]] = call["name"]
        if message["role"] == "tool" and "error" not in message["result"]:
            name = names[message["toolCallId"]]
            result = message["result"]
            if name in ("list_startable_processes", "list_my_drafts"):
                yield from result["items"]
            elif name in DRAFT_WRITES or name in ("read_my_draft", "describe_start_form"):
                yield result


def source_error(call, history, proposal):
    name, args = call["name"], call["args"]
    observations = observations_before(history, proposal)
    if name in ("describe_start_form", "create_draft"):
        pair = args["definitionId"], args["deploymentId"]
        selected = next((m.get("uiEvent") for m in reversed(history) if m["role"] == "user"), None)
        if selected and "definitionId" not in selected:
            return "UNVERIFIED_PROCESS"
        if selected:
            if pair != (selected["definitionId"], selected["deploymentId"]):
                return "TARGET_CONFLICT"
        elif not any(pair == (r.get("definitionId"), r.get("deploymentId")) for r in observations):
            return "UNVERIFIED_PROCESS"
        if "files" in args:
            return "NO_VERIFIED_UPLOAD"
    elif name == LOCAL:
        content = next(m["content"] for m in reversed(history) if m["role"] == "user")
        if not any(r.get("draftId") == args["draftId"] and
                   ("reviewId" not in args or args["reviewId"] == r.get("reviewId")) for r in observations):
            if args["draftId"] not in content or args.get("reviewId", "") not in content:
                return "UNVERIFIED_TARGET"
        targets = [c["args"] for c in proposal["toolCalls"] if c["name"] == LOCAL
                   and c["args"].get("draftId") == args["draftId"]]
        if len(targets) > 1:
            return "AMBIGUOUS_TARGET"
    elif name == "prepare_review":
        if args.get("exclusions"):
            return "NO_VERIFIED_UPLOAD"
        if not any((args["draftId"], args["expectedRevision"]) == (r.get("draftId"), r.get("revision")) for r in observations):
            return "UNVERIFIED_REVISION"
    elif name == "patch_draft":
        change = args["changes"]
        if set(change.get("fields", {})).intersection(change.get("clearFields", [])):
            return "INVALID_ARGUMENTS"
        pair = args["draftId"], args["expectedRevision"]
        if not any(pair == (r.get("draftId"), r.get("revision")) for r in observations):
            return "UNVERIFIED_REVISION"
    return None


def pending_write(history, receipts, observations, call):
    """Only concrete dependencies can hold up an independent application."""
    args = call["args"]
    for message in history:
        for old in message.get("toolCalls", []):
            if old["id"] in receipts or observations.get(old["id"], {}).get("status") != "UNKNOWN":
                continue
            if "writeBinding" not in old:
                continue
            original = old["writeBinding"]["request"]
            if old["name"] in ("patch_draft", "prepare_review", LOCAL) and args.get("draftId") == original["draftId"]:
                return old
            if old["name"] == "create_draft" and (
                call["name"] == "list_my_drafts"
                or call["name"] == "create_draft"
                and args.get("deploymentId") == original["deploymentId"]
            ):
                return old
    return None


def prepare(call, proposal, entry, event, history=()):
    try:
        validate(call["args"], entry.model_input, format_checker=FormatChecker())
    except ValidationError:
        return None, "INVALID_ARGUMENTS"
    reason = source_error(call, history, proposal)
    if reason or entry.access in ("agent", "local"):
        return None, reason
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
    if entry.access == "local":
        return (step["attempt"] == 1 and call["args"]["purpose"] in
                entry.model_input["properties"]["purpose"]["enum"])
    if entry.access == "agent":
        return "writeBinding" not in call and step["attempt"] == 1
    binding = call.get("writeBinding", {})
    return (
        entry.access == "guarded"
        and binding.get("inputEventId") == step["event"]
        and bool(binding.get("request", {}).get("requestKey"))
        and step["attempt"] in (1, 2)
    )
