#!/usr/bin/env python3
"""Semantic validation of one downloaded CRaTER L0 primary-science byte-range prefix.

Usage: validate_prefix.py PREFIX_FILE PRODUCT_ID EXPECTED_BYTES
Exit 0 and print a one-line summary when valid; exit 1 with a reason otherwise.
"""
from __future__ import annotations

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import crater_l0 as C  # noqa: E402

MIN_EVENTS = 100_000


def validate(path: str, product_id: str, expected: int) -> str:
    buf = open(path, "rb").read()
    if len(buf) != expected:
        raise C.DecodeError(f"size {len(buf)} != expected prefix {expected}")
    h = C.parse_lro_header(buf)
    if h["fileid"] != C.FILEID_PRIMARY:
        raise C.DecodeError(f"LRO header FILEID {h['fileid']} != 200")
    if h["filename"] != product_id:
        raise C.DecodeError(f"LRO header FILENAME {h['filename']!r} != {product_id!r}")
    npk = nev = 0
    last_t = None
    gen = C.iter_packets(buf)
    end = C.LRO_HEADER_BYTES
    while True:
        try:
            off, ph, ev = next(gen)
        except StopIteration as stop:
            end = stop.value
            break
        bad = (ph["apid"] != C.APID_PRIMARY or ph["version"] != 0 or ph["type"] != 0
               or ph["sechdr"] != 1 or ph["segflags"] != 3 or ph["reserved1"] != 0
               or ph["reserved2"] != 0 or ph["testflag"] != 0 or ph["serial"] != 2)
        if bad:
            raise C.DecodeError(f"packet at {off}: unexpected header {ph}")
        t = ph["time"]
        if not (h["start_sec"] - 1 <= t <= h["stop_sec"] + 1):
            raise C.DecodeError(f"packet at {off}: time {t} outside file span")
        if last_t is not None and t < last_t:
            raise C.DecodeError(f"packet at {off}: time went backwards {last_t}->{t}")
        last_t = t
        npk += 1
        nev += len(ev) // C.EVENT_BYTES
    tail = len(buf) - end
    if tail >= C.MAX_PACKET_BYTES:
        raise C.DecodeError(f"undecoded tail of {tail} bytes")
    if nev < MIN_EVENTS:
        raise C.DecodeError(f"only {nev} events")
    return (f"ok packets={npk} events={nev} tail_bytes={tail} "
            f"window_s={last_t - h['start_sec']}")


def main() -> int:
    path, pid, expected = sys.argv[1], sys.argv[2], int(sys.argv[3])
    try:
        print(validate(path, pid, expected))
    except C.DecodeError as exc:
        print(f"INVALID {os.path.basename(path)}: {exc}")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
