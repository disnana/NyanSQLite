"""Task admission before the shared connection and writer locks."""

from __future__ import annotations

import asyncio
import math
from collections import OrderedDict
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any, Optional, Union

from .exceptions import AdmissionTimeoutError


async def drain(future: asyncio.Future[Any]) -> Any:
    """Wait for the SQLite worker to finish even when the caller is cancelled repeatedly."""
    try:
        return await asyncio.shield(future)
    except asyncio.CancelledError:
        while not future.done():
            try:
                await asyncio.shield(future)
            except asyncio.CancelledError:
                continue
            except Exception:
                break
        if not future.cancelled():
            future.exception()
        raise


class Admission:
    """FIFO on one event loop. Only the queue and counters are retained."""

    def __init__(self, limit: Optional[int], timeout: Optional[float]) -> None:
        if limit is not None and (isinstance(limit, bool) or not isinstance(limit, int) or limit <= 0):
            raise ValueError("max_pending_operations must be a positive integer or None")
        if timeout is not None:
            if limit is None:
                raise ValueError("admission_timeout requires max_pending_operations")
            if isinstance(timeout, bool) or not isinstance(timeout, (int, float)) or timeout < 0:
                raise ValueError("admission_timeout must be a non-negative finite number or None")
            try:
                timeout = float(timeout)
            except OverflowError as exc:
                raise ValueError("admission_timeout is too large") from exc
            if not math.isfinite(timeout):
                raise ValueError("admission_timeout must be finite")
        self.limit = limit
        self.timeout = timeout
        self._waiting: OrderedDict[asyncio.Future[bool], Optional[float]] = OrderedDict()
        self._closing: Optional[asyncio.Event] = None
        self._active = self._admitted = self._timed_out = 0
        self._cancelled_waiting = self._cancelled_active = 0

    def stats(self) -> dict[str, Optional[Union[int, float]]]:  # noqa: UP007 - typing.get_type_hints on Python 3.9
        return {
            "max_pending_operations": self.limit,
            "admission_timeout": self.timeout,
            "waiting": len(self._waiting),
            "active": self._active,
            "admitted": self._admitted,
            "timed_out": self._timed_out,
            "cancelled_waiting": self._cancelled_waiting,
            "cancelled_active": self._cancelled_active,
        }

    def stop(self) -> asyncio.Event:
        """Reject new arrivals. Previously queued callers keep their place and deadline."""
        if self._closing is None:
            self._closing = asyncio.Event()
        if not self._active:
            self._closing.set()
        return self._closing

    @staticmethod
    def _expire(ticket: asyncio.Future[bool]) -> None:
        if not ticket.done():
            ticket.set_result(False)

    def _release(self) -> None:
        while self._waiting:
            ticket, deadline = self._waiting.popitem(last=False)
            # A busy event loop can resume the owner before running overdue timers.
            if deadline is not None and ticket.get_loop().time() >= deadline:
                self._expire(ticket)
            if not ticket.done():
                # Transfer the slot directly, without giving a newcomer a chance to jump the queue.
                ticket.set_result(True)
                return
        self._active -= 1
        if not self._active and self._closing is not None:
            self._closing.set()

    async def _wait(self) -> bool:
        loop = asyncio.get_running_loop()
        ticket: asyncio.Future[bool] = loop.create_future()
        deadline = loop.time() + self.timeout if self.timeout is not None else None
        self._waiting[ticket] = deadline
        timer = loop.call_at(deadline, self._expire, ticket) if deadline is not None else None
        try:
            return await ticket
        except asyncio.CancelledError:
            self._cancelled_waiting += 1
            # Cancellation can arrive between a grant and resumption of its task.
            if ticket.done() and not ticket.cancelled() and ticket.result():
                self._release()
            raise
        finally:
            if timer is not None:
                timer.cancel()
            self._waiting.pop(ticket, None)

    @asynccontextmanager
    async def slot(self) -> AsyncIterator[None]:
        if self._closing is not None:
            raise RuntimeError("The database is closing or closed")
        if self.limit is None or self._active < self.limit:
            self._active += 1
        elif self.timeout == 0 or not await self._wait():
            self._timed_out += 1
            raise AdmissionTimeoutError("Timed out before admission to the database")
        self._admitted += 1
        try:
            yield
        except asyncio.CancelledError:
            self._cancelled_active += 1
            raise
        finally:
            self._release()
