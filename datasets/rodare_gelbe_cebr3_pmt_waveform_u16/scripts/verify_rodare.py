#!/usr/bin/env python3
"""Independent verifier for rodare_gelbe_cebr3_pmt_waveform_u16.

Re-derives every sample with a separate decode path (stdlib `tarfile` in
streaming 'r|gz' mode over the truncated prefix, instead of the builder's
hand-written zlib + header walk), then checks the written sample bytes, the
index rows, the manifest counts, and degeneracy rules.
"""
from __future__ import annotations

import argparse
import array
import hashlib
import json
import sys
import tarfile
import tomllib
from collections import Counter
from pathlib import Path

DATASET_ID = "rodare_gelbe_cebr3_pmt_waveform_u16"
SERIES_ID = "cebr3_pmt_anode_adc14_u16"
PREFIX_BYTES = 6291456
CHA_SIZE = 17179869184
SKIP_WORDS = 32
VALUES = 1600 * 2500
MARKER = [0xBEEF, 0xDEAD, 0xBEEF, 0xDEAD, 0xBEEF, 0xDEAD, 0xBEEF, 0xDEAD] + [0xAFFE] * 8
REQUIRED_FIELDS = ("dataset_id", "series_id", "sample_path", "numeric_kind", "bit_width", "endianness",
                   "element_size_bytes", "sample_size_bytes", "value_count")


def fail(msg: str) -> None:
    print(f"VERIFY FAIL: {msg}")
    sys.exit(1)


def rederive(prefix: Path, run: str) -> bytes:
    with open(prefix, "rb") as fh, tarfile.open(fileobj=fh, mode="r|gz") as tf:
        seen = []
        for m in tf:
            seen.append(m.name)
            if m.name == f"./{run}/chA.bin":
                if m.size != CHA_SIZE or not m.isfile():
                    fail(f"{run}: chA.bin size {m.size}")
                if seen[0] != f"./{run}" and seen[0] != f"./{run}/":
                    fail(f"{run}: first member {seen[0]!r}")
                f = tf.extractfile(m)
                data = f.read((SKIP_WORDS + VALUES) * 2)
                break
        else:
            fail(f"{run}: chA.bin not reached; members {seen}")
    if len(data) != (SKIP_WORDS + VALUES) * 2:
        fail(f"{run}: short chA.bin read {len(data)}")
    w = array.array("H")
    w.frombytes(data)
    if sys.byteorder != "little":
        w.byteswap()
    if list(w[:16]) != MARKER or any(w[16:28]):
        fail(f"{run}: preamble mismatch {list(w[:32])}")
    out = array.array("H", [0]) * VALUES
    for i in range(VALUES):
        v = w[SKIP_WORDS + i]
        if v >> 15:
            fail(f"{run}: bit 15 set at word {SKIP_WORDS + i}")
        out[i] = v & 0x3FFF
    if sys.byteorder != "little":
        out.byteswap()
    return out.tobytes()


def stats(raw: bytes) -> dict:
    a = array.array("H")
    a.frombytes(raw)
    if sys.byteorder != "little":
        a.byteswap()
    c = Counter(a)
    s = sorted(a)
    med = s[len(s) // 2 - (1 if len(s) % 2 == 0 else 0)]
    pulses, up = 0, False
    for v in a:
        if not up and v > med + 300:
            pulses, up = pulses + 1, True
        elif up and v < med + 150:
            up = False
    return {"min": s[0], "max": s[-1], "median": med, "distinct": len(c),
            "mode_fraction": c.most_common(1)[0][1] / len(a), "pulses": pulses}


def main() -> int:
    ap = argparse.ArgumentParser()
    for k in ("manifest", "runs", "downloads", "index", "data-root"):
        ap.add_argument("--" + k, required=True)
    a = ap.parse_args()
    data_root = Path(a.data_root)
    man = tomllib.loads(Path(a.manifest).read_text())
    if man.get("dataset_id") != DATASET_ID:
        fail("manifest dataset_id")
    series = {s["id"]: s for s in man["series"]}
    if set(series) != {SERIES_ID}:
        fail(f"unexpected series {sorted(series)}")
    ms = series[SERIES_ID]
    runs = [l.split("\t") for l in Path(a.runs).read_text().splitlines() if l.strip() and not l.startswith("#")]
    rows = [json.loads(l) for l in Path(a.index).read_text().splitlines() if l.strip()]
    if len(rows) != len(runs):
        fail(f"index rows {len(rows)} != pinned runs {len(runs)}")
    if ms["sample_count"] != len(rows):
        fail(f"manifest sample_count {ms['sample_count']} != {len(rows)}")
    by_run = {r.get("source_run"): r for r in rows}
    total, digests = 0, set()
    for f in runs:
        run, pin1 = f[0], f[7]
        row = by_run.get(run)
        if row is None:
            fail(f"no index row for {run}")
        for k in REQUIRED_FIELDS:
            if k not in row:
                fail(f"{run}: index missing {k}")
        if (row["dataset_id"], row["series_id"], row["numeric_kind"], row["bit_width"], row["endianness"],
                row["element_size_bytes"], row["value_count"], row["sample_size_bytes"]) != (
                DATASET_ID, SERIES_ID, "uint", 16, "little", 2, VALUES, VALUES * 2):
            fail(f"{run}: index fields {row}")
        prefix = Path(a.downloads) / "prefixes" / f"{run}.tar.gz.prefix"
        blob = prefix.read_bytes()
        if len(blob) != PREFIX_BYTES or hashlib.sha256(blob[:1048576]).hexdigest() != pin1:
            fail(f"{run}: prefix length/pin mismatch")
        if row.get("source_prefix_sha256") != hashlib.sha256(blob).hexdigest():
            fail(f"{run}: index source_prefix_sha256 mismatch")
        sample = data_root / row["sample_path"]
        got = sample.read_bytes()
        if len(got) != VALUES * 2:
            fail(f"{run}: sample size {len(got)}")
        want = rederive(prefix, run)
        if got != want:
            fail(f"{run}: sample bytes differ from independent re-derivation")
        st = stats(got)
        if st["max"] > 0x3FFF:
            fail(f"{run}: value above 14-bit range")
        if st["mode_fraction"] > 0.90:
            fail(f"{run}: dominated by one value ({st['mode_fraction']:.3f})")
        if st["distinct"] < 100 or st["max"] - st["min"] < 300:
            fail(f"{run}: degenerate range {st}")
        if st["pulses"] < 40:
            fail(f"{run}: only {st['pulses']} pulses > median+300 (beam-off prefix?)")
        if (row.get("min"), row.get("max")) != (st["min"], st["max"]):
            fail(f"{run}: index min/max {row.get('min')}/{row.get('max')} != {st['min']}/{st['max']}")
        d = hashlib.sha256(got).hexdigest()
        if d in digests or row.get("sha256") != d:
            fail(f"{run}: duplicate sample or sha256 mismatch")
        digests.add(d)
        total += len(got)
        print(f"ok {run} median={st['median']} min={st['min']} max={st['max']} distinct={st['distinct']} "
              f"mode_frac={st['mode_fraction']:.4f} pulses={st['pulses']}")
    if ms["total_size_bytes"] != total:
        fail(f"manifest total_size_bytes {ms['total_size_bytes']} != {total}")
    if total > 1_000_000_000:
        fail("primary output above 1 GB")
    print(f"VERIFY OK samples={len(rows)} bytes={total} values={total // 2}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
