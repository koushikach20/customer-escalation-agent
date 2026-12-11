"""Own one read-only policy index and one non-overlapping worker per batch."""

import asyncio
from collections.abc import Callable
from concurrent.futures import Future, ThreadPoolExecutor, TimeoutError as WorkerTimeout
from dataclasses import dataclass
from datetime import date
from threading import Lock
from time import perf_counter
from typing import Any

from core.config import Settings
from core.contracts import ToolErrorCode
from core.retrieval import HybridRetriever
from core.tools.executor import ToolFailure
from domain.refunds.contracts import TOOL_SPECS, SearchPolicyOut
from domain.refunds.retrieval import PRODUCTION_RANKING, PRODUCTION_SELECTION, load_retriever, search_policy

PolicySearch = Callable[[str, int], SearchPolicyOut]


@dataclass(frozen=True)
class _IndexedPolicySearch:
    retriever: HybridRetriever

    def __call__(
        self, query: str, top_k: int, placed_on: date | None = None, focus: str | None = None,
    ) -> SearchPolicyOut:
        return search_policy(
            self.retriever, query, top_k, placed_on=placed_on, ranking=PRODUCTION_RANKING,
            focus=focus, selection=PRODUCTION_SELECTION,
        )


def build_policy_search(settings: Settings) -> PolicySearch:
    """Open the index and exercise the first embedding and index query."""
    search = _IndexedPolicySearch(load_retriever(settings))
    search("policy", 1)
    return search


class PolicyWorker:
    """Run one synchronous retrieval operation at a time without queuing retries."""

    def __init__(self, initialize: Callable[[], PolicySearch], warmup_timeout: float) -> None:
        self._lock = Lock()
        self._executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="eval-policy")
        self._active: Future[Any] = self._executor.submit(initialize)
        self._search: PolicySearch | None = None
        self.initialization_error: ToolErrorCode | None = None
        try:
            self._search = self._active.result(timeout=warmup_timeout)
        except WorkerTimeout:
            self.initialization_error = ToolErrorCode.TIMEOUT
        except Exception:
            self.initialization_error = ToolErrorCode.UNAVAILABLE

    async def query(self, query: str, top_k: int) -> SearchPolicyOut:
        """Search without a verified placement date."""
        return await self.query_scoped(query, top_k, None)

    async def query_scoped(self, query: str, top_k: int, placed_on: date | None) -> SearchPolicyOut:
        """Search within the scope of a verified order date."""
        return await self.query_plan(query, top_k, placed_on, None)

    async def query_plan(self, query: str, top_k: int, placed_on: date | None, focus: str | None) -> SearchPolicyOut:
        """Decline a retry while an earlier synchronous operation is still active."""
        if self.initialization_error is not None:
            raise ToolFailure(self.initialization_error, "Policy initialization did not complete")
        with self._lock:
            if self.pending:
                raise ToolFailure(ToolErrorCode.TIMEOUT, "Previous policy query is still running")
            assert self._search is not None
            if isinstance(self._search, _IndexedPolicySearch):
                future = self._executor.submit(self._search, query, top_k, placed_on, focus)
            else:
                future = self._executor.submit(self._search, query, top_k)
            self._active = future
        return await asyncio.wrap_future(future)

    @property
    def pending(self) -> bool:
        """Indicate whether the worker still owns unfinished synchronous work."""
        return not self._active.done()

    def close(self) -> tuple[float, bool]:
        """Wait briefly for cleanup and disclose any still-running synchronous work."""
        started = perf_counter()
        try:
            self._active.result(timeout=TOOL_SPECS["search_policy"].timeout_s)
        except Exception:
            pass
        pending = not self._active.done()
        self._executor.shutdown(wait=not pending, cancel_futures=True)
        return perf_counter() - started, pending
