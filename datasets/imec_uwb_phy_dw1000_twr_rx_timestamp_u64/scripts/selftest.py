#!/usr/bin/env python3
"""Self-test the T4 parser and the ADS-TWR unit check on a synthetic CSV.

Usage: selftest.py <scratch_dir>
"""

from __future__ import annotations

import random
import struct
import sys
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
import build_samples as B  # noqa: E402
import common as C  # noqa: E402
import verify_samples as V  # noqa: E402


def main() -> int:
    scratch = Path(sys.argv[1])
    scratch.mkdir(parents=True, exist_ok=True)
    rng = random.Random(7)
    m = C.COUNTER_MODULUS
    lines = [",".join(C.EXPECTED_HEADER)]
    expected = []
    t1 = 1_000_000_000_000
    for i in range(1500):
        t1 = (t1 + 27_091_700_000 + rng.randint(-3000, 3000)) % m
        if i == 750:
            t1 = 30_000_000_000    # PHY switch: DW1000 re-initialised, counter restarts
        channel = "5" if i < 750 else "7"
        tof = rng.randint(500, 4000)
        db = 13_193_427_835 + rng.randint(-50, 50)
        da = 353_017_805 + rng.randint(-50, 50)
        anchor_off = rng.randint(0, m - 1)
        t2 = (t1 + tof + anchor_off) % m
        t3 = (t2 + db) % m
        t4 = (t3 + tof - anchor_off) % m
        t5 = (t4 + da) % m
        t6 = (t5 + tof + anchor_off) % m
        dist = round(C.ads_twr_tof_mm(t1, t2, t3, t4, t5, t6))
        t4_tok = str(t4)
        if i == 10:
            t4_tok = ""            # empty -> dropped
        elif i == 11:
            t4_tok = "12.5"        # non-integer -> dropped
        elif i == 12:
            t4_tok = f"{t4}.0"     # integral float form -> kept
        row = [str(i), str(1000 + i), "10", "0", channel, "110", "1024", "64", "8b8b8b8b", "1e-06",
               "-100.0", "-110.0", "0", "0", "0", str(t1), str(900 + i), "10", str(dist),
               "8b8b8b8b", "1e-06", "-95.0", "-105.0", "0.0", "0", "0",
               str(t2), str(t3), t4_tok, str(t5), str(t6)]
        assert len(row) == len(C.EXPECTED_HEADER)
        lines.append(",".join(row))
        if t4_tok not in ("", "12.5"):
            expected.append(t4)
    lines.append("1,2,3")      # malformed row -> dropped
    path = scratch / "office_lab_node_99_short.csv"
    path.write_bytes(("\r\n".join(lines) + "\r\n").encode("ascii"))

    values, info = B.process_file(path)
    assert values == expected, "build parser mismatch"
    assert info["rows"] == 1501 and info["dropped"] == 3, info
    assert info["tof_match_fraction"] > 0.99, info
    assert info["slot_delta_in_band_fraction"] > 0.99, info
    assert info["counter_wraps"] >= 30, info
    assert info["counter_reinits"] == 1 and info["config_blocks"] == 2, info
    vvals, vrows, vkeys = V.rederive(path)
    assert vvals == expected and vrows == 1501, "verify parser mismatch"
    assert V.block_stats(vvals, vkeys) == (info["counter_wraps"], info["counter_reinits"], 2)
    raw = struct.pack(f"<{len(values)}Q", *values)
    assert struct.unpack(f"<{len(values)}Q", raw)[12] == expected[12]
    assert C.parse_tick(" 42 ") == (42, "int") and C.parse_tick("1e5")[1] == "nonint"
    assert C.parse_tick("-5")[1] == "nonint"
    print(f"selftest ok: {len(values)} values, wraps={info['counter_wraps']}, "
          f"reinits={info['counter_reinits']}, blocks={info['config_blocks']}, "
          f"tof_match={info['tof_match_fraction']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
