from __future__ import annotations

"""Canonical, type-tagged serialisation for security digests.

Why this module exists
----------------------
``idempotency_key`` and ``runtime._loop_key`` both derived their digest from
``json.dumps(args, sort_keys=True, default=str)``. ``default=str`` is a
*coercion*, and a coercion is the enemy of a digest: it maps distinct values
onto the same bytes.

    >>> import json
    >>> from decimal import Decimal
    >>> json.dumps({"amount": "100"}, default=str)
    '{"amount": "100"}'
    >>> json.dumps({"amount": Decimal("100")}, default=str)
    '{"amount": "100"}'

For a dedup key that is a bug — two different calls are treated as the same
call, so the second silently adopts the first one's result. For an *approval*
binding it would be a bypass: an operator approves ``amount=Decimal("100")``
and the agent executes ``amount="100"`` — or, with dict keys collapsing under
``json.dumps`` (``{1: x}`` and ``{"1": x}`` serialise identically), something
further afield.

So the security binding gets its own canonicaliser, and the pre-existing key
functions are switched onto the non-strict form of the same code. Fixing the
digest *before* anything security-relevant consumes it is deliberate: reusing
the old coercing helper for approval binding is precisely how a dedup bug
becomes an authorisation bypass.

Design
------
Every value is wrapped in an explicit ``{"t": <tag>, ...}`` envelope, so the
type is part of the hashed bytes rather than something the encoder is free to
erase. Two values digest identically only if they have the same type *and* the
same canonical content.

The rule the tags follow
------------------------
Two rules, and they are not the same rule:

* **Across types, identity decides.** ``True`` is not ``1``, an ``Enum`` member
  is not its ``.value``, a ``tuple`` is not a ``list``, a ``PureWindowsPath``
  is not a ``PurePosixPath`` — even where Python's ``==`` says otherwise
  (``IntEnum.ONE == 1`` is ``True``). What the operator approved was a value of
  a particular type, and a tool is free to dispatch on that type.
* **Within one type, equality decides.** The canonical form is the normal form
  of the value's equality class, so ``Decimal("1.0")`` and ``Decimal("1.00")``
  digest alike, and two aware datetimes naming the same instant digest alike.
  Splitting an equality class denies an honest caller who reconstructed the
  approved value from a database instead of holding the original object.

The one deliberate exception is signed zero: ``-0.0`` and ``0.0`` compare equal
but stay distinct, because the sign is observable (``math.copysign``, ``1/x``,
formatting) and because the upstream ``negative-zero`` conformance vector says
so. An exception that is written down is a decision; one that is not is a bug.

* ``int`` is stored as a decimal string (arbitrary precision survives), ``float``
  as :meth:`float.hex` (exact; ``-0.0`` and ``0.0`` therefore differ, matching
  the negative-zero conformance vector).
* ``dict`` becomes an ordered list of ``[key, value]`` pairs sorted by the
  serialised *canonical key*, so key type is preserved and ordering is stable.
* ``set``/``frozenset`` members are sorted the same way.
* **No Unicode normalisation is performed.** Composed (NFC) and decomposed (NFD)
  spellings of the same grapheme are different byte sequences and therefore
  different digests. This is a choice, not an oversight: normalising inside a
  security digest means the value that was approved is not the value that was
  hashed. Callers that want NFC must normalise *before* they hand the value in,
  on both the approval and the execution path.

``strict=True`` (the default) additionally fails closed: non-finite floats,
cycles, over-large structures and types outside the known-safe set raise
:class:`NotCanonicalizable` rather than degrading to ``repr``. A ``repr``
fallback is fine for a dedup key — two objects sharing a ``repr`` merely dedup
together — and unacceptable for an authorisation binding, where it would let
an attacker-shaped object impersonate an approved one.

This canonical form is AgentShield's own. It does **not** claim byte-level
equality with decionis/agent-safe-pipeline's ``agent-safe-intent-v1``; the
conformance vectors imported from that project are asserted as *properties*
(these two inputs must not collide), not as fixed expected digests.
"""

import datetime as _datetime
import decimal as _decimal
import enum as _enum
import hashlib
import json
import math
import pathlib as _pathlib
import sys as _sys
import uuid as _uuid
from typing import Any

__all__ = [
    "NotCanonicalizable",
    "canonical",
    "canonical_json",
    "canonical_digest",
    "MAX_DEPTH",
    "MAX_ENTRIES",
    "MAX_SEQUENCE",
    "MAX_BYTES",
]

