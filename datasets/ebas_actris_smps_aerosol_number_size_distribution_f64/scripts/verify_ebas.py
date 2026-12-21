#!/usr/bin/env python3
"""Independent verification of the EBAS SMPS amean float64 samples.

Re-decodes every local DAP chunk with struct (not the build's array.byteswap
path), re-assembles the [d_D][time] order, byte-compares against each sample,
cross-checks the first 10 hours against the server's ASCII rendering,
re-checks license/instrument/statistic attributes in the DAS, recomputes the
missing-value (NaN kept in place, <= 50 % per file) and 3-decimal lattice
policy, and checks index counters, hashes, manifest totals and floors.
"""
from __future__ import annotations

import hashlib
import json
import math
import re
import statistics
import struct
import sys
import tomllib
from pathlib import Path

DATASET_ID = "ebas_actris_smps_aerosol_number_size_distribution_f64"
SERIES_ID = "ebas_smps_pnsd_amean_f64"
VAR = "v_particle_number_size_distribution_amean"
CHUNK_VALUES = 1_048_576


def fail(msg: str) -> None:
    raise SystemExit(f"VERIFY FAIL: {msg}")


def load_rows(path: Path) -> list[dict]:
    cols = None
    rows = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.startswith("# "):
            cols = line[2:].split("\t")
            continue
        if not line:
            continue
        r = dict(zip(cols, line.split("\t")))
        r["D"], r["T"] = int(r["n_diameter"]), int(r["n_time"])
        rows.append(r)
    return rows


