from __future__ import annotations

"""Pluggable state backend for stateful runtime guards (loop / budget / rate /
crescendo). The default is in-memory and process-local; inject a Redis- or
DB-backed implementation that satisfies :class:`StateStore` to share guard state
across workers and survive restarts (closes the distributed-state gap).
"""

import json
import os
import threading
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Protocol, runtime_checkable

try:  # pragma: no cover - 플랫폼 분기
    import fcntl
except ImportError:  # pragma: no cover - Windows
    fcntl = None  # type: ignore[assignment]


@runtime_checkable
class StateStore(Protocol):
    """Minimal counter/accumulator contract a guard backend must satisfy."""

    def incr(self, key: str, *, ttl: float | None = None) -> int:
        """Increment an integer counter and return the new value."""

    def add_float(self, key: str, amount: float, *, ttl: float | None = None) -> float:
        """Add to a float accumulator and return the new total."""

    def get_int(self, key: str) -> int:
        ...

    def get_float(self, key: str) -> float:
        ...

    def reset(self, key: str) -> None:
        ...

    # Backends that are visible to every worker set this True. It is read by
    # KillSwitch/RuntimeGuard to tell an operator whether a "global" halt or a
    # budget ceiling actually covers the fleet or only this process.
    shared: bool


class InMemoryStateStore:
    """Thread-safe, TTL-aware, **process-local** default store.

    Measured consequence with 2 workers (round-4 verification): a single-use
    approval is accepted twice, the loop breaker allows 2x its ceiling, a budget
    of 10 spends 20, a 3/window rate limit passes 6 — and a tripped *global*
    kill switch halts only the process that tripped it. Every stateful guarantee
    becomes per-worker, i.e. multiplied by the worker count.

    ``shared = False`` makes that machine-checkable; a Redis/DB backend must set
    it True so :meth:`KillSwitch.coverage` and the guard metadata stop warning.
    """

    shared = False

    def __init__(self, *, sweep_every: int = 512) -> None:
        self._lock = threading.Lock()
        self._values: dict[str, float] = {}
        self._expiry: dict[str, float] = {}
        # Expiry was previously *lazy only*: a key was purged when it was next
        # touched. Single-use keys (approval nonces, per-request rate buckets)
        # are never touched again, so their entries survived long past their TTL
        # — the store grew without bound in exactly the write pattern TTLs exist
        # for. A periodic sweep bounds that.
        self._sweep_every = max(1, sweep_every)
        self._writes_since_sweep = 0

    def _now(self) -> float:
        return time.time()

    def _purge_if_expired(self, key: str) -> None:
        exp = self._expiry.get(key)
        if exp is not None and self._now() >= exp:
            self._values.pop(key, None)
            self._expiry.pop(key, None)

    def _maybe_sweep(self) -> None:
        """Drop every expired key. Amortised: runs once per ``sweep_every`` writes."""
        self._writes_since_sweep += 1
        if self._writes_since_sweep < self._sweep_every:
            return
        self._writes_since_sweep = 0
        now = self._now()
        stale = [k for k, exp in self._expiry.items() if now >= exp]
        for key in stale:
            self._values.pop(key, None)
            self._expiry.pop(key, None)

    def sweep_expired(self) -> int:
        """Force a full expiry sweep; returns how many keys were reclaimed."""
        with self._lock:
            now = self._now()
            stale = [k for k, exp in self._expiry.items() if now >= exp]
            for key in stale:
                self._values.pop(key, None)
                self._expiry.pop(key, None)
            self._writes_since_sweep = 0
            return len(stale)

    def incr(self, key: str, *, ttl: float | None = None) -> int:
        with self._lock:
            self._maybe_sweep()
            self._purge_if_expired(key)
            value = int(self._values.get(key, 0)) + 1
            self._values[key] = value
            if ttl is not None and key not in self._expiry:
                self._expiry[key] = self._now() + ttl
            return value

    def add_float(self, key: str, amount: float, *, ttl: float | None = None) -> float:
        with self._lock:
            self._maybe_sweep()
            self._purge_if_expired(key)
            value = float(self._values.get(key, 0.0)) + float(amount)
            self._values[key] = value
            if ttl is not None and key not in self._expiry:
                self._expiry[key] = self._now() + ttl
            return value

    def get_int(self, key: str) -> int:
        with self._lock:
            self._purge_if_expired(key)
            return int(self._values.get(key, 0))

    def get_float(self, key: str) -> float:
        with self._lock:
            self._purge_if_expired(key)
            return float(self._values.get(key, 0.0))

    def reset(self, key: str) -> None:
        with self._lock:
            self._values.pop(key, None)
            self._expiry.pop(key, None)


