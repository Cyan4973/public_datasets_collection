#!/usr/bin/env python3
"""Semantic checks on the LTMM 1.0.0 downloads.

- SHA256SUMS.txt has the pinned line count and lists every pinned header and
  .dat hash exactly.
- All 71 top-level headers parse; the gain-group selection re-derived from
  them (header line 2 = '<rec>.dat 16 5463.8346(16)/g ... v-acceleration')
  equals the pinned KEEP_RECORDS list.
- Every kept header declares 6 signals at 100 Hz, the pinned frame count,
  format 16 in one <rec>.dat for all 6 signals, and the pinned channel-0
  initial value and checksum; the .dat size is frames * 12.
- The first stored channel-0 value equals the header initial value.
Writes download_inventory.json.
"""
from __future__ import annotations

import argparse
import json
import struct
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import ltmm_pins as P  # noqa: E402


def fail(msg: str) -> None:
    print(f"download check FAILED: {msg}", file=sys.stderr)
    sys.exit(1)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--download-dir", required=True, type=Path)
    args = ap.parse_args()
    d = args.download_dir

    sums: dict[str, str] = {}
    lines = (d / "SHA256SUMS.txt").read_text().splitlines()
    if len(lines) != P.SHA256SUMS_LINES:
        fail(f"SHA256SUMS.txt has {len(lines)} lines, expected {P.SHA256SUMS_LINES}")
    for line in lines:
        h, name = line.split(None, 1)
        sums[name.strip()] = h
    for rec, size, sha in P.HEADERS:
        if sums.get(f"{rec}.hea") != sha:
            fail(f"{rec}.hea pin differs from SHA256SUMS.txt")
        p = d / "headers" / f"{rec}.hea"
        if not p.is_file() or p.stat().st_size != size:
            fail(f"{rec}.hea missing or wrong size")
    for r in P.keep_rows():
        if sums.get(f"{r['record']}.dat") != r["dat_sha256"]:
            fail(f"{r['record']}.dat pin differs from SHA256SUMS.txt")

    derived: list[str] = []
    gain_groups: dict[str, list[str]] = {}
    for rec, _, _ in P.HEADERS:
        text = (d / "headers" / f"{rec}.hea").read_text("ascii")
        hl = text.splitlines()
        f = hl[1].split()
        if len(f) < 9 or f[-1] != P.KEEP_DESCRIPTION:
            fail(f"{rec}: header line 2 is not the v-acceleration signal: {hl[1]!r}")
        gain_groups.setdefault(f[2], []).append(rec)
        if f[2] == P.KEEP_GAIN_TOKEN:
            if f[0] != f"{rec}.dat" or f[1] != "16":
                fail(f"{rec}: gain-group header points to {f[0]} format {f[1]}")
            derived.append(rec)
    pinned = [r["record"] for r in P.keep_rows()]
    if derived != pinned:
        fail(f"re-derived gain-group selection {derived} != pinned {pinned}")

    inventory = []
    for r in P.keep_rows():
        rec = r["record"]
        hl = (d / "headers" / f"{rec}.hea").read_text("ascii").splitlines()
        head = hl[0].split()
        if head != [rec, str(P.N_SIGNALS), str(P.SAMPLING_HZ), str(r["frames"])]:
            fail(f"{rec}: record line {hl[0]!r}")
        sig = [l.split() for l in hl[1:1 + P.N_SIGNALS]]
        if len(sig) != P.N_SIGNALS or any(s[0] != f"{rec}.dat" or s[1] != "16" for s in sig):
            fail(f"{rec}: signal lines are not 6 x format 16 in {rec}.dat")
        if int(sig[0][5]) != r["initial_value"] or int(sig[0][6]) != r["checksum"]:
            fail(f"{rec}: channel-0 initial value/checksum differ from pins")
        dat = d / f"{rec}.dat"
        size = dat.stat().st_size
        if size != r["frames"] * P.FRAME_BYTES or size != r["dat_bytes"]:
            fail(f"{rec}.dat size {size} != frames*12 = {r['frames'] * P.FRAME_BYTES}")
        with dat.open("rb") as fh:
            first = struct.unpack("<h", fh.read(2))[0]
        if first != r["initial_value"]:
            fail(f"{rec}: first channel-0 value {first} != header initial value {r['initial_value']}")
        inventory.append({"record": rec, "frames": r["frames"], "dat_bytes": size,
                          "dat_sha256": r["dat_sha256"], "header_line2": hl[1]})

    out = {
        "dataset_id": "physionet_ltmm_dynaport_lower_back_v_accel_i16",
        "headers_checked": len(P.HEADERS),
        "v_acceleration_gain_groups": {k: v for k, v in sorted(gain_groups.items(), key=lambda kv: (-len(kv[1]), kv[0]))},
        "kept_gain_token": P.KEEP_GAIN_TOKEN,
        "kept_records": inventory,
        "kept_frames_total": sum(x["frames"] for x in inventory),
        "kept_dat_bytes_total": sum(x["dat_bytes"] for x in inventory),
    }
    (d / "download_inventory.json").write_text(json.dumps(out, indent=1) + "\n")
    print(f"download check ok: {len(P.HEADERS)} headers, {len(inventory)} records, "
          f"{out['kept_frames_total']} frames, {out['kept_dat_bytes_total']} dat bytes; "
          f"{len(gain_groups)} distinct v-acceleration gain tokens")
    return 0


if __name__ == "__main__":
    sys.exit(main())
