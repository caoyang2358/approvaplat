"""Read-only acceptance snapshot for a named synthetic session, while service holds writer ownership."""

import asyncio
import json
import sys
from pathlib import Path

import aiosqlite
from langgraph.checkpoint.sqlite.aio import AsyncSqliteSaver

from assistant.checkpoint import thread_config
from assistant.graph import main_graph


async def main(path, session):
    async with aiosqlite.connect(Path(path).resolve().as_uri() + "?mode=ro", uri=True) as conn:
        saver = AsyncSqliteSaver(conn)
        # Tables already exist; setup executes DDL on a new connection.
        saver.is_setup = True
        app = main_graph(saver)
        head = await app.aget_state(thread_config(session))
        print(
            json.dumps(
                {
                    "threadId": head.config["configurable"]["thread_id"],
                    "checkpointId": head.config["configurable"]["checkpoint_id"],
                    "next": head.next,
                    "state": head.values,
                },
                ensure_ascii=False,
            )
        )


if __name__ == "__main__":
    asyncio.run(main(*sys.argv[1:]))
