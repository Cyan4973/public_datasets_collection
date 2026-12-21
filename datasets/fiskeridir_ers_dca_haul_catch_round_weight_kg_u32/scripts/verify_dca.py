#!/usr/bin/env python3
"""Independent verifier for the ERS DCA Rundvekt uint32 samples.

Re-derives every sample with a different code path from the builder
(single pass with csv.DictReader, lineage resolution after the scan),
then checks bytes, index rows, manifest totals and degeneracy.
Same missing-value policy as build: empty Rundvekt skipped, superseded
message versions dropped, any non-integer Rundvekt is fatal.
"""
from __future__ import annotations

import argparse
import collections
import csv
import hashlib
import io
import json
import re
import sys
import tomllib
import zipfile
from array import array
from pathlib import Path

DATASET_ID = "fiskeridir_ers_dca_haul_catch_round_weight_kg_u32"
SERIES_ID = "ers_dca_catch_round_weight_kg_u32"
DIGITS = re.compile(r"\A[0-9]+\Z")


def derive(zip_file: Path, member: str, year: int) -> array:
    rows = []  # (lineage, version, mid, rundvekt-or-None) in published order
    with zipfile.ZipFile(zip_file) as zf:
        with zf.open(member) as raw:
            rdr = csv.DictReader(io.TextIOWrapper(raw, encoding="utf-8-sig", newline=""), delimiter=";")
            for rec in rdr:
                if None in rec or rec["Meldingstype (kode)"] != "DCA":
                    raise SystemExit(f"{year}: malformed or non-DCA row")
                lineage = (rec["Radiokallesignal (ERS)"], rec["Meldingsår"], rec["Meldingsnummer"])
                w = rec["Rundvekt"]
                if w != "" and not DIGITS.match(w):
                    # fatal only if it would be kept; resolved below
                    w = "BAD:" + w
                rows.append((lineage, int(rec["Meldingsversjon"]), int(rec["Melding ID"]), w))
    final = {}
    for lineage, ver, mid, _ in rows:
        cur = final.get(lineage)
        if cur is None or (ver, mid) > cur:
            final[lineage] = (ver, mid)
    out = array("I")
    for lineage, ver, mid, w in rows:
        if final[lineage][1] != mid or w == "":
            continue
        if w.startswith("BAD:"):
            raise SystemExit(f"{year}: non-integer Rundvekt {w[4:]!r} in kept row (Melding ID {mid})")
        v = int(w)
        if v > 0xFFFFFFFF:
            raise SystemExit(f"{year}: value {v} exceeds uint32")
        out.append(v)
    return out


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--recipe-dir", required=True)
    ap.add_argument("--data-root", required=True)
    args = ap.parse_args()
    recipe_dir = Path(args.recipe_dir)
    data_root = Path(args.data_root)
    download_dir = data_root / "downloads" / DATASET_ID
    index_path = data_root / "index" / DATASET_ID / "samples.jsonl"
    manifest = tomllib.loads((recipe_dir / "manifest.toml").read_text(encoding="utf-8"))

    with open(recipe_dir / "years.tsv", encoding="utf-8", newline="") as fh:
        years = list(csv.DictReader(fh, delimiter="\t"))
    index = [json.loads(line) for line in index_path.read_text(encoding="utf-8").splitlines() if line.strip()]
    if len(index) != len(years) or len(index) != 15:
        raise SystemExit(f"index has {len(index)} rows, expected 15")
    by_path = {row["sample_path"]: row for row in index}
    expected_files = set()

    total_values = 0
    total_bytes = 0
    global_counts: collections.Counter = collections.Counter()
    sample_sizes = []
    for rec in years:
        year = int(rec["year"])
        rel = f"samples/{DATASET_ID}/{SERIES_ID}/ers_dca_{year}_rundvekt_kg_u32.bin"
        expected_files.add(rel)
        row = by_path.get(rel)
        if row is None:
            raise SystemExit(f"index lacks {rel}")
        want = derive(download_dir / f"elektronisk-rapportering-ers-{year}.zip", rec["dca_member"], year)
        if sys.byteorder != "little":
            want.byteswap()
        want_bytes = want.tobytes()
        got_bytes = (data_root / rel).read_bytes()
        if got_bytes != want_bytes:
            raise SystemExit(f"{year}: sample bytes differ from independent re-derivation")
        n = len(want)
        checks = {
            "dataset_id": DATASET_ID, "series_id": SERIES_ID, "numeric_kind": "uint",
            "bit_width": 32, "endianness": "little", "element_size_bytes": 4,
            "sample_size_bytes": 4 * n, "value_count": n, "min": min(want), "max": max(want),
            "sha256": hashlib.sha256(want_bytes).hexdigest(),
        }
        for k, v in checks.items():
            if row.get(k) != v:
                raise SystemExit(f"{year}: index field {k}={row.get(k)!r} expected {v!r}")
        counts = collections.Counter(want)
        mode_val, mode_n = counts.most_common(1)[0]
        if len(counts) < 100:
            raise SystemExit(f"{year}: degenerate, only {len(counts)} distinct values")
        if mode_n / n >= 0.8:
            raise SystemExit(f"{year}: degenerate, value {mode_val} is {mode_n / n:.1%} of sample")
        if n < 1000:
            raise SystemExit(f"{year}: only {n} values")
        global_counts.update(counts)
        total_values += n
        total_bytes += 4 * n
        sample_sizes.append(n)
        mult100 = sum(c for v, c in counts.items() if v and v % 100 == 0) / n
        print(f"verified year={year} values={n} distinct={len(counts)} min={min(want)} max={max(want)} "
              f"mode={mode_val}({mode_n / n:.2%}) mult100={mult100:.1%} >65535={sum(1 for v in want if v > 65535)}")
        sys.stdout.flush()

    on_disk = {str(p.relative_to(data_root)) for p in (data_root / "samples" / DATASET_ID).rglob("*") if p.is_file()}
    if on_disk != expected_files:
        raise SystemExit(f"unexpected sample files: {sorted(on_disk ^ expected_files)[:5]}")
    if max(global_counts) <= 0xFFFF:
        raise SystemExit("hollow uint32: no value exceeds 16 bits")

    series = [s for s in manifest["series"] if s["id"] == SERIES_ID]
    if len(series) != 1:
        raise SystemExit("manifest must declare exactly one series with the expected id")
    s = series[0]
    if s["sample_count"] != len(index) or s["total_size_bytes"] != total_bytes:
        raise SystemExit(f"manifest totals sample_count={s['sample_count']} total_size_bytes={s['total_size_bytes']} "
                         f"!= realized {len(index)} / {total_bytes}")
    sample_sizes.sort()
    print(f"verify_summary samples={len(index)} values={total_values} bytes={total_bytes} "
          f"median_sample_values={sample_sizes[len(sample_sizes) // 2]} distinct_global={len(global_counts)}")
    print("verify=ok")


if __name__ == "__main__":
    main()
