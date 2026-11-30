#!/usr/bin/env python3
"""Self-test build_samples.py / verify_samples.py on a synthetic processed.csv.

Usage: selftest.py <scratch_dir>   (must not exist or be empty)

Checks the hex -> '<600h' decode on known words, then builds and verifies a
synthetic run exercising every drop path: PHY deviation, bad hex length,
constant CIR, single-anchor superframes and a duplicate-anchor superframe.
"""

from __future__ import annotations

import json
import random
import struct
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.dont_write_bytecode = True
sys.path.insert(0, str(HERE))
import common as C  # noqa: E402


def main() -> int:
    scratch = Path(sys.argv[1])
    scratch.mkdir(parents=True, exist_ok=True)
    if any(scratch.iterdir()):
        raise SystemExit(f"{scratch} is not empty")

    # Known-value decode checks (hex string is the little-endian byte image).
    word_hex = "cd00" + "ffff" + "0080" + "ff7f" + "6600" * 596
    vals = struct.unpack("<600h", bytes.fromhex(word_hex))
    assert vals[:5] == (205, -1, -32768, 32767, 102), vals[:5]

    rng = random.Random(1234)

    def cir_hex() -> str:
        taps = []
        for i in range(C.CIR_TAPS):
            amp = 9000 if 95 <= i <= 100 else 150
            taps += [rng.randint(-amp, amp), rng.randint(-amp, amp)]
        return struct.pack("<600h", *taps).hex()

    anchors = ["0x9D0D", "0x9CD3", "0x9BD8", "0xE595", "0xE5A0", "0x1566", "0xE589", "0xE36B"]
    lines = [",".join(C.EXPECTED_HEADER)]
    expect = {}

    def row(sf, anchor, cir, channel="5"):
        return ",".join([
            "1700646889.36", "10:528:242:000", " 672729377700", f"{sf}.0", anchor, "0", channel,
            "110", "30", str(rng.randint(250, 555)), f"{rng.randint(700, 760)}.{rng.randint(0, 999):03d}",
            "751", "6106", "17600", "18786", "9532", "48", "-82.018", "-84.534", "0x3EB", cir,
        ])

    for sf in range(100, 300):
        if sf % 40 == 0:      # 5 single-anchor superframes
            lines.append(row(sf, anchors[0], cir_hex()))
            continue
        k = 2 + sf % 7
        chosen = rng.sample(anchors, k)
        for a in chosen:
            lines.append(row(sf, a, cir_hex()))
        if sf == 150:          # duplicate anchor -> whole superframe dropped
            lines.append(row(sf, chosen[0], cir_hex()))
            continue
        expect[sf] = sorted(int(a, 16) for a in chosen)
    lines.append(row(201, "0x1674", cir_hex(), channel="2"))       # PHY deviation
    lines.append(row(202, "0x1674", cir_hex()[:-4]))                # bad cir length
    lines.append(row(203, "0x1674", "0000" * 600))                  # constant cir
    csv_path = scratch / "processed.csv"
    csv_path.write_text("\n".join(lines) + "\n", encoding="ascii")

    data_dir = scratch / "data"
    common_args = [str(data_dir), "--csv", str(csv_path), "--min-kept", "150", "--expected-bytes", "0"]
    subprocess.run([sys.executable, "-I", str(HERE / "build_samples.py"), *common_args], check=True)
    subprocess.run([sys.executable, "-I", str(HERE / "verify_samples.py"), *common_args], check=True)

    index = [json.loads(l) for l in (data_dir / "index" / C.DATASET_ID / "samples.jsonl").read_text().splitlines()]
    prim = [r for r in index if r["series_id"] == C.PRIMARY_SERIES]
    assert [r["superframe"] for r in prim] == sorted(expect), "kept superframe set"
    for r in prim:
        assert [int(a, 16) for a in r["anchors"]] == expect[r["superframe"]]
    stats = json.loads((data_dir / "filtered" / C.DATASET_ID / "ingest_stats.json").read_text())
    assert stats["drop_phy_deviation"] == 1 and stats["drop_bad_cir"] == 1 and stats["drop_constant_cir"] == 1, stats
    assert stats["drop_sf_single_anchor"] == 5 and stats["drop_sf_duplicate_anchor"] == 1, stats

    # Tamper test: verify must reject a modified sample.
    victim = data_dir / prim[3]["sample_path"]
    raw = bytearray(victim.read_bytes())
    raw[10] ^= 1
    victim.write_bytes(bytes(raw))
    bad = subprocess.run([sys.executable, "-I", str(HERE / "verify_samples.py"), *common_args],
                         capture_output=True, text=True)
    assert bad.returncode != 0 and "payload mismatch" in (bad.stdout + bad.stderr), bad.stderr
    print("selftest ok", len(prim), "superframes")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
