"""Kill the real graph around a synthetic idempotent receiver. No Java business writes."""

import asyncio
import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from uuid import uuid4

from assistant.checkpoint import checkpoint_file, thread_config
from assistant.graph import main_graph
from assistant import graph as nodes
from assistant.session import advance
from assistant.tests.test_graph import Fixture
from dataclasses import replace


async def worker(directory, session, scenario):
    path = Path(directory)
    with sqlite3.connect(path / "receiver.sqlite") as db:
        db.execute("CREATE TABLE IF NOT EXISTS calls (payload TEXT)")
        db.execute("CREATE TABLE IF NOT EXISTS effects (key TEXT PRIMARY KEY, revision INT)")
        db.execute("CREATE TABLE IF NOT EXISTS requests (kind TEXT, ref TEXT)")
        site = Fixture()
        inp = {
            "type": "object",
            "properties": {"ticket": {"type": "string"}, "expectedVersion": {"type": "integer"}},
            "required": ["ticket", "expectedVersion"],
            "additionalProperties": False,
        }
        java = {
            **inp,
            "properties": {**inp["properties"], "requestKey": {"type": "string"}},
            "required": ["ticket", "requestKey"],
        }
        site.entry = replace(site.entry, access="guarded", model_input=inp, java_input=java)

        def count(kind, ref):
            db.execute("INSERT INTO requests VALUES(?,?)", (kind, ref))
            db.commit()

        async def ask(body, timeout, message_id, previous_ids):
            count("model", message_id)
            if scenario == "M":
                os._exit(71)
            if previous_ids:
                return {"id": message_id, "role": "assistant", "content": "已取得本次可核验结果。"}
            return {
                "id": message_id,
                "role": "assistant",
                "toolCalls": [
                    {"id": cid, "name": "read", "args": {"ticket": cid, "expectedVersion": 4}}
                    for cid in ("C7", "C8")
                ],
            }

        async def invoke(entry, args):
            db.execute("INSERT INTO calls VALUES(?)", (json.dumps(args, sort_keys=True),))
            if scenario == "rejected" and args["ticket"] == "C7":
                db.commit()
                return {"error": {"code": "VERSION_CONFLICT"}}
            db.execute("INSERT OR IGNORE INTO effects VALUES(?,1)", (args["requestKey"],))
            db.commit()
            if scenario == "X" and args["ticket"] == "C7":
                os._exit(71)
            return {"saved": args["ticket"]}

        async def deliver(ref, content):
            count("delivery", ref)
            if (
                scenario == "F"
                and db.execute("SELECT COUNT(*) FROM requests WHERE kind='delivery'").fetchone()[0] == 1
            ):
                os._exit(71)

        site.ask = ask
        run = site.run("E1")
        run.invoke, run.deliver, run.retry_safe = invoke, deliver, True
        async with checkpoint_file(path / "head.sqlite") as saver:
            if scenario in ("beforeP", "beforeX", "beforeF", "afterResult", "rejected"):
                node_name = {
                    "beforeP": "prepare",
                    "beforeX": "execute",
                    "beforeF": "deliver",
                    "afterResult": "prepare",
                    "rejected": "prepare",
                }[scenario]
                original = getattr(nodes, node_name)

                async def interrupted(step, config: nodes.RunnableConfig, runtime: nodes.Runtime[nodes.Run]):
                    match = scenario not in ("afterResult", "rejected") or any(
                        m["role"] == "tool" for m in nodes.messages(config)
                    )
                    marker = path / "fixture-interrupted"
                    if match and not marker.exists():
                        marker.touch()
                        os._exit(71)
                    return await original(step, config, runtime)

                setattr(nodes, node_name, interrupted)
            graph = main_graph(saver)
            await advance(graph, saver, session, run, "合成故障样本", None)
            head = await graph.aget_state(thread_config(session))
            assert not head.next
            print(json.dumps({"roles": [m["role"] for m in head.values["messages"]]}), flush=True)


class RecoveryTests(unittest.TestCase):
    def test_original_task_only(self):
        for scenario, exits, models, deliveries in [
            ("M", [71, 0], 1, 1),
            ("X", [71, 71, 0], 2, 1),
            ("F", [71, 0], 2, 2),
            ("beforeP", [71, 0], 2, 1),
            ("beforeX", [71, 0], 2, 1),
            ("beforeF", [71, 0], 2, 1),
            ("afterResult", [71, 0], 2, 1),
            ("rejected", [71, 0], 2, 1),
        ]:
            with self.subTest(scenario=scenario), tempfile.TemporaryDirectory() as directory:
                args = [
                    sys.executable,
                    "-m",
                    "assistant.tests.test_recovery",
                    directory,
                    str(uuid4()),
                    scenario,
                ]
                for expected in exits:
                    result = subprocess.run(args, capture_output=True, timeout=40)
                    self.assertEqual(result.returncode, expected, result.stderr)
                with closing(sqlite3.connect(Path(directory) / "receiver.sqlite")) as db:
                    attempts = [
                        json.loads(row[0]) for row in db.execute("SELECT payload FROM calls ORDER BY rowid")
                    ]
                    self.assertEqual(
                        db.execute("SELECT COUNT(*) FROM requests WHERE kind='model'").fetchone()[0], models
                    )
                    self.assertEqual(
                        db.execute("SELECT COUNT(*) FROM requests WHERE kind='delivery'").fetchone()[0],
                        deliveries,
                    )
                    if scenario == "X":
                        self.assertEqual([p["ticket"] for p in attempts], ["C7", "C7", "C8"])
                        self.assertEqual(attempts[0], attempts[1])
                        self.assertEqual(attempts[0]["expectedVersion"], 4)
                    elif scenario != "M":
                        self.assertEqual([p["ticket"] for p in attempts], ["C7", "C8"])
                    self.assertEqual(
                        db.execute("SELECT COUNT(*) FROM effects").fetchone()[0],
                        {"M": 0, "rejected": 1}.get(scenario, 2),
                    )
                    self.assertEqual(
                        db.execute(
                            "SELECT COUNT(DISTINCT ref) FROM requests WHERE kind='delivery'"
                        ).fetchone()[0],
                        1,
                    )


if __name__ == "__main__":
    asyncio.run(worker(*sys.argv[1:]))
