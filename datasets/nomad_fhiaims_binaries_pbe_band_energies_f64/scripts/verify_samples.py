#!/usr/bin/env python3
"""Independent verifier for nomad_fhiaims_binaries_pbe_band_energies_f64.

Re-derives every sample from the downloaded archive JSON with its own parsing
code (it does not import the builder), then checks the sample bytes, index rows,
manifest totals, and degeneracy rules.
"""
from __future__ import annotations

import hashlib
import json
import math
import struct
import sys
import tomllib
from array import array
from pathlib import Path

DATASET_ID = "nomad_fhiaims_binaries_pbe_band_energies_f64"
SERIES_ID = "fhiaims_band_energies_f64"
EXPECTED_ENTRIES = 80
EV = 1.602176634e-19


def fail(msg: str) -> None:
    raise SystemExit(f"VERIFY FAIL: {msg}")


def rederive(path: Path, row: dict) -> list[float]:
    doc = json.loads(path.read_bytes())
    data = doc["data"]
    arch = data["archive"]
    if data["entry_id"] != row["entry_id"] or arch["metadata"]["mainfile"] != row["mainfile"]:
        fail(f"{path.name}: identity mismatch")
    if arch["metadata"]["license"] != "CC BY 4.0":
        fail(f"{path.name}: license {arch['metadata']['license']!r}")
    (run,) = arch["run"]
    if run["program"]["name"] != "FHI-aims" or run["program"]["version"] != "071914":
        fail(f"{path.name}: program mismatch")
    holders = [c for c in run["calculation"] if c.get("band_structure_electronic")]
    if len(holders) != 1 or holders[0] is not run["calculation"][-1]:
        fail(f"{path.name}: band structure not unique in last calculation")
    (bs,) = holders[0]["band_structure_electronic"]
    out: list[float] = []
    for seg in bs["segment"]:
        for spin in seg["energies"]:
            for kpt in spin:
                out.extend(float(v) for v in kpt)
    return out


def main() -> int:
    repo_recipe = Path(sys.argv[1])
    data_root = Path(sys.argv[2]).resolve()
    archives = data_root / "downloads" / DATASET_ID / "archives"
    index_path = data_root / "index" / DATASET_ID / "samples.jsonl"
    manifest = tomllib.loads((repo_recipe / "manifest.toml").read_text())

    lines = (repo_recipe / "entries.tsv").read_text().splitlines()
    header = lines[0].split("\t")
    entries = [dict(zip(header, ln.split("\t"))) for ln in lines[1:] if ln.strip()]
    if len(entries) != EXPECTED_ENTRIES:
        fail(f"entries.tsv has {len(entries)} rows")
    if len({e["entry_id"] for e in entries}) != len(entries) or len({e["formula"] for e in entries}) != len(entries):
        fail("duplicate entry_id or formula in entries.tsv")

    rows = [json.loads(ln) for ln in index_path.read_text().splitlines() if ln.strip()]
    if len(rows) != len(entries):
        fail(f"index rows {len(rows)} != entries {len(entries)}")
    by_entry = {r["entry_id"]: r for r in rows}
    hashes = set()
    total_bytes = total_values = 0
    counts = []
    for e in entries:
        r = by_entry.get(e["entry_id"])
        if r is None:
            fail(f"missing index row for {e['entry_id']}")
        for k, v in (("dataset_id", DATASET_ID), ("series_id", SERIES_ID), ("numeric_kind", "float"), ("bit_width", 64),
                     ("endianness", "little"), ("element_size_bytes", 8), ("float_format", "ieee754")):
            if r.get(k) != v:
                fail(f"{e['entry_id']}: index {k}={r.get(k)!r}")
        values = rederive(archives / f"{e['entry_id']}.json", e)
        n = len(values)
        if n < 1000:
            fail(f"{e['entry_id']}: only {n} values")
        if any(not math.isfinite(v) for v in values):
            fail(f"{e['entry_id']}: non-finite value")
        if e.get("value_count") and int(e["value_count"]) != n:
            fail(f"{e['entry_id']}: pinned value_count {e['value_count']} != {n}")
        sample = data_root / r["sample_path"]
        raw = sample.read_bytes()
        if len(raw) != 8 * n or r["sample_size_bytes"] != len(raw) or r["value_count"] != n:
            fail(f"{e['entry_id']}: size mismatch")
        arr = array("d")
        arr.frombytes(raw)
        if sys.byteorder != "little":
            arr.byteswap()
        if list(arr) != values:
            fail(f"{e['entry_id']}: sample bytes differ from re-derived values")
        if raw[:8] != struct.pack("<d", values[0]):
            fail(f"{e['entry_id']}: byte order")
        digest = hashlib.sha256(raw).hexdigest()
        if r.get("sha256") != digest or (e.get("sample_sha256") and e["sample_sha256"] != digest):
            fail(f"{e['entry_id']}: sha256 mismatch")
        if digest in hashes:
            fail(f"{e['entry_id']}: duplicate sample payload")
        hashes.add(digest)
        # Degeneracy and physical-shape checks.
        freq: dict[float, int] = {}
        for v in values:
            freq[v] = freq.get(v, 0) + 1
        if len(freq) < 100:
            fail(f"{e['entry_id']}: only {len(freq)} distinct values")
        if max(freq.values()) / n > 0.5:
            fail(f"{e['entry_id']}: dominant value fraction too high")
        zeros = sum(1 for v in values if abs(v) < 1e-30)
        if zeros / n > 0.01:
            fail(f"{e['entry_id']}: {zeros} zero/near-zero values (padding?)")
        lo, hi = min(values), max(values)
        if not (-1e6 * EV <= lo < -1.0 * EV and -50 * EV < hi <= 1e3 * EV):
            fail(f"{e['entry_id']}: range {lo / EV:.3f}..{hi / EV:.3f} eV not band-structure-like in J")
        if r["min"] != lo or r["max"] != hi:
            fail(f"{e['entry_id']}: index min/max mismatch")
        nb = r["n_bands"]
        if n % nb:
            fail(f"{e['entry_id']}: value count not a multiple of n_bands")
        for i in range(0, n, nb):
            kv = values[i:i + nb]
            if any(kv[j] < kv[j - 1] for j in range(1, nb)):
                fail(f"{e['entry_id']}: bands not ascending at offset {i}")
        if sum(s[0] * s[1] * s[2] for s in r["segment_shapes"]) != n:
            fail(f"{e['entry_id']}: segment shapes do not cover the sample")
        total_bytes += len(raw)
        total_values += n
        counts.append(n)

    on_disk = sorted((data_root / "samples" / DATASET_ID / SERIES_ID).glob("*.bin"))
    if len(on_disk) != len(entries):
        fail(f"{len(on_disk)} sample files on disk, expected {len(entries)}")
    (series,) = [s for s in manifest["series"] if s["id"] == SERIES_ID]
    if series["sample_count"] != len(entries) or series["total_size_bytes"] != total_bytes:
        fail(f"manifest sample_count/total_size_bytes {series['sample_count']}/{series['total_size_bytes']} != {len(entries)}/{total_bytes}")
    counts.sort()
    median = counts[len(counts) // 2]
    if total_values < 10000 or median < 1000:
        fail("below acceptance floor")
    print(f"verify ok samples={len(entries)} values={total_values} bytes={total_bytes} median_values={median} min_values={counts[0]} max_values={counts[-1]}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
