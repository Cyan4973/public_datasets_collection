#!/usr/bin/env python3
"""Semantic validation of one ChEMBL REST activity page (used by download.sh).

usage: check_page.py PAGE_JSON TARGET_ID OFFSET EXPECTED_TOTAL

Rejects (exit 1) anything that is not a complete, correctly positioned page of
the pinned query: wrong total_count (release drift), wrong offset/limit, short
or over-long page, missing/non-integer activity_id, non-increasing activity_id,
null or non-finite standard_value, unexpected record keys.
"""
import json
import math
import sys

LIMIT = 1000


def fail(msg):
    print(f"check_page: {msg}", file=sys.stderr)
    sys.exit(1)


def main():
    path, tid, offset, expected = sys.argv[1], sys.argv[2], int(sys.argv[3]), int(sys.argv[4])
    try:
        with open(path, "rb") as fh:
            doc = json.load(fh)
    except Exception as exc:  # noqa: BLE001
        fail(f"{path}: not JSON ({exc})")
    if not isinstance(doc, dict) or "page_meta" not in doc or "activities" not in doc:
        fail(f"{path}: missing page_meta/activities")
    pm = doc["page_meta"]
    if pm.get("total_count") != expected:
        fail(f"{tid}: total_count {pm.get('total_count')} != pinned {expected} (release drift?)")
    if pm.get("offset") != offset or pm.get("limit") != LIMIT:
        fail(f"{tid}: page_meta offset/limit {pm.get('offset')}/{pm.get('limit')} != {offset}/{LIMIT}")
    acts = doc["activities"]
    want = min(LIMIT, expected - offset)
    if want <= 0:
        fail(f"{tid}: offset {offset} beyond total {expected}")
    if not isinstance(acts, list) or len(acts) != want:
        fail(f"{tid}: offset {offset}: {len(acts) if isinstance(acts, list) else '?'} rows != {want}")
    prev = -1
    for i, a in enumerate(acts):
        if not isinstance(a, dict):
            fail(f"{tid}: row {i} not an object")
        extra = set(a) - {"activity_id", "standard_value", "data_validity_comment", "value"}
        if extra:
            fail(f"{tid}: row {i} unexpected keys {sorted(extra)}")
        aid = a.get("activity_id")
        if not isinstance(aid, int) or isinstance(aid, bool) or aid <= prev:
            fail(f"{tid}: row {i} activity_id {aid!r} not strictly increasing int")
        prev = aid
        sv = a.get("standard_value")
        if not isinstance(sv, str) or not sv.strip():
            fail(f"{tid}: activity {aid} standard_value {sv!r} not a decimal string")
        try:
            v = float(sv)
        except ValueError:
            fail(f"{tid}: activity {aid} standard_value {sv!r} unparsable")
        if not math.isfinite(v):
            fail(f"{tid}: activity {aid} standard_value {sv!r} non-finite")
        dvc = a.get("data_validity_comment", "MISSING")
        if dvc is not None and not isinstance(dvc, str):
            fail(f"{tid}: activity {aid} data_validity_comment {dvc!r} missing/invalid")
    if pm.get("next") is None and offset + want != expected:
        fail(f"{tid}: last page reached early at offset {offset}")


if __name__ == "__main__":
    main()
