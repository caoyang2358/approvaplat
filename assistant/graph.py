"""The sole main graph. Application channels hold messages; Send carries native task progress."""

import asyncio
from dataclasses import dataclass, field
from typing import Callable

from langchain_core.runnables import RunnableConfig
from langgraph.graph import END, START, StateGraph
from langgraph.pregel._read import ChannelRead
from langgraph.runtime import Runtime
from langgraph.types import Command, Send

from . import executor
from .context import ModelDataDenied, POLICY_NOTICE, project
from .model import CapacityError, request_body
from .runtime import Limits, remaining, timeout
from .state import ApplicationState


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
    retry_safe: bool = False

    async def visible(self, step):
        async with asyncio.timeout(timeout(step, "read_wait", final=True)):
            policy = await self.authorize()
            if not policy["historyAllowed"]:
                raise ModelDataDenied
            allowed = policy["allowedMcp"]
            if self.catalog is None and allowed:
                self.catalog = {item.name: item for item in await self.discover()}
            return {k: v for k, v in (self.catalog or {}).items() if k in allowed}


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


async def model(step, config: RunnableConfig, runtime: Runtime[Run]):
    run = runtime.context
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
            if any(t.name not in current["allowedMcp"] for t in tools):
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
    for call in proposal["toolCalls"]:
        cid = call["id"]
        if cid in receipts or cid in observations:
            continue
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
                if not run.retry_safe or step.get("attempt") != 1 or step.get("call") != cid:
                    reason = "UNKNOWN"
            else:
                changed, reason = executor.prepare(call, proposal, entry, run.event)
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


async def execute(step, config: RunnableConfig, runtime: Runtime[Run]):
    run = runtime.context
    proposal, receipts = proposal_and_receipts(step, config)
    call = next(c for c in proposal["toolCalls"] if c["id"] == step["call"])
    cid = call["id"]
    bound = call.get("writeBinding")
    uncertain = old_task(config, run)
    result = None
    status = "UNVERIFIED"
    if not uncertain:
        require_budget(step, run)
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
        except ModelDataDenied:
            # A write already sent to a receiver may have committed.
            observations = dict(step["observations"])
            if bound and uncertain:
                observations[cid] = {"status": "UNKNOWN"}
            return stop_for_policy(step, proposal, receipts, observations)
        except PermissionError:
            status = "PERMISSION_DENIED"
        except Exception:
            pass  # Remote acceptance can be unknown even after local cancellation.
    if result is not None:
        return go(
            "P",
            step,
            [{"id": proposal["id"] + "/" + cid, "role": "tool", "toolCallId": cid, "result": result}],
        )
    if bound and uncertain and step["attempt"] == 1 and run.retry_safe:
        return go("P", step)
    observations = {**step["observations"], cid: {"status": "UNKNOWN" if bound and uncertain else status}}
    return go("P", {**step, "observations": observations})


async def deliver(step, config: RunnableConfig, runtime: Runtime[Run]):
    answer = next(m for m in messages(config) if m["id"] == step["resultId"])
    await runtime.context.deliver(answer["id"], answer["content"])
    return Command(goto=END)


def main_graph(saver):
    graph = StateGraph(ApplicationState, context_schema=Run)
    graph.add_conditional_edges(START, entry)
    for name, node in [("M", model), ("P", prepare), ("X", execute), ("F", deliver)]:
        graph.add_node(name, node, retry_policy=None)
    return graph.compile(checkpointer=saver)