class FileStateStore:
    """**프로세스 간 공유** 파일 백엔드 (``shared = True``).

    :class:`InMemoryStateStore` 의 docstring이 적어둔 결과 — 워커 2개면 단발 승인이
    두 번 통과하고, 전역 킬스위치가 **튜립한 프로세스만** 멈춘다 — 는 지금까지
    "Redis를 붙이면 해결된다"로만 서술돼 있었다. 그런데 대부분의 배포는 Redis를 쓰지
    않는다. 같은 호스트의 워커들이 파일 하나를 공유하면 그 구멍은 의존성 없이 닫힌다.

    한계를 먼저 적는다 — **같은 파일시스템을 보는 프로세스에만** 유효하다. 호스트가
    여러 대면 여전히 호스트 수만큼 곱해진다. NFS 위에서는 ``flock`` 의미가 구현에
    따라 다르므로 **로컬 디스크에 두라**.

    비용: 연산 1회 = 잠금 + 읽기 + 쓰기. 인메모리보다 수십 배 느리다. 킬스위치·승인
    nonce·예산처럼 **틀리면 안 되는** 상태에 쓰고, 초당 수천 회 도는 카운터에는 쓰지 마라.
    """

    shared = True

    def __init__(self, path: str, *, fsync: bool = False) -> None:
        self._path = Path(path)
        self._lock_path = Path(str(path) + ".lock")
        self._fsync = fsync
        self._path.parent.mkdir(parents=True, exist_ok=True)
        # 스레드 간에도 안전해야 한다. flock은 (POSIX 구현에 따라) 같은 프로세스의
        # 두 스레드를 갈라주지 못할 수 있으므로 프로세스 내부는 별도 락으로 막는다.
        self._thread_lock = threading.Lock()

    # -- 잠금 ---------------------------------------------------------------
    @contextmanager
    def _locked(self):
        with self._thread_lock:
            fd = os.open(str(self._lock_path), os.O_RDWR | os.O_CREAT, 0o600)
            try:
                if fcntl is not None:
                    fcntl.flock(fd, fcntl.LOCK_EX)
                else:  # pragma: no cover — Windows 폴백
                    self._spin_lock()
                yield
            finally:
                try:
                    if fcntl is not None:
                        fcntl.flock(fd, fcntl.LOCK_UN)
                    else:  # pragma: no cover
                        self._spin_unlock()
                finally:
                    os.close(fd)

    def _spin_lock(self, *, timeout: float = 5.0) -> None:  # pragma: no cover
        # ``os.mkdir`` 는 원자적이다 — fcntl이 없는 플랫폼의 최소 상호배제.
        deadline = time.time() + timeout
        marker = str(self._lock_path) + ".d"
        while True:
            try:
                os.mkdir(marker)
                return
            except FileExistsError:
                if time.time() > deadline:
                    # 잠금을 못 얻었다고 가드를 멈추면 가용성이 죽는다. 경합은
                    # 드물고, 여기서 진행하면 최악이 인메모리와 같아진다.
                    return
                time.sleep(0.01)

    def _spin_unlock(self) -> None:  # pragma: no cover
        try:
            os.rmdir(str(self._lock_path) + ".d")
        except OSError:
            pass

    # -- 직렬화 -------------------------------------------------------------
    def _read(self) -> tuple[dict[str, float], dict[str, float]]:
        try:
            raw = self._path.read_text(encoding="utf-8")
        except OSError:
            return {}, {}
        try:
            data = json.loads(raw)
        except json.JSONDecodeError:
            # 손상된 상태 파일 앞에서 예외를 던지면 가드가 통째로 죽는다. 빈
            # 상태로 계속 가되, 이는 **카운터가 0으로 리셋됨**을 뜻한다.
            return {}, {}
        return dict(data.get("values") or {}), dict(data.get("expiry") or {})

    def _write(self, values: dict[str, float], expiry: dict[str, float]) -> None:
        payload = json.dumps({"values": values, "expiry": expiry}, ensure_ascii=False)
        tmp = self._path.with_suffix(self._path.suffix + f".tmp{os.getpid()}")
        fd = os.open(str(tmp), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        try:
            os.write(fd, payload.encode("utf-8"))
            if self._fsync:
                os.fsync(fd)
        finally:
            os.close(fd)
        os.replace(tmp, self._path)

    def _purge(self, values: dict[str, float], expiry: dict[str, float]) -> None:
        now = time.time()
        for key, exp in list(expiry.items()):
            if exp <= now:
                expiry.pop(key, None)
                values.pop(key, None)

    # -- StateStore 계약 -----------------------------------------------------
    def incr(self, key: str, *, ttl: float | None = None) -> int:
        with self._locked():
            values, expiry = self._read()
            self._purge(values, expiry)
            new = int(values.get(key, 0)) + 1
            values[key] = new
            if ttl is not None and key not in expiry:
                expiry[key] = time.time() + ttl
            self._write(values, expiry)
            return new

    def add_float(self, key: str, amount: float, *, ttl: float | None = None) -> float:
        with self._locked():
            values, expiry = self._read()
            self._purge(values, expiry)
            new = float(values.get(key, 0.0)) + float(amount)
            values[key] = new
            if ttl is not None and key not in expiry:
                expiry[key] = time.time() + ttl
            self._write(values, expiry)
            return new

    def get_int(self, key: str) -> int:
        with self._locked():
            values, expiry = self._read()
            self._purge(values, expiry)
            return int(values.get(key, 0))

    def get_float(self, key: str) -> float:
        with self._locked():
            values, expiry = self._read()
            self._purge(values, expiry)
            return float(values.get(key, 0.0))

    def reset(self, key: str) -> None:
        with self._locked():
            values, expiry = self._read()
            values.pop(key, None)
            expiry.pop(key, None)
            self._write(values, expiry)

    def snapshot(self) -> dict[str, float]:
        """만료되지 않은 키 전체. 운영자 콘솔이 상태를 그대로 보여줄 때 쓴다."""
        with self._locked():
            values, expiry = self._read()
            self._purge(values, expiry)
            return dict(values)
