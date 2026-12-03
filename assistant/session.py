"""Entry and cold takeover at the latest authorized session head."""

from langgraph.types import Send
from langsmith import tracing_context

from .checkpoint import thread_config
from .state import STATE


async def last_observations(saver, head):
    if not head.parent_config:
        return {}
    record = await saver.aget_tuple(head.parent_config)
    sends = record.checkpoint["channel_values"].get("__pregel_tasks", []) if record else []
    if len(sends) == 1 and isinstance(sends[0], Send) and sends[0].node == "F":
        return sends[0].arg["observations"]
    raise RuntimeError("Missing durable delivery step")


async def advance(app, saver, session, run, content, closed_run, admit=None):
    # Caller authorized this exact Java event/session before consulting the saver.
    config = thread_config(session)
    with tracing_context(enabled=False):
        head = await app.aget_state(config)
        history = head.values.get("messages", [])
        previous = next((m["id"] for m in reversed(history) if m["role"] == "user"), None)
        if head.next:
            if len(head.tasks) != 1:
                raise RuntimeError("Ambiguous pending work")
            owner = previous
            # Input checkpoints before START applies its update have no new user
            # in values. Use the original pending input, never a different event.
            if head.next == ("__start__",):
                record = await saver.aget_tuple(head.config)
                pending = record.checkpoint["channel_values"]["__start__"]
                owner = pending["messages"][-1]["id"]
            same = owner == run.event
            origin = run if same else await closed_run(owner)
            if head.next == ("__start__",) and history:
                previous_end = await app.aget_state(head.parent_config)
                origin.observations = await last_observations(saver, previous_end)
            origin.recovered = (head.config["configurable"]["checkpoint_id"], head.tasks[0].id)
            await app.ainvoke(None, config, context=origin, durability="sync")
            if same:
                return
            head = await app.aget_state(config)
            history = head.values["messages"]
            previous = next(m["id"] for m in reversed(history) if m["role"] == "user")
        if any(m["id"] == run.event for m in history):
            reply = next(m for m in history if m["id"] == run.event + "/reply")
            await run.deliver(reply["id"], reply["content"])
            return
        if history:
            run.observations = await last_observations(saver, head)
        if admit and not await admit(previous):
            raise RuntimeError("Java admission cannot establish a new input at this Thread head")
        update = {"schemaVersion": 2, "messages": [{"id": run.event, "role": "user", "content": content}]}
        STATE.validate(update)
        await app.ainvoke(update, config, context=run, durability="sync")
