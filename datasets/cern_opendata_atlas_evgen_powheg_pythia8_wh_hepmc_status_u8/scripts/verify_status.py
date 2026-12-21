#!/usr/bin/env python3
"""Independent verification of the HepMC particle-status uint8 samples.

Re-derives every event from the local gzip prefixes with a different decode
path than the builder (gzip.GzipFile line reader, newline-terminated lines
only, prefix truncation handled via EOFError), and compares byte-for-byte with
the emitted samples, the index rows and the manifest totals. Rejects unknown
codes, constant/degenerate samples, duplicate samples, and floor violations.
"""
from __future__ import annotations

import argparse
import collections
import gzip
import hashlib
import json
import sys
import tomllib
from pathlib import Path

DATASET_ID = "cern_opendata_atlas_evgen_powheg_pythia8_wh_hepmc_status_u8"
SERIES_ID = "hepmc_particle_status_u8"
KNOWN = {1, 2, 4} | {t * 10 + u for t in range(1, 10) for u in range(1, 10)}
INDEX_KEYS = {"dataset_id", "series_id", "sample_path", "numeric_kind", "bit_width", "endianness",
              "element_size_bytes", "sample_size_bytes", "value_count"}


def complete_lines(path: Path):
    with gzip.open(path, "rb") as fh:
        while True:
            try:
                line = fh.readline()
            except EOFError:  # byte-range prefix ends inside the deflate stream
                return
            if not line:
                return
            if not line.endswith(b"\n"):
                return  # truncated last line: never used
            yield line[:-1]


