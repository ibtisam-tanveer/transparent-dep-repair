"""Which model actually answered: the `model` and `system_fingerprint` fields of each chat response.

The evaluation harness names a log file in REPAIR_TOOL_SERVED_LOG; every response then adds one line to it. The model
calls happen in one subprocess per repository, so a file is what survives them (also a worker that gets killed). Without
the variable nothing is written. Only these two fields are stored -- never a key, a header, a prompt or a reply -- and
nothing here can make a model call fail.
"""

from __future__ import annotations

import json
import os

ENV = "REPAIR_TOOL_SERVED_LOG"
FIELDS = ("model", "system_fingerprint")


def observe(response) -> None:
    path = os.environ.get(ENV)
    if not path:
        return
    try:
        values = {name: getattr(response, name, None) for name in FIELDS}
        entry = {name: value[:200] if isinstance(value, str) else "" for name, value in values.items()}
        if any(entry.values()):
            with open(path, "a", encoding="utf-8") as f:
                f.write(json.dumps(entry) + "\n")
    except Exception:  # noqa: BLE001 - recording must never break a repair
        pass


def summarize(path: str) -> list[dict]:
    """Each distinct (model, system_fingerprint) in the log with its number of responses, in order of first appearance."""
    counts: dict[tuple, int] = {}
    if os.path.exists(path):
        with open(path, encoding="utf-8", errors="replace") as f:
            for line in f:
                try:
                    entry = json.loads(line)
                    key = tuple(str(entry.get(name) or "") for name in FIELDS)
                except (ValueError, AttributeError):
                    continue  # a line cut off by a killed process
                counts[key] = counts.get(key, 0) + 1
    return [dict(zip(FIELDS, key), responses=n) for key, n in counts.items()]
