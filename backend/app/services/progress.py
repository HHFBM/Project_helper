from __future__ import annotations

import asyncio
import json
from collections import defaultdict
from typing import Any


class ProgressHub:
    def __init__(self):
        self._queues: dict[int, list[asyncio.Queue[dict[str, Any]]]] = defaultdict(list)
        self._history: dict[int, list[dict[str, Any]]] = defaultdict(list)

    async def publish(self, project_id: int, event: str, data: dict[str, Any]) -> None:
        payload = {"event": event, "data": data}
        self._history[project_id].append(payload)
        for queue in list(self._queues[project_id]):
            await queue.put(payload)

    async def stream(self, project_id: int):
        queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue()
        self._queues[project_id].append(queue)
        try:
            for item in self._history.get(project_id, []):
                yield self.format_sse(item["event"], item["data"])
            while True:
                item = await queue.get()
                yield self.format_sse(item["event"], item["data"])
                if item["event"] in {"done", "error"}:
                    break
        finally:
            self._queues[project_id].remove(queue)

    @staticmethod
    def format_sse(event: str, data: dict[str, Any]) -> str:
        return f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"


progress_hub = ProgressHub()
