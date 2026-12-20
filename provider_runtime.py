"""Process-local storage and transport for blocking provider calls."""

import json
import logging
import os
import threading
import time
import urllib.request
from collections import OrderedDict
from concurrent.futures import Future
from urllib.error import HTTPError


LOG = logging.getLogger("aeropace.providers")
if os.environ.get("AEROPACE_LOG_TIMINGS") == "1":
    LOG.setLevel(logging.INFO)
    LOG.addHandler(logging.StreamHandler())
    LOG.propagate = False
USER_AGENT = "AeroPace/1.0 (https://github.com/nkxun/AeroPace)"
ROUTER = "https://routing.openstreetmap.de/"


def event(provider, outcome, started, **fields):
    """Never log provider URLs, user queries, credentials or response bodies."""
    if LOG.isEnabledFor(logging.INFO):
        LOG.info(
            json.dumps(
                dict(
                    provider=provider,
                    outcome=outcome,
                    elapsed_ms=round((time.monotonic() - started) * 1000, 1),
                    **fields,
                )
            )
        )


class ProviderCache:
    """Bounded LRU for validated inputs. Call get() from a worker thread.

    Concurrent callers share one load, including across the separate event loops
    used by the built-in HTTP server. Failed loads never populate the cache.
    """

    def __init__(self, name, ttl, capacity, clock=time.monotonic):
        self.name, self.ttl, self.capacity = name, ttl, capacity
        self.clock = clock
        self.lock = threading.Lock()
        self.entries = OrderedDict()
        self.pending = {}

    def get(self, key, load):
        started = time.monotonic()
        with self.lock:
            now = self.clock()
            entry = self.entries.get(key)
            if entry and entry[0] > now:
                self.entries.move_to_end(key)
                event(self.name, "hit", started)
                return entry[1]
            self.entries.pop(key, None)
            pending = self.pending.get(key)
            owner = pending is None
            if owner:
                pending = self.pending[key] = Future()
        if not owner:
            value = pending.result()
            event(self.name, "shared", started)
            return value
        try:
            value = load()
        except BaseException as exc:
            # Unblock waiters even when a loader fails unexpectedly.
            pending.set_exception(exc)
            event(self.name, "failed", started, error=type(exc).__name__)
            raise
        else:
            with self.lock:
                self.entries[key] = (self.clock() + self.ttl, value)
                if len(self.entries) > self.capacity:
                    self.entries.popitem(last=False)
            pending.set_result(value)
            event(self.name, "miss", started)
            return value
        finally:
            with self.lock:
                self.pending.pop(key, None)


_route_lock = threading.Lock()
_next_route_request = 0.0


def _wait_for_router(deadline):
    """Respect FOSSGIS's one-request-per-second limit, including retries."""
    global _next_route_request
    if not _route_lock.acquire(timeout=max(0, deadline - time.monotonic())):
        raise TimeoutError("Router queue full")
    try:
        if _next_route_request >= deadline:
            raise TimeoutError("Router queue full")
        time.sleep(max(0, _next_route_request - time.monotonic()))
        _next_route_request = time.monotonic() + 1.05
    finally:
        _route_lock.release()


def get_json(url, timeout=4.0, *, api_key=None):
    """Retry a transient gateway error once within the original socket budget."""
    started = time.monotonic()
    deadline = started + timeout
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    if api_key:
        request.add_unredirected_header("X-API-Key", api_key)
    for attempt in range(2):
        if url.startswith(ROUTER):
            _wait_for_router(deadline)
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError("Request budget exhausted")
        try:
            with urllib.request.urlopen(request, timeout=remaining) as response:
                return json.loads(response.read().decode("utf-8"))
        except HTTPError as exc:
            if exc.fp is not None:
                exc.close()
            if (
                attempt
                or exc.code not in (502, 503, 504)
                or api_key
                or (exc.headers and exc.headers.get("Retry-After"))
                or deadline - time.monotonic() < 0.5
            ):
                raise
            event("router" if url.startswith(ROUTER) else "forecast", "retry", started, status=exc.code)
            time.sleep(0.2)
