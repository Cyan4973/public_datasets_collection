#!/usr/bin/env python3
"""Independent verification of the HepMC vertex-x float64 samples.

Re-derives every sample from the local gzip prefixes with a different decode
path than the builder (gzip.GzipFile line reader, newline-terminated lines
only, prefix truncation handled via EOFError, single-space token split,
struct.pack per value), and compares byte-for-byte with the emitted samples, the index rows
and the manifest totals. Same policy as the builder: every vertex of every
complete event is kept (zeros included); the event open at the end of the
prefix is dropped. Rejects constant/degenerate samples, duplicates, implausible
zero shares, non-finite values and floor/cap violations.
"""
from __future__ import annotations

import argparse
import gzip
import hashlib
import json
import math
import struct
import sys
import tomllib
from pathlib import Path

DATASET_ID = "cern_opendata_atlas_evgen_pythia8_minbias_hepmc_vertex_x_f64"
SERIES_ID = "hepmc_vertex_x_mm_f64"
N_FILES = 100
MIN_EVENTS = 300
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
    evn = None
    for line in it:
        c = line[:1]
        if c == b"V":
            w = line.split(b" ")
            nv += 1
            np_decl += int(w[7]) + int(w[8])
            xs.append(float(w[3]))
        elif c == b"P":
            npl += 1
        elif c == b"U":
            if line != b"U GEV MM":
                raise SystemExit(f"{path}: event {evn}: units line {line!r}")
            units += 1
        elif c == b"E" or line.startswith(b"HepMC::IO_GenEvent-END_EVENT_LISTING"):
            if evn is not None:
                if nv != nv_decl or npl != np_decl or units != 1:
                    raise SystemExit(f"{path}: event {evn} vertex/particle/units mismatch "
                                     f"({nv}/{nv_decl} V, {npl}/{np_decl} P, {units} U)")
                yield evn, xs
            if c != b"E":
                return
            w = line.split(b" ")
            evn, xs, nv_decl, nv, np_decl, npl, units = int(w[1]), [], int(w[8]), 0, 0, 0, 0


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--recipe", required=True)
    ap.add_argument("--data-root", required=True)
    a = ap.parse_args()
    recipe, root = Path(a.recipe), Path(a.data_root)
    manifest = tomllib.loads((recipe / "manifest.toml").read_text(encoding="utf-8"))
    series = [s for s in manifest["series"] if s["id"] == SERIES_ID]
    if len(series) != 1 or series[0].get("role") != "primary" or series[0].get("bit_width") != 64 \
            or series[0].get("numeric_kind") != "float":
        raise SystemExit("manifest series definition mismatch")
    if len([s for s in manifest["series"] if s.get("role", "primary") == "primary"]) != 1:
        raise SystemExit("exactly one primary series expected")
    rows = [json.loads(l) for l in (root / "index" / DATASET_ID / "samples.jsonl").read_text(encoding="utf-8").splitlines() if l.strip()]
    sample_dir = root / "samples" / DATASET_ID / SERIES_ID
    on_disk = sorted(p.name for p in sample_dir.glob("*.bin"))
    if len(on_disk) != len(rows):
        raise SystemExit(f"{len(on_disk)} sample files on disk but {len(rows)} index rows")

    selection = []
    for line in (recipe / "selection.tsv").read_text(encoding="utf-8").splitlines():
        if line.strip() and not line.startswith("#"):
            name, _size, _etag, _sha = line.split("\t")
            if not name.startswith("HEPMC.50010106._") or not name.endswith(".gz.1"):
                raise SystemExit(f"selection.tsv: unexpected file {name}")
            selection.append(name)
    if len(selection) != N_FILES or len(set(selection)) != N_FILES or len(rows) != N_FILES:
        raise SystemExit(f"expected {N_FILES} distinct pinned files and samples")

    hashes = set()
    total = 0
    g_vals = g_zero = g_pos = g_neg = 0
    events_total = 0
    for i, name in enumerate(selection):
        src = root / "downloads" / DATASET_ID / f"{name}.prefix.gz"
        part = name.split("._")[1].split(".")[0]
        xs: list[float] = []
        n_ev = 0
        seen = set()
        for evn, ex in events(src):
            if evn in seen:
                raise SystemExit(f"{name}: duplicate event {evn}")
            seen.add(evn)
            xs.extend(ex)
            n_ev += 1
        if n_ev < MIN_EVENTS:
            raise SystemExit(f"{name}: only {n_ev} complete events re-derived")
        if not all(math.isfinite(x) for x in xs):
            raise SystemExit(f"{name}: non-finite vertex x")
        expect = b"".join(struct.pack("<d", x) for x in xs)
        row = rows[i]
        fname = f"hepmc50010106_f{part}.bin"
        if row.get("sample_path") != f"samples/{DATASET_ID}/{SERIES_ID}/{fname}":
            raise SystemExit(f"index row {i}: sample_path {row.get('sample_path')!r} != expected {fname}")
        missing = INDEX_KEYS - row.keys()
        if missing:
            raise SystemExit(f"index row {i}: missing keys {sorted(missing)}")
        if (row["dataset_id"], row["series_id"], row["numeric_kind"], row["bit_width"], row["endianness"],
                row["element_size_bytes"]) != (DATASET_ID, SERIES_ID, "float", 64, "little", 8):
            raise SystemExit(f"index row {i}: type fields mismatch")
        got = (root / row["sample_path"]).read_bytes()
        if got != expect:
            raise SystemExit(f"{fname}: sample bytes differ from independent re-derivation")
        if row["value_count"] != len(xs) or row["sample_size_bytes"] != len(expect):
            raise SystemExit(f"{fname}: index size fields mismatch")
        if row.get("sha256") != hashlib.sha256(expect).hexdigest():
            raise SystemExit(f"{fname}: sha256 mismatch")
        if row.get("min_value") != min(xs) or row.get("max_value") != max(xs):
            raise SystemExit(f"{fname}: min/max mismatch")
        if row.get("complete_events") != n_ev:
            raise SystemExit(f"{fname}: complete_events mismatch")
        zero = sum(1 for x in xs if x == 0.0)
        pos = sum(1 for x in xs if x > 0.0)
        neg = sum(1 for x in xs if x < 0.0)
        distinct = len(set(xs))
        zf = zero / len(xs)
        if not (0.5 <= zf <= 0.95) or pos < 100 or neg < 100 or distinct < 1000:
            raise SystemExit(f"{fname}: degenerate sample (zero share {zf:.3f}, +{pos}/-{neg}, {distinct} distinct)")
        if max(abs(x) for x in xs) > 1.0e5:
            raise SystemExit(f"{fname}: |x| above 100 m, implausible for a generator vertex")
        if row["sha256"] in hashes:
            raise SystemExit(f"{fname}: duplicate sample content")
        hashes.add(row["sha256"])
        total += len(expect)
        g_vals += len(xs)
        g_zero += zero
        g_pos += pos
        g_neg += neg
        events_total += n_ev

    s = series[0]
    if s["sample_count"] != len(rows) or s["total_size_bytes"] != total:
        raise SystemExit(f"manifest totals {s['sample_count']}/{s['total_size_bytes']} != realized {len(rows)}/{total}")
    sizes = sorted(r["value_count"] for r in rows)
    median = sizes[len(sizes) // 2]
    if median < 1000 or total < 100_000:
        raise SystemExit(f"floor violated: median {median}, total {total}")
    if total > 1_000_000_000:
        raise SystemExit("primary output over the 1 GB cap")
    # x is symmetric about the beam axis: the signed non-zero halves must balance
    if not 0.45 <= g_pos / (g_pos + g_neg) <= 0.55:
        raise SystemExit(f"x sign asymmetry: +{g_pos} / -{g_neg}")
    print(f"verify=ok samples={len(rows)} events={events_total} total_bytes={total} values={g_vals} "
          f"median_values={median} min_values={sizes[0]} max_values={sizes[-1]} "
          f"zero_share={g_zero / g_vals:.4f} positive={g_pos} negative={g_neg}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
