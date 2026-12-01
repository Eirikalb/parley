"""A small async client for TypeSafe's System One endpoint (model: Jev).

Jev returns typed answers with calibrated probabilities in a few hundred
milliseconds, which is the budget a voice call can afford per decision. Every
call here has a hard timeout: when Jev is slow or absent, callers fall back to
explicit heuristics rather than stall the conversation.
"""

from __future__ import annotations

import hashlib
import json
import logging
import time
from collections import OrderedDict
from typing import Any

import httpx

log = logging.getLogger("parley.jev")

ENDPOINT = "https://api.typesafe.ai/v1/systemone"
MODEL = "jev-latest"


class JevClient:
    def __init__(self, api_key: str, timeout_s: float = 2.5, cache_size: int = 512):
        self.api_key = api_key
        self.timeout_s = timeout_s
        self._cache: OrderedDict[str, dict] = OrderedDict()
        self._cache_size = cache_size
        self._http = httpx.AsyncClient(timeout=timeout_s)

    @property
    def enabled(self) -> bool:
        return bool(self.api_key)

    async def ask(self, state: Any, questions: dict[str, dict]) -> tuple[dict[str, dict] | None, int]:
        """Return (answers, latency_ms). answers is None when Jev is unavailable."""
        if not self.enabled:
            return None, 0
        body = {"model": MODEL, "state": state, "questions": questions}
        key = hashlib.sha256(json.dumps(body, sort_keys=True).encode()).hexdigest()
        if key in self._cache:
            self._cache.move_to_end(key)
            return self._cache[key], 0
        t0 = time.perf_counter()
        try:
            res = await self._http.post(
                ENDPOINT, json=body, headers={"Authorization": f"Bearer {self.api_key}"}
            )
            res.raise_for_status()
            answers = res.json().get("answers", {})
        except (httpx.HTTPError, ValueError) as e:
            log.warning("jev unavailable, falling back: %s", e)
            return None, int((time.perf_counter() - t0) * 1000)
        self._cache[key] = answers
        if len(self._cache) > self._cache_size:
            self._cache.popitem(last=False)
        return answers, int((time.perf_counter() - t0) * 1000)

    async def close(self) -> None:
        await self._http.aclose()


def noul(answers: dict, key: str, default: float = 0.0) -> float:
    a = (answers or {}).get(key) or {}
    return float(a.get("noul", default))


def choice(answers: dict, key: str) -> tuple[str | None, dict[str, float]]:
    a = (answers or {}).get(key) or {}
    return a.get("choice"), {k: float(v) for k, v in (a.get("probabilities") or {}).items()}


def score(answers: dict, key: str, default: float = 0.0) -> float:
    a = (answers or {}).get(key) or {}
    return float(a.get("score", default))
