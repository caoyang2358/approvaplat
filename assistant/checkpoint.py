from contextlib import asynccontextmanager
from pathlib import Path
from uuid import UUID

from langgraph.checkpoint.sqlite.aio import AsyncSqliteSaver


@asynccontextmanager
async def checkpoint_file(path: Path):
    path = path.resolve()
    path.parent.mkdir(parents=True, exist_ok=True)
    # Hold one local OS lock throughout the consuming process lifetime. The OS
    # releases it on process death. Never unlink a lock file under a contender.
    with path.with_suffix(path.suffix + ".lock").open("a+b") as lock:
        lock.seek(0)
        import os

        if os.name == "nt":
            import msvcrt

            msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl

            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        async with AsyncSqliteSaver.from_conn_string(str(path)) as saver:
            await saver.setup()
            await saver.conn.execute("PRAGMA synchronous=FULL")
            yield saver


def thread_config(session_id: str) -> dict:
    if str(UUID(session_id)) != session_id:
        raise ValueError("Noncanonical Java session ID")
    return {"configurable": {"thread_id": session_id}, "recursion_limit": 96}
