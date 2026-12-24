"""Test-only: the content of access receipts, minus the receipt's own clock and process.

Access receipts (``haejo.access_log``) carry three machine fields whose values
are incidental: ``at`` (ISO time), ``pid`` and ``elapsed_ms``. A digit run in
those values (``…59.291200+00:00``, pid 5000) made "no '1200' in the log"
assertions flaky. ``receipt_payload`` validates each row and blanks ONLY those
three top-level values, after checking each one really is that kind of value.
Everything else — unknown keys, nested objects (even nested ``pid``/``at``),
strings and numbers — is kept and rendered, so a leaked utterance, amount,
label, reference or timestamp-shaped payload still shows up.

    payload = receipt_payload(raw_jsonl)
    assert '1200' not in payload
"""
from __future__ import annotations

import json
import math
from datetime import datetime

__all__ = ['receipt_payload', 'MASKED_KEYS']

MASKED_KEYS = ('at', 'pid', 'elapsed_ms')


def _unique(pairs):
    keys = [key for key, _ in pairs]
    if len(keys) != len(set(keys)):
        raise ValueError('receipt row has a duplicate key')
    return dict(pairs)


def _refuse_constant(_name):
    raise ValueError('receipt row has a non-finite number')


def _check_at(value) -> None:
    if not isinstance(value, str):
        raise ValueError('receipt at is not a timestamp')
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        raise ValueError('receipt at is not a timestamp') from None
    # Exactly what AccessLog writes: an aware datetime's isoformat(), nothing more.
    if parsed.tzinfo is None or parsed.isoformat() != value:
        raise ValueError('receipt at is not a timestamp')


def _check_pid(value) -> None:
    if type(value) is not int or value <= 0:
        raise ValueError('receipt pid is not a process id')


def _check_elapsed(value) -> None:
    if type(value) not in (int, float) or not math.isfinite(value) or value < 0:
        raise ValueError('receipt elapsed_ms is not a duration')


_CHECKS = {'at': _check_at, 'pid': _check_pid, 'elapsed_ms': _check_elapsed}


def receipt_payload(raw: str) -> str:
    """Every receipt row re-rendered (``ensure_ascii=False``) with the three machine
    values replaced by ``null``; keys stay. Raises ``ValueError`` (with no row
    content in the message) on a line that is not a JSON object or on a machine
    field whose value is not what it claims to be."""
    if not isinstance(raw, str):
        raise ValueError('receipt text must be str')
    rows = []
    for line in raw.splitlines():
        if not line.strip():
            continue
        try:
            row = json.loads(line, object_pairs_hook=_unique, parse_constant=_refuse_constant)
        except (ValueError, RecursionError):
            raise ValueError('receipt line is not valid JSON') from None
        if not isinstance(row, dict):
            raise ValueError('receipt line is not an object')
        for key, check in _CHECKS.items():
            if key in row:
                check(row[key])
                row[key] = None
        rows.append(json.dumps(row, ensure_ascii=False, separators=(',', ':')))
    return '\n'.join(rows)
