"""In-memory rate limiting for password login attempts.

Limits failed logins per (username, client IP): 5 failed attempts within
15 minutes. An attempt is reserved atomically *before* the password is checked
(``acquire``), so parallel requests cannot all pass the check at once; a
successful login resets the counter (``reset``).

Known limitations (documented in API_README.md):
- the counters live in process memory and are reset on restart;
- separate worker processes do not share counters;
- for a multi-process/public deployment use a shared store (e.g. Redis).

Memory is bounded by ``max_entries``. Expired records are purged globally,
and when the store is full new keys are refused (429) instead of evicting
active counters, so eviction cannot be used to bypass the limit.
"""

from __future__ import annotations

import math
import threading
import time
from typing import Callable

MAX_FAILED_ATTEMPTS = 5
WINDOW_SECONDS = 15 * 60
MAX_ENTRIES = 10_000
PURGE_INTERVAL_SECONDS = 30


def make_key(username: str, client_host: str) -> str:
    return f"{username.strip().lower()}|{(client_host or '').strip().lower()}"


class LoginRateLimiter:
    """Thread-safe bounded sliding-window counter of login attempts."""

    def __init__(
        self,
        max_attempts: int = MAX_FAILED_ATTEMPTS,
        window_seconds: int = WINDOW_SECONDS,
        max_entries: int = MAX_ENTRIES,
        clock: Callable[[], float] = time.monotonic,
        purge_interval: float = PURGE_INTERVAL_SECONDS,
    ) -> None:
        if max_attempts < 1 or window_seconds < 1 or max_entries < 1:
            raise ValueError("Параметры ограничителя должны быть положительными")
        self.max_attempts = max_attempts
        self.window_seconds = window_seconds
        self.max_entries = max_entries
        self.purge_interval = max(0.0, float(purge_interval))
        self._clock = clock
        self._lock = threading.Lock()
        self._failures: dict[str, list[float]] = {}
        self._last_purge: float | None = None

    @property
    def size(self) -> int:
        """Current number of tracked keys (for diagnostics/tests)."""
        with self._lock:
            return len(self._failures)

    def _prune_locked(self, key: str, now: float) -> list[float]:
        cutoff = now - self.window_seconds
        attempts = [
            stamp for stamp in self._failures.get(key, []) if stamp > cutoff
        ]
        if attempts:
            self._failures[key] = attempts
        else:
            self._failures.pop(key, None)
        return attempts

    def _purge_expired_locked(self, now: float) -> int:
        cutoff = now - self.window_seconds
        expired = [
            key
            for key, attempts in self._failures.items()
            if not attempts or attempts[-1] <= cutoff
        ]
        for key in expired:
            del self._failures[key]
        self._last_purge = now
        return len(expired)

    def _maybe_purge_locked(self, now: float) -> None:
        if (
            self._last_purge is None
            or now - self._last_purge >= self.purge_interval
            or len(self._failures) >= self.max_entries
        ):
            self._purge_expired_locked(now)

    def _retry_after_locked(self, attempts: list[float], now: float) -> int:
        return max(
            1,
            math.ceil(attempts[0] + self.window_seconds - now),
        )

    def acquire(self, key: str) -> int:
        """Atomically reserve a login attempt.

        Returns ``0`` when the attempt is allowed (and already counted), or a
        positive number of seconds to wait when the key is already blocked or
        the bounded store is full of active keys (new keys are refused rather
        than evicting active counters). A successful login must call
        ``reset(key)``; a failed one simply leaves the reserved attempt.
        """
        with self._lock:
            now = self._clock()
            self._maybe_purge_locked(now)
            attempts = self._prune_locked(key, now)
            if len(attempts) >= self.max_attempts:
                return self._retry_after_locked(attempts, now)
            if not attempts and len(self._failures) >= self.max_entries:
                # Store is full of active counters: fail closed without
                # evicting anyone (eviction would let an attacker reset the
                # counters of other keys).
                return max(1, math.ceil(self.window_seconds))
            attempts.append(now)
            self._failures[key] = attempts
            return 0

    def retry_after(self, key: str) -> int:
        """Read-only check: seconds until the key may try again, or 0."""
        with self._lock:
            now = self._clock()
            self._maybe_purge_locked(now)
            attempts = self._prune_locked(key, now)
            if len(attempts) >= self.max_attempts:
                return self._retry_after_locked(attempts, now)
            return 0

    def record_failure(self, key: str) -> None:
        """Legacy helper: add a failure without reserving atomically.

        Login routes should use ``acquire`` instead; this method is kept for
        diagnostics/tests and still respects the bounded store.
        """
        with self._lock:
            now = self._clock()
            self._maybe_purge_locked(now)
            attempts = self._prune_locked(key, now)
            if not attempts and len(self._failures) >= self.max_entries:
                return
            attempts.append(now)
            self._failures[key] = attempts

    def reset(self, key: str) -> None:
        with self._lock:
            self._failures.pop(key, None)

    def clear(self) -> None:
        with self._lock:
            self._failures.clear()
            self._last_purge = None