# Bounds. An unbounded canonicaliser is a denial-of-service surface: the digest
# is computed on caller-supplied arguments, inside the authorisation path.
MAX_DEPTH = 20
MAX_ENTRIES = 5000
MAX_SEQUENCE = 1000
MAX_BYTES = 100_000


class NotCanonicalizable(ValueError):
    """The value cannot be canonicalised safely (cycle, unknown type, bound)."""


class _Budget:
    __slots__ = ("entries",)

    def __init__(self) -> None:
        self.entries = 0

    def spend(self, n: int = 1) -> None:
        self.entries += n
        if self.entries > MAX_ENTRIES:
            raise NotCanonicalizable(f"too many entries (>{MAX_ENTRIES})")


def canonical(value: Any, *, strict: bool = True) -> Any:
    """Return a JSON-safe, type-tagged canonical form of ``value``."""
    return _canonical(value, strict, 0, set(), _Budget())


def canonical_json(value: Any, *, strict: bool = True) -> str:
    """Canonical form serialised deterministically."""
    text = json.dumps(
        canonical(value, strict=strict),
        sort_keys=True,
        ensure_ascii=False,
        separators=(",", ":"),
        allow_nan=False,
    )
    if len(text.encode("utf-8")) > MAX_BYTES:
        raise NotCanonicalizable(f"canonical payload exceeds {MAX_BYTES} bytes")
    return text


def canonical_digest(scope: str, value: Any, *, strict: bool = True) -> str:
    """SHA-256 over ``scope`` and the canonical form of ``value``.

    ``scope`` is length-prefixed rather than merely concatenated so that a
    scope/value boundary cannot be moved by a crafted scope string.
    """
    payload = canonical_json(value, strict=strict)
    material = f"{len(scope)}:{scope}|{payload}"
    return hashlib.sha256(material.encode("utf-8")).hexdigest()


