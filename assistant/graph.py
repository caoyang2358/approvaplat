"""The sole main graph. Application channels hold messages; Send carries native task progress."""

import asyncio
import logging
from copy import deepcopy
from uuid import uuid4
from collections.abc import Callable
from dataclasses import dataclass, field

import httpx
from jsonschema import ValidationError
from langchain_core.runnables import RunnableConfig
from langgraph.graph import END, START, StateGraph
from langgraph.pregel._read import ChannelRead
from langgraph.runtime import Runtime
from langgraph.types import Command, Send

from . import executor
from .context import POLICY_NOTICE, ModelDataDenied, project
from .model import CapacityError, request_body
from .registry import LOCAL, local_control
from .runtime import Limits, remaining, timeout
from .state import ApplicationState

log = logging.getLogger(__name__)


@dataclass
class Run:
    event: str
    delivered: float
    expires: float
    authorize: Callable
    discover: Callable
    invoke: Callable
    deliver: Callable
    model: object
    limits: Limits = field(default_factory=Limits)
    observations: dict = field(default_factory=dict)
    recovered: tuple | None = None
    catalog: dict | None = None
    scope: str | None = None
    retry_safe: bool = False
    lookup: Callable | None = None

    def may_retry(self, call):
        return self.retry_safe or (self.lookup is not None and call["name"] in executor.DRAFT_WRITES)

    async def visible(self, step):
        async with asyncio.timeout(timeout(step, "read_wait", final=True)):
            policy = await self.authorize()
            if not policy["historyAllowed"]:
                raise ModelDataDenied
            allowed = policy["allowedMcp"]
            scope = policy.get("scopeFingerprint")
            if allowed and (self.catalog is None or scope != self.scope):
                self.catalog = {item.name: item for item in await self.discover()}
                self.scope = scope
            return self.filtered(policy)

    def filtered(self, policy):
        catalog = self.catalog or {}
        visible = {k: v for k, v in catalog.items() if k in policy["allowedMcp"] and v.access != "internal"}
        control = local_control(policy, catalog)
        if control:
            visible[LOCAL] = control
        return visible


def messages(config):
    # Send carries a small task argument instead of the ordinary State input.
    # Read live channels, never a second snapshot or a serialized copy of State.
    return ChannelRead.do_read(config, select="messages")


def old_task(config, run):
    meta = config["configurable"]
    return (meta["checkpoint_map"][""], meta["__pregel_task_id"]) == run.recovered


def go(name, step, updates=()):
    return Command(update={"messages": list(updates)}, goto=Send(name, step))


def finish(step, content):
    ref = step["event"] + "/reply"
    return go("F", {**step, "resultId": ref}, [{"id": ref, "role": "assistant", "content": content}])


def next_model(step):
    if remaining(step, True) <= 0 or step["models"] >= step["limits"]["models"]:
        return finish(step, "本次处理已达到运行上限。")
    count = step["models"] + 1
    final = (
        count == step["limits"]["models"] or remaining(step) <= 0 or step["tools"] >= step["limits"]["tools"]
    )
    return go("M", {**step, "models": count, "final": final})


def entry(state, config: RunnableConfig, runtime: Runtime[Run]):
    run = runtime.context
    if state["schemaVersion"] != 2 or state["messages"][-1]["id"] != run.event:
        raise ValueError("Input does not match Java delivery")
    step = run.limits.first(run.event, run.delivered, run.expires, run.observations)
    step["firstStep"] = config["metadata"]["langgraph_step"]
    return Send("M", {**step, "models": 1, "final": remaining(step) <= 0 or run.limits.models == 1})


def at_step_limit(step, config):
    # Reserve a local transition and F before the framework recursion insurance.
    return config["metadata"]["langgraph_step"] - step["firstStep"] >= step["limits"]["graph_steps"] - 2


def require_budget(step, run):
    # An unreadable or incomplete saved opportunity cannot authorize a fresh request.
    limits = step["limits"]
    if (
        step["event"] != run.event
        or not isinstance(step["observations"], dict)
        or not 1 <= step["models"] <= limits["models"]
        or not 0 <= step["tools"] <= limits["tools"]
        or not isinstance(step["deadline"], (int, float))
    ):
        raise ValueError("Invalid saved execution budget")


