"""Metrics adapters (design D18 / section 11): numbers, stage names and IDs only, never message text or health values.

CloudWatchMetrics writes Embedded Metric Format lines to stdout, which Lambda and the ECS awslogs driver ship to
CloudWatch Logs where they become metrics: no API calls on the request path."""
from __future__ import annotations

import json
import sys
import time
from collections import defaultdict


class _Buffer:
    def __init__(self):
        self.values: dict[tuple, list[float]] = defaultdict(list)
        self.units: dict[str, str] = {}

    def put(self, name: str, value: float, unit: str, dims: dict) -> None:
        self.values[(name, tuple(sorted((k, str(v)) for k, v in dims.items())))].append(float(value))
        self.units[name] = unit

    def stage(self, name: str, seconds: float, **dims) -> None:
        self.put(f"stage_{name}_ms", seconds * 1000.0, "Milliseconds", dims)

    def model_call(self, role: str, seconds: float, tokens_in: int, tokens_out: int, ok: bool) -> None:
        self.put("model_call_ms", seconds * 1000.0, "Milliseconds", {"role": role})
        self.put("model_tokens_in", tokens_in, "Count", {"role": role})
        self.put("model_tokens_out", tokens_out, "Count", {"role": role})
        if not ok:
            self.put("model_errors", 1, "Count", {"role": role})

    def count(self, name: str, value: float = 1, **dims) -> None:
        self.put(name, value, "Count", dims)


class StdoutMetrics(_Buffer):
    """Local development: one summary line per flush."""

    def flush(self) -> None:
        if self.values:
            print(json.dumps({"metrics": {f"{n}{dict(d) if d else ''}": round(sum(v), 2) for (n, d), v in self.values.items()}}),
                  file=sys.stderr)
        self.values.clear()


class CloudWatchMetrics(_Buffer):
    def __init__(self, namespace: str = "FoodPath", base_dims: dict | None = None):
        super().__init__()
        self.namespace, self.base_dims = namespace, base_dims or {}

    def flush(self) -> None:
        groups: dict[tuple, dict] = defaultdict(dict)
        for (name, dims), vals in self.values.items():
            groups[dims][name] = vals if len(vals) > 1 else vals[0]
        ts = int(time.time() * 1000)
        for dims, metrics in groups.items():
            d = {**self.base_dims, **dict(dims)}
            print(json.dumps({"_aws": {"Timestamp": ts, "CloudWatchMetrics": [{"Namespace": self.namespace, "Dimensions": [sorted(d)],
                              "Metrics": [{"Name": n, "Unit": self.units[n]} for n in metrics]}]}, **d, **metrics}))
        self.values.clear()


class NullMetrics(_Buffer):
    def flush(self) -> None:
        self.values.clear()