def _canonical(value: Any, strict: bool, depth: int, seen: set[int], budget: _Budget) -> Any:
    if depth > MAX_DEPTH:
        raise NotCanonicalizable(f"nesting deeper than {MAX_DEPTH}")
    budget.spend()

    if value is None:
        return {"t": "null"}
    # Enum before every scalar branch. ``IntEnum``/``StrEnum`` members *are*
    # ints and strs, so a later Enum branch never runs for them: an approval of
    # ``Amount.ONE`` digested exactly as ``1`` and accepted the bare primitive.
    if isinstance(value, _enum.Enum):
        cls = type(value)
        if strict and _resolve(cls) is not cls:
            # ``module.qualname`` is not an identity. Two enum classes built at
            # runtime under one name — or a class shadowed by a later import —
            # share a tag, so an approval of one accepts a member of the other.
            raise NotCanonicalizable(f"enum class is not resolvable at {_qualname(cls)}")
        return {"t": "enum", "cls": _qualname(cls), "v": _canonical(value.value, strict, depth + 1, seen, budget)}
    # bool before int — bool *is* an int in Python, and True must not digest as 1.
    if isinstance(value, bool):
        return {"t": "bool", "v": value}
    if isinstance(value, int):
        return {"t": "int", "v": str(value)}
    if isinstance(value, float):
        if not math.isfinite(value):
            if strict:
                raise NotCanonicalizable(f"non-finite float: {value!r}")
            return {"t": "float", "v": repr(value)}
        # float.hex() is exact and distinguishes -0.0 from 0.0.
        return {"t": "float", "v": value.hex()}
    if isinstance(value, str):
        return {"t": "str", "v": value}  # no Unicode normalisation — see module docstring
    if isinstance(value, (bytes, bytearray)):
        return {"t": "bytes", "v": bytes(value).hex()}

    # --- known-safe non-JSON scalars ------------------------------------
    if isinstance(value, _decimal.Decimal):
        if not value.is_finite():
            if strict:
                raise NotCanonicalizable(f"non-finite Decimal: {value!r}")
            return {"t": "decimal", "v": str(value)}
        # Trailing zeros are not information: Decimal("1.0") == Decimal("1.00"),
        # and an approval of one must not reject the other because a database
        # column handed the caller a different scale. normalize() collapses the
        # exponent; the explicit zero collapses -0 and 0E+5 onto one form.
        norm = value.normalize()
        return {"t": "decimal", "v": "0" if norm == 0 else str(norm)}
    if isinstance(value, _datetime.datetime):
        # Aware datetimes naming the same instant are equal, so they digest
        # alike; a naive one is not comparable to either and keeps its own tag.
        if value.tzinfo is not None and value.utcoffset() is not None:
            return {"t": "datetime_utc", "v": value.astimezone(_datetime.timezone.utc).isoformat()}
        return {"t": "datetime", "v": value.isoformat()}
    if isinstance(value, _datetime.date):
        return {"t": "date", "v": value.isoformat()}
    if isinstance(value, _datetime.time):
        offset = value.utcoffset()
        if offset is not None:
            # Aware times compare by their UTC offset, so normalise the same way.
            shifted = (
                _datetime.datetime.combine(_datetime.date(1970, 1, 1), value.replace(tzinfo=None)) - offset
            ).time()
            return {"t": "time_utc", "v": shifted.isoformat()}
        return {"t": "time", "v": value.isoformat()}
    if isinstance(value, _uuid.UUID):
        return {"t": "uuid", "v": str(value)}
    if isinstance(value, _pathlib.PurePath):
        # The flavour is part of the identity — PurePosixPath("a/b") and
        # PureWindowsPath("a/b") are unequal and shared one "path" tag. Within
        # the Windows flavour the comparison is case-insensitive, which is why
        # the normal form folds case there and nowhere else.
        if isinstance(value, _pathlib.PureWindowsPath):
            return {"t": "path_windows", "v": str(value).lower()}
        return {"t": "path_posix", "v": value.as_posix()}

    # --- containers -----------------------------------------------------
    marker = id(value)
    if isinstance(value, (dict, list, tuple, set, frozenset)):
        if marker in seen:
            raise NotCanonicalizable("cycle detected")
        seen = seen | {marker}

    if isinstance(value, dict):
        if len(value) > MAX_SEQUENCE:
            raise NotCanonicalizable(f"mapping longer than {MAX_SEQUENCE}")
        pairs = []
        for key, item in value.items():
            ck = _canonical(key, strict, depth + 1, seen, budget)
            cv = _canonical(item, strict, depth + 1, seen, budget)
            pairs.append((_sort_key(ck), [ck, cv]))
        pairs.sort(key=lambda p: p[0])
        _reject_duplicate_keys(pairs)
        return {"t": "dict", "v": [p[1] for p in pairs]}
    if isinstance(value, (list, tuple)):
        if len(value) > MAX_SEQUENCE:
            raise NotCanonicalizable(f"sequence longer than {MAX_SEQUENCE}")
        tag = "tuple" if isinstance(value, tuple) else "list"
        return {"t": tag, "v": [_canonical(i, strict, depth + 1, seen, budget) for i in value]}
    if isinstance(value, (set, frozenset)):
        if len(value) > MAX_SEQUENCE:
            raise NotCanonicalizable(f"set larger than {MAX_SEQUENCE}")
        tag = "frozenset" if isinstance(value, frozenset) else "set"
        members = [_canonical(i, strict, depth + 1, seen, budget) for i in value]
        members.sort(key=_sort_key)
        return {"t": tag, "v": members}

    # --- anything else ---------------------------------------------------
    if strict:
        raise NotCanonicalizable(f"unsupported type for a security digest: {_qualname(type(value))}")
    try:
        text = repr(value)
    except Exception:  # noqa: BLE001 — a broken __repr__ must not break dedup
        text = "<unrepresentable>"
    return {"t": "obj", "cls": _qualname(type(value)), "v": text}


def _resolve(cls: type) -> Any:
    """Walk ``module.qualname`` back to an object, or ``None``.

    Returning the class itself is the only evidence that its tag names it
    uniquely; anything else (a runtime-built enum, a shadowed name, a class
    defined inside a function) has a tag that another class can also claim.
    """
    obj: Any = _sys.modules.get(getattr(cls, "__module__", "") or "")
    for part in (getattr(cls, "__qualname__", "") or "").split("."):
        if obj is None or not part:
            return None
        obj = getattr(obj, part, None)
    return obj


def _qualname(cls: type) -> str:
    module = getattr(cls, "__module__", "") or ""
    name = getattr(cls, "__qualname__", None) or getattr(cls, "__name__", "?")
    return f"{module}.{name}" if module and module != "builtins" else str(name)


def _sort_key(canonical_value: Any) -> str:
    return json.dumps(canonical_value, sort_keys=True, ensure_ascii=False, separators=(",", ":"))


def _reject_duplicate_keys(pairs: list[tuple[str, list[Any]]]) -> None:
    """Two distinct keys must never canonicalise to the same bytes.

    Python dicts cannot hold two equal keys, but they can hold keys that are
    *unequal* and yet canonicalise alike if a tag is ever added carelessly.
    Detecting it here turns a future encoding mistake into a loud failure
    instead of a silent digest collision.
    """
    for i in range(1, len(pairs)):
        if pairs[i][0] == pairs[i - 1][0]:
            raise NotCanonicalizable("duplicate canonical key")