async def pending_reply(app, saver, session, run):
    """A trusted click can append a reply, never a user message or another business turn."""
    from .checkpoint import thread_config
    from .session import last_observations
    from langsmith import tracing_context

    config = thread_config(session)
    with tracing_context(enabled=False):
        head = await app.aget_state(config)
        if head.next or not head.values.get("messages"):
            return
        step = run.limits.first(run.event, run.delivered, run.expires, await last_observations(saver, head))
        task = Send("M", {**step, "models": 1, "final": True, "replyOnly": True})
        await app.ainvoke(Command(goto=task), config, context=run, durability="sync")


async def model(step, config: RunnableConfig, runtime: Runtime[Run]):
    run = runtime.context
    if step.get("replyOnly"):
        # The Java click record is authoritative. A replay can only finish the reply.
        content = "本次申请的提交结果待确认，请勿重复提交。可稍后主动核对，也可继续办理其他申请。"
        if not old_task(config, run) and run.model is not None and step["event"] == run.event:
            try:
                async with asyncio.timeout(timeout(step, "model_wait", True)):
                    if (await run.authorize())["historyAllowed"]:
                        body = request_body({"messages": [{"role": "system", "content":
                            "请仅向员工简述以下事实，不承诺自动核对。" + content}]})
                        answer = await run.model.ask(body, timeout(step, "model_wait", True), run.event + "/reply", set())
                        if not answer.get("toolCalls"):
                            content = answer["content"]
            except Exception as exc:
                log.warning("click feedback unavailable cause=%s", type(exc).__name__)
        return finish(step, content)
    if old_task(config, run):
        return finish(step, "上次模型请求未取得完整回复，本轮已停止。")
    require_budget(step, run)
    if at_step_limit(step, config):
        return finish(step, "本次处理已达到图步数上限。")
    try:
        history = messages(config)
        async with asyncio.timeout(timeout(step, "model_wait", step["final"])):
            visible = await run.visible(step)
            tools = [] if step["final"] else list(visible.values())
            context = project(history, run.event, tools, step["observations"], True)
            body = request_body(context)
            # Discovery and request assembly can take time. Recheck immediately before send.
            current = await run.authorize()
            if not current["historyAllowed"]:
                raise ModelDataDenied
            authorized = run.filtered(current)
            if any(authorized.get(t.name) != t for t in tools):
                raise PermissionError
            if run.model is None:
                return finish(step, "模型服务尚未配置凭据，本轮未发送给模型。")
            message_id = f"{run.event}/model/{step['models']}"
            ids = {c["id"] for m in history for c in m.get("toolCalls", [])}
            answer = await run.model.ask(body, timeout(step, "model_wait", step["final"]), message_id, ids)
    except CapacityError:
        return finish(step, "完整会话超过模型容量，本轮已停止。")
    except ModelDataDenied:
        return finish(step, POLICY_NOTICE)
    except PermissionError:
        return finish(step, "当前会话未获准继续处理。")
    except ValueError:
        return finish(step, "本次无法核实新的业务结果，模型未返回完整答复。")
    except Exception:
        return finish(step, "未取得完整模型回复，本轮已停止。")
    # A complete model response proves this particular projection reached it.
    # A timeout by itself cannot establish that a previous UNKNOWN was consumed.
    missing = {c["id"] for m in history for c in m.get("toolCalls", [])}
    missing.difference_update(m["toolCallId"] for m in history if m["role"] == "tool")
    step = {
        **step,
        "observations": {
            k: {**v, "projected": True} if k in missing else v for k, v in step["observations"].items()
        },
    }
    if not answer.get("toolCalls"):
        return finish(step, answer["content"])
    if step["final"]:
        return finish(step, "本轮已达到收尾条件，未执行新的办理动作。")
    return go(
        "P", {**step, "proposal": answer["id"], "projection": {t.name: t.digest for t in tools}}, [answer]
    )


def proposal_and_receipts(step, config):
    history = messages(config)
    proposal = next(m for m in history if m["id"] == step["proposal"] and m["role"] == "assistant")
    receipts = {m["toolCallId"] for m in history if m["role"] == "tool"}
    return proposal, receipts