def events(path: Path):
    it = complete_lines(path)
    if next(it, b"") != b"HepMC::Version 3.03.01" or next(it, b"") != b"HepMC::IO_GenEvent-START_EVENT_LISTING":
        raise SystemExit(f"{path}: unexpected HepMC header")
    evn, codes, nv_decl, nv, np_decl = None, None, 0, 0, 0
    for line in it:
        c = line[:1]
        if c == b"P":
            codes.append(int(line.split(b" ", 9)[8]))
        elif c == b"V":
            w = line.split(b" ")
            nv += 1
            np_decl += int(w[7]) + int(w[8])
        elif c == b"E" or line.startswith(b"HepMC::IO_GenEvent-END_EVENT_LISTING"):
            if evn is not None:
                if nv != nv_decl or len(codes) != np_decl:
                    raise SystemExit(f"{path}: event {evn} vertex/particle count mismatch")
                yield evn, codes
            if c != b"E":
                return
            w = line.split(b" ")
            evn, codes, nv_decl, nv, np_decl = int(w[1]), [], int(w[8]), 0, 0


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--recipe", required=True)
    ap.add_argument("--data-root", required=True)
    a = ap.parse_args()
    recipe, root = Path(a.recipe), Path(a.data_root)
    manifest = tomllib.loads((recipe / "manifest.toml").read_text(encoding="utf-8"))
    series = [s for s in manifest["series"] if s["id"] == SERIES_ID]
    if len(series) != 1 or series[0].get("role") != "primary" or series[0].get("bit_width") != 8:
        raise SystemExit("manifest series definition mismatch")
    rows = [json.loads(l) for l in (root / "index" / DATASET_ID / "samples.jsonl").read_text(encoding="utf-8").splitlines() if l.strip()]
    sample_dir = root / "samples" / DATASET_ID / SERIES_ID
    on_disk = sorted(p.name for p in sample_dir.glob("*.bin"))
    if len(on_disk) != len(rows):
        raise SystemExit(f"{len(on_disk)} sample files on disk but {len(rows)} index rows")

    selection = []
    for line in (recipe / "selection.tsv").read_text(encoding="utf-8").splitlines():
        if line.strip() and not line.startswith("#"):
            dsid, name, _size, _etag = line.split("\t")
            selection.append((dsid, name))
    if len(selection) != 25 or {d for d, _ in selection} != {"346639", "346640"}:
        raise SystemExit("selection.tsv must pin exactly the 25 files of DSIDs 346639/346640")

    i = 0
    hist = collections.Counter()
    hashes = set()
    total = 0
    per_dsid = collections.Counter()
    for dsid, name in selection:
        src = root / "downloads" / DATASET_ID / f"{name}.prefix.gz"
        part = name.split("._")[1].split(".")[0]
        n_file = 0
        for evn, codes in events(src):
            if i >= len(rows):
                raise SystemExit("re-derived more events than indexed")
            row = rows[i]
            fname = f"dsid{dsid}_f{part}_e{evn}.bin"
            if row.get("sample_path") != f"samples/{DATASET_ID}/{SERIES_ID}/{fname}":
                raise SystemExit(f"index row {i}: sample_path {row.get('sample_path')!r} != expected {fname}")
            missing = INDEX_KEYS - row.keys()
            if missing:
                raise SystemExit(f"index row {i}: missing keys {sorted(missing)}")
            if (row["dataset_id"], row["series_id"], row["numeric_kind"], row["bit_width"], row["endianness"], row["element_size_bytes"]) != (
                    DATASET_ID, SERIES_ID, "uint", 8, "little", 1):
                raise SystemExit(f"index row {i}: type fields mismatch")
            bad = set(codes) - KNOWN
            if bad:
                raise SystemExit(f"{name} event {evn}: status codes outside the Pythia8 set: {sorted(bad)}")
            expect = bytes(codes)
            got = (root / row["sample_path"]).read_bytes()
            if got != expect:
                raise SystemExit(f"{fname}: sample bytes differ from independent re-derivation")
            if row["value_count"] != len(expect) or row["sample_size_bytes"] != len(expect):
                raise SystemExit(f"{fname}: index size fields mismatch")
            if row.get("sha256") != hashlib.sha256(expect).hexdigest():
                raise SystemExit(f"{fname}: sha256 mismatch")
            if row.get("min_value") != min(codes) or row.get("max_value") != max(codes):
                raise SystemExit(f"{fname}: min/max mismatch")
            if len(set(codes)) < 8 or len(codes) < 100:
                raise SystemExit(f"{fname}: degenerate event record ({len(codes)} values, {len(set(codes))} distinct)")
            h = row["sha256"]
            if h in hashes:
                raise SystemExit(f"{fname}: duplicate sample content")
            hashes.add(h)
            hist.update(codes)
            total += len(expect)
            per_dsid[dsid] += 1
            n_file += 1
            i += 1
        if n_file < 200:
            raise SystemExit(f"{name}: only {n_file} complete events re-derived")
    if i != len(rows):
        raise SystemExit(f"index has {len(rows)} rows, re-derived {i}")

    s = series[0]
    if s["sample_count"] != len(rows) or s["total_size_bytes"] != total:
        raise SystemExit(f"manifest totals {s['sample_count']}/{s['total_size_bytes']} != realized {len(rows)}/{total}")
    sizes = sorted(r["value_count"] for r in rows)
    median = sizes[len(sizes) // 2]
    if median < 1000 or total < 100_000:
        raise SystemExit(f"floor violated: median {median}, total {total}")
    if total > 1_000_000_000:
        raise SystemExit("primary output over the 1 GB cap")
    if len(hist) < 15 or hist.most_common(1)[0][1] / total > 0.5:
        raise SystemExit(f"degenerate global status distribution: {dict(hist)}")
    for required in (1, 2, 4, 21, 22, 23, 51, 52, 62, 71):
        if hist[required] == 0:
            raise SystemExit(f"expected Pythia8 step code {required} never seen")
    print(f"verify=ok samples={len(rows)} per_dsid={dict(per_dsid)} total_bytes={total} median_values={median} "
          f"min_values={sizes[0]} max_values={sizes[-1]} distinct_codes={len(hist)}")
    print("status_histogram=" + json.dumps({str(k): v for k, v in sorted(hist.items())}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