def chunk_ranges(D: int, T: int) -> list[tuple[int, int]]:
    step = max(1, CHUNK_VALUES // D)
    out, t = [], 0
    while t < T:
        out.append((t, min(T, t + step) - 1))
        t += step
    return out


def parse_chunk(payload: bytes, D: int, n: int, url_path: str) -> tuple:
    head, sep, rest = payload.partition(b"\nData:\n")
    if not sep:
        fail("chunk lacks Data separator")
    text = head.decode("ascii")
    m = re.search(r"Float64 (\w+)\[d_D = (\d+)\]\[time = (\d+)\];", text)
    if not m or m.groups() != (VAR, str(D), str(n)) or not text.rstrip().endswith(url_path + ";"):
        fail(f"chunk DDS mismatch for {url_path}")
    a, b = struct.unpack(">II", rest[:8])
    if a != b or a != D * n or len(rest) != 8 + 8 * a:
        fail(f"chunk length words mismatch for {url_path}")
    return struct.unpack(f">{a}d", rest[8:])


def ndec(v: float) -> int:
    s = repr(v)
    if "e" in s:
        m, e = s.split("e")
        f = len(m.partition(".")[2]) if m.partition(".")[2] != "0" else 0
        return max(0, f - int(e))
    frac = s.partition(".")[2]
    return 0 if frac in ("", "0") else len(frac)


def main() -> int:
    recipe = Path(sys.argv[1])
    root = Path(sys.argv[2])
    manifest = tomllib.loads((recipe / "manifest.toml").read_text(encoding="utf-8"))
    rows = load_rows(recipe / "files.tsv")
    index_path = root / "index" / DATASET_ID / "samples.jsonl"
    index = [json.loads(l) for l in index_path.read_text(encoding="utf-8").splitlines() if l.strip()]
    if len(index) != len(rows):
        fail(f"index has {len(index)} rows, files.tsv pins {len(rows)}")
    by_doi = {r["doi"]: r for r in rows}
    seen = set()
    sizes = []
    total_bytes = 0
    for rec in index:
        doi = rec["doi"].split("/")[1]
        if doi in seen or doi not in by_doi:
            fail(f"unexpected or duplicate DOI {doi}")
        seen.add(doi)
        r = by_doi[doi]
        D, T = r["D"], r["T"]
        for k, want in (("dataset_id", DATASET_ID), ("series_id", SERIES_ID), ("numeric_kind", "float"),
                        ("bit_width", 64), ("endianness", "little"), ("element_size_bytes", 8),
                        ("float_format", "ieee754"), ("value_count", D * T),
                        ("sample_size_bytes", 8 * D * T), ("station", r["station"])):
            if rec.get(k) != want:
                fail(f"{doi}: index {k}={rec.get(k)!r} expected {want!r}")
        sample = root / rec["sample_path"]
        raw = sample.read_bytes()
        if len(raw) != 8 * D * T:
            fail(f"{doi}: sample size {len(raw)} != {8 * D * T}")
        if hashlib.sha256(raw).hexdigest() != rec["sha256"]:
            fail(f"{doi}: sample sha256 mismatch")
        # DAS license / semantics (independent regexes)
        ddir = root / "downloads" / DATASET_ID / doi
        das = (ddir / f"{doi}.das").read_text(encoding="utf-8", errors="replace")
        vblk = das.split(f"\n    {VAR} {{", 1)[1].split("\n    }", 1)[0]
        gblk = das.split("\n    NC_GLOBAL {", 1)[1]
        for blk, needle in ((gblk, 'String license "https://creativecommons.org/licenses/by/4.0/";'),
                            (vblk, 'String ebas_data_license "https://creativecommons.org/licenses/by/4.0/";'),
                            (vblk, 'String ebas_instrument_type "smps";'),
                            (vblk, 'String ebas_statistics "arithmetic mean";'),
                            (vblk, 'String ebas_data_level "2";'),
                            (vblk, 'String units "1/cm3";'),
                            (gblk, 'String ebas_resolution_code "1h";')):
            if needle not in blk:
                fail(f"{doi}: DAS lacks {needle}")
        # re-decode chunks and byte-compare
        for t0, t1 in chunk_ranges(D, T):
            n = t1 - t0 + 1
            vals = parse_chunk((ddir / f"{doi}.amean.t{t0:06d}-{t1:06d}.dods").read_bytes(), D, n, r["url_path"])
            for d in range(D):
                want = struct.pack(f"<{n}d", *vals[d * n:(d + 1) * n])
                off = (d * T + t0) * 8
                if raw[off:off + 8 * n] != want:
                    fail(f"{doi}: sample bytes differ from DAP chunk t={t0} d={d}")
        values = struct.unpack(f"<{D * T}d", raw)
        # ASCII cross-check of the first <= 10 hours of every diameter bin
        asc = (ddir / f"{doi}.amean.head.ascii").read_text(encoding="ascii")
        nh = min(T, 10)
        lines = [l for l in asc.splitlines() if re.match(r"^\[\d+\], ", l)]
        if len(lines) != D:
            fail(f"{doi}: ASCII rendering has {len(lines)} rows, expected {D}")
        for l in lines:
            idx_s, _, rest = l.partition("], ")
            d = int(idx_s[1:])
            txt = [x.strip() for x in rest.split(",")]
            if len(txt) != nh:
                fail(f"{doi}: ASCII row {d} has {len(txt)} values")
            for t, x in enumerate(txt):
                v = values[d * T + t]
                if x == "NaN":
                    if v == v:
                        fail(f"{doi}: ASCII NaN vs binary {v} at d={d} t={t}")
                elif float(x) != v:
                    fail(f"{doi}: ASCII {x} vs binary {v} at d={d} t={t}")
        # missing-value and lattice policy
        nan = sum(1 for v in values if v != v)
        finite = [v for v in values if v == v]
        if any(math.isinf(v) for v in finite):
            fail(f"{doi}: infinite value")
        if nan / len(values) > 0.5:
            fail(f"{doi}: NaN share {nan / len(values):.3f} > 0.5")
        if nan != rec["nan_count"]:
            fail(f"{doi}: NaN count {nan} != index {rec['nan_count']}")
        if len(finite) < 1000 or len(set(finite)) < 2:
            fail(f"{doi}: degenerate finite content")
        if min(finite) != rec["min"] or max(finite) != rec["max"]:
            fail(f"{doi}: min/max mismatch with index")
        nz = [v for v in finite if v != 0.0]
        decs = [ndec(v) for v in nz]
        share3 = sum(1 for k in decs if k == 3) / len(nz)
        if max(decs) != 3 or share3 < 0.8:
            fail(f"{doi}: lattice violation max_dec={max(decs)} share3={share3:.3f}")
        # per-bin degeneracy: the array must not be one repeated row
        if all(values[d * T:(d + 1) * T] == values[0:T] for d in range(1, min(D, 4))):
            fail(f"{doi}: leading diameter bins are identical")
        sizes.append(D * T)
        total_bytes += len(raw)
        print(f"ok {r['station']} {doi} D={D} T={T} nan={nan / len(values):.3f} share3={share3:.3f}")
    if seen != set(by_doi):
        fail("not every pinned DOI produced a sample")
    files_on_disk = sorted((root / "samples" / DATASET_ID / SERIES_ID).glob("*.f64"))
    if len(files_on_disk) != len(index):
        fail("stray sample files present")
    series = [s for s in manifest["series"] if s["id"] == SERIES_ID]
    if len(series) != 1:
        fail("manifest must declare exactly one primary series")
    s = series[0]
    if s["sample_count"] != len(index) or s["total_size_bytes"] != total_bytes:
        fail(f"manifest totals {s['sample_count']}/{s['total_size_bytes']} != realized {len(index)}/{total_bytes}")
    if sum(sizes) < 10_000 or statistics.median(sizes) < 1000 or total_bytes > 1_000_000_000:
        fail("floor or cap violated")
    print(f"verify ok samples={len(index)} values={sum(sizes)} bytes={total_bytes} "
          f"median_values={statistics.median(sizes)} stations={len({by_doi[d]['station'] for d in seen})}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