def stop_for_policy(step, proposal, receipts, observations):
    # Preserve pairing for next turn without projecting blocked data or calling M again.
    observations = dict(observations)
    for call in proposal["toolCalls"]:
        if call["id"] not in receipts:
            observations.setdefault(call["id"], {"status": "MODEL_DATA_DENIED"})
    return finish({**step, "observations": observations}, POLICY_NOTICE)


async def prepare(step, config: RunnableConfig, runtime: Runtime[Run]):
    run = runtime.context
    proposal, receipts = proposal_and_receipts(step, config)
    observations = dict(step["observations"])
    stop = at_step_limit(step, config)
    if "proof" in step:
        if not stop and remaining(step) > 0:
            return go("X", step)
        observations[step["proof"]] = {"status": "UNKNOWN"}
        step = {k: v for k, v in step.items() if k != "proof"}
    for call in sorted(proposal["toolCalls"], key=lambda c: c["name"] != LOCAL):
        cid = call["id"]
        if cid in receipts or cid in observations:
            continue
        closing = step.get("closing")
        if closing and closing["call"] == cid:
            step = {k: v for k, v in step.items() if k != "closing"}
            if stop or remaining(step) <= 0:
                observations[cid] = {"status": "LIMIT"}
                continue
            changed = deepcopy(proposal)
            target = next(c for c in changed["toolCalls"] if c["id"] == cid)
            target["writeBinding"] = {"inputEventId": run.event, "request": {
                **call["args"], **closing["target"], "requestKey": str(uuid4()), "callId": cid}}
            return go("X", step, [changed])
        retry = bool(call.get("writeBinding"))
        reason = None
        if stop or remaining(step) <= 0 or (not retry and step["tools"] >= step["limits"]["tools"]):
            reason = "LIMIT"
        else:
            try:
                entry = (await run.visible(step)).get(call["name"])
            except ModelDataDenied:
                if retry:
                    observations[cid] = {"status": "UNKNOWN"}
                return stop_for_policy(step, proposal, receipts, observations)
            except Exception:
                entry = None
            if entry is None or entry.digest != step["projection"].get(call["name"]):
                reason = "UNAVAILABLE"
            elif retry:
                if not run.may_retry(call) or step.get("attempt") != 1 or step.get("call") != cid:
                    reason = "UNKNOWN"
            else:
                history = messages(config)
                changed, reason = executor.prepare(call, proposal, entry, run.event, history)
                if call["name"] in ("patch_draft", "prepare_review"):
                    for c in proposal["toolCalls"]:
                        if c["name"] == LOCAL and c["args"].get("draftId") == call["args"].get("draftId"):
                            fact = next((m["result"] for m in history if m.get("toolCallId") == c["id"]), {})
                            if fact.get("outcome") != "confirmed_not_started" and fact.get("status") != "REVIEW_ONLY":
                                reason = "CONTROL_NOT_CONFIRMED"
                pending = (
                    executor.pending_write(history, receipts, observations, call)
                    if run.lookup and not reason
                    else None
                )
                if pending:
                    prior = pending["id"]
                    if (
                        prior not in step.get("checked", [])
                        and pending["writeBinding"]["inputEventId"] != run.event
                    ):
                        # A later employee event may only read the old receipt. Reconsider writes in M.
                        if changed:
                            observations[cid] = {"status": "PENDING_WRITE"}
                        return go("X", {**step, "proof": prior, "observations": observations})
                    if changed:
                        reason = "PENDING_WRITE"
        if reason:
            observations[cid] = {"status": "UNKNOWN" if retry else reason}
            continue
        prepared = {
            **step,
            "call": cid,
            "attempt": 2 if retry else 1,
            "tools": step["tools"] + int(not retry),
            "observations": observations,
        }
        return go("X", prepared, [changed] if not retry and changed else [])
    step = {**step, "observations": observations}
    return finish(step, "本次处理已达到图步数上限。") if stop else next_model(step)


