"""Synthetic node replay probe. Requires langgraph and langgraph-checkpoint-sqlite."""
import os
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import TypedDict

from langgraph.checkpoint.sqlite import SqliteSaver
from langgraph.graph import END, START, StateGraph
from langgraph.types import Command, Send


class Progress(TypedDict):
    observation: str


class SerialState(TypedDict):
    messages: dict


def serial_worker(directory: Path, interrupt: bool, recover: bool) -> None:
    """Reuse X for two calls. Crash after each C7 attempt, before X returns."""
    config = {"configurable": {"thread_id": "serial"}}
    with SqliteSaver.from_conn_string(str(directory / "graph.sqlite")) as saver:
        resumed = None

        def prepare(step):
            call = step["call"]
            messages = app.get_state(config).values["messages"]
            bindings = dict(messages)
            if step["attempt"] == 1:
                assert call not in bindings
                bindings[call] = {"requestKey": "K" + call[1:], "amount": 860}
            return Command(update={"messages": bindings}, goto=Send("execute", step))

        def execute(step):
            nonlocal resumed
            snap = app.get_state(config)
            (task,) = snap.tasks
            occurrence = (snap.config["configurable"]["checkpoint_id"], task.id)
            binding = snap.values["messages"][step["call"]]
            if resumed is not None:
                assert resumed == occurrence
                resumed = None
                if step["attempt"] == 1:
                    return Command(goto=Send("prepare", {**step, "attempt": 2}))
                # C7 exhausted. C8 still has its own initial attempt.
                assert step == {"call": "C7", "attempt": 2, "used": 1}
                next_call = {"call": "C8", "attempt": 1, "used": step["used"] + 1}
                return Command(goto=Send("prepare", next_call))
            marker = f"{step['call']}/{binding['requestKey']}/{binding['amount']}/{step['attempt']}/{step['used']}"
            with (directory / "dispatch.txt").open("a", encoding="utf-8") as stream:
                stream.write(marker + "\n")
                stream.flush()
                os.fsync(stream.fileno())
            if interrupt:
                os._exit(71)
            return Command(goto=END)

        graph = StateGraph(SerialState)
        graph.add_node("prepare", prepare)
        graph.add_node("execute", execute)
        graph.add_conditional_edges(
            START, lambda _: Send("prepare", {"call": "C7", "attempt": 1, "used": 1})
        )
        app = graph.compile(checkpointer=saver)
        if recover:
            head = app.get_state(config)
            (task,) = head.tasks
            assert head.next == ("execute",)
            resumed = (head.config["configurable"]["checkpoint_id"], task.id)
        app.invoke(None if recover else {"messages": {}}, config=config, durability="sync")


def worker(directory: Path, scenario: str, interrupt: bool, recover: bool) -> None:
    config = {"configurable": {"thread_id": scenario}}
    log = directory / "dispatch.txt"
    with SqliteSaver.from_conn_string(str(directory / "graph.sqlite")) as saver:
        resumed_step = None

        def attempt(step: str) -> dict:
            if step == resumed_step and scenario != "unguarded":
                return {"observation": "possibly_sent"}
            with log.open("a", encoding="utf-8") as stream:
                stream.write(step + "\n")
                stream.flush()
                os.fsync(stream.fileno())
            if interrupt:
                os._exit(71)  # The synthetic external call happened; its node never returned.
            return {"observation": "received"}

        graph = StateGraph(Progress)
        graph.add_node("initial", lambda state: attempt("initial"))
        graph.add_edge(START, "initial")
        if scenario == "ordinary":
            graph.add_node("retry_once", lambda state: attempt("retry_once"))
            graph.add_conditional_edges(
                "initial",
                lambda state: "retry_once" if state["observation"] == "possibly_sent" else END,
            )
            graph.add_edge("retry_once", END)
        else:
            graph.add_edge("initial", END)
        app = graph.compile(checkpointer=saver)
        if recover:
            snapshot = app.get_state(config)
            if not snapshot.next:
                return  # Finished, or no recoverable step: neither authorizes another send.
            (resumed_step,) = snapshot.next
        data = None if recover else {"observation": "new"}
        app.invoke(data, config=config, durability="sync")


def probe() -> None:
    cases = [
        ("unguarded", [71, 0], ["initial", "initial"]),
        ("submit_guard", [71, 0], ["initial"]),
        ("ordinary", [71, 71, 0], ["initial", "retry_once"]),
        ("serial", [71, 71, 0], ["C7/K7/860/1/1", "C7/K7/860/2/1", "C8/K8/860/1/2"]),
    ]
    with tempfile.TemporaryDirectory() as tmp:
        for name, expected_exits, expected_calls in cases:
            directory = Path(tmp) / name
            directory.mkdir()
            for i, expected in enumerate(expected_exits):
                args = [sys.executable, __file__, str(directory), name,
                        str(int(expected == 71)), str(int(i > 0))]
                actual = subprocess.run(args, check=False).returncode
                if actual != expected:
                    raise RuntimeError(f"{name}: expected exit {expected}, got {actual}")
            calls = (directory / "dispatch.txt").read_text(encoding="utf-8").splitlines()
            if calls != expected_calls:
                raise RuntimeError(f"{name}: expected {expected_calls}, got {calls}")
            print(f"{name}: {calls}")


if __name__ == "__main__":
    if len(sys.argv) == 1:
        probe()
    elif sys.argv[2] == "serial":
        serial_worker(Path(sys.argv[1]), bool(int(sys.argv[3])), bool(int(sys.argv[4])))
    else:
        worker(Path(sys.argv[1]), sys.argv[2], bool(int(sys.argv[3])), bool(int(sys.argv[4])))
