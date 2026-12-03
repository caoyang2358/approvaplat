"""Admission uses the original Java deadline and counters already saved in the next task."""

import time
from dataclasses import asdict, dataclass


@dataclass(frozen=True)
class Limits:
    models: int = 6
    tools: int = 12
    reserve: float = 20
    model_wait: float = 45
    read_wait: float = 15
    work_seconds: float = 180
    graph_steps: int = 80

    def first(self, event, delivered, expires, observations):
        return {
            "event": event,
            "deadline": min(expires, delivered + self.work_seconds),
            "limits": asdict(self),
            "models": 0,
            "tools": 0,
            "observations": observations,
        }


def remaining(step, final=False):
    return step["deadline"] - time.time() - (0 if final else step["limits"]["reserve"])


def timeout(step, kind, final=False):
    cap = step["limits"]["reserve" if final else kind]
    available = min(cap, remaining(step, final))
    if available <= 0:
        raise TimeoutError("Execution window expired")
    return available