async def recover_receipt(step, config, run):
    cid = step["proof"]
    proposal = next(m for m in messages(config) if any(c["id"] == cid for c in m.get("toolCalls", [])))
    call = next(c for c in proposal["toolCalls"] if c["id"] == cid)
    step = {k: v for k, v in step.items() if k != "proof"}
    step["checked"] = [*step.get("checked", []), cid]
    # Never allocate another write opportunity on a late employee event.
    current = call["writeBinding"]["inputEventId"] == run.event
    if not old_task(config, run) and run.lookup:
        try:
            async with asyncio.timeout(timeout(step, "read_wait")):
                entry = (await run.visible(step)).get(call["name"])
                if entry and entry.digest == step["projection"].get(call["name"]):
                    result = await run.lookup(call, entry)
                    if result:
                        return go("P", step, [receipt(proposal, cid, result)])
                    if current and step["attempt"] == 1:
                        return go("P", step)
        except (OSError, httpx.HTTPError, ValueError, ValidationError) as failure:
            log.warning("write receipt unavailable event=%s cause=%s", run.event, type(failure).__name__)
    if current:
        step["observations"] = {**step["observations"], cid: {"status": "UNKNOWN"}}
    return go("P", step)


def receipt(proposal, cid, result):
    return {"id": proposal["id"] + "/" + cid, "role": "tool", "toolCallId": cid, "result": result}


async def execute(step, config: RunnableConfig, runtime: Runtime[Run]):
    run = runtime.context
    require_budget(step, run)
    if "proof" in step:
        return await recover_receipt(step, config, run)
    proposal, receipts = proposal_and_receipts(step, config)
    call = next(c for c in proposal["toolCalls"] if c["id"] == step["call"])
    cid = call["id"]
    bound = call.get("writeBinding")
    uncertain = old_task(config, run)
    result = None
    status = "UNVERIFIED"
    if not uncertain:
        if step["tools"] < 1 or step["attempt"] not in (1, 2):
            raise ValueError("Missing saved tool opportunity")
        try:
            async with asyncio.timeout(timeout(step, "read_wait")):
                entry = (await run.visible(step)).get(call["name"])
                if not executor.admitted(call, entry, step):
                    status = "UNAVAILABLE"
                else:
                    args = bound["request"] if bound else call["args"]
                    timeout(step, "read_wait")
                    uncertain = True
                    result = await run.invoke(entry, args)
                    if entry.name == LOCAL and not bound and "_close" in result:
                        return go("P", {**step, "closing": {"call": cid, "target": result["_close"]}})
        except ModelDataDenied:
            # A write already sent to a receiver may have committed.
            observations = dict(step["observations"])
            if bound and (uncertain or step["attempt"] == 2):
                observations[cid] = {"status": "UNKNOWN"}
            return stop_for_policy(step, proposal, receipts, observations)
        except PermissionError:
            status = "PERMISSION_DENIED"
        except Exception as failure:
            # MCP may wrap transport errors in an ExceptionGroup after remote acceptance.
            log.warning("tool response unavailable event=%s cause=%s", run.event, type(failure).__name__)
    retry = step["attempt"] == 2
    if result is not None and not (
        retry
        and result.get("error", {}).get("code")
        in ("PERMISSION_DENIED", "REQUEST_KEY_CONFLICT", "INVALID_ARGUMENT")
    ):
        return go("P", step, [receipt(proposal, cid, result)])
    if bound and (uncertain or retry):
        if run.lookup:
            return go("P", {**step, "proof": cid})
        if not retry and run.retry_safe:
            return go("P", step)
        status = "UNKNOWN"
    observations = {**step["observations"], cid: {"status": status}}
    return go("P", {**step, "observations": observations})


async def deliver(step, config: RunnableConfig, runtime: Runtime[Run]):
    answer = next(m for m in messages(config) if m["id"] == step["resultId"])
    if not step.get("replyOnly") or step["event"] == runtime.context.event:
        await runtime.context.deliver(answer["id"], answer["content"])
    return Command(goto=END)


def main_graph(saver):
    graph = StateGraph(ApplicationState, context_schema=Run)
    graph.add_conditional_edges(START, entry)
    for name, node in [("M", model), ("P", prepare), ("X", execute), ("F", deliver)]:
        graph.add_node(name, node, retry_policy=None)
    return graph.compile(checkpointer=saver)
