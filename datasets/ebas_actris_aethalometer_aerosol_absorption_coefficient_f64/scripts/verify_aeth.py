#!/usr/bin/env python3
"""Independent verification of the EBAS AE31 880 nm absorption-coefficient float64 samples.

Re-decodes every local DAP row with struct (not the build's array.byteswap
path), re-applies the missing-value policy (NaN hours dropped, time order
kept), byte-compares against each sample, cross-checks the strided probe slice
against the server's ASCII rendering, re-checks the wavelength coordinate
(exact 880.0 nm) and license/instrument/statistic attributes in the DAS,
recomputes the 6-decimal lattice policy and index fields, and checks manifest
totals, floors and the cap.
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

DATASET_ID = "ebas_actris_aethalometer_aerosol_absorption_coefficient_f64"
SERIES_ID = "ebas_ae31_absorption_coefficient_880nm_f64"
VAR = "v_aerosol_absorption_coefficient_amean"
LIC = "https://creativecommons.org/licenses/by/4.0/"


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
        for k in ("n_wavelength", "k880", "n_time", "probe_time_stride", "probe_finite"):
            r[k] = int(r[k])
        rows.append(r)
    return rows


def dap_values(payload: bytes, url_path: str, decl_re: str, n: int) -> tuple:
    head, sep, rest = payload.partition(b"\nData:\n")
    if not sep:
        fail(f"{url_path}: DAP response lacks Data separator")
    text = head.decode("ascii")
    if not re.search(decl_re, text) or not text.rstrip().endswith(url_path + ";"):
        fail(f"{url_path}: DDS header mismatch ({decl_re})")
    a, b = struct.unpack(">II", rest[:8])
    if a != b or a != n or len(rest) != 8 + 8 * a:
        fail(f"{url_path}: XDR length words / payload length mismatch")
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
    total_nan = 0
    for rec in index:
        doi = rec["doi"].split("/")[1]
        if doi in seen or doi not in by_doi:
            fail(f"unexpected or duplicate DOI {doi}")
        seen.add(doi)
        r = by_doi[doi]
        T, k, dim, W = r["n_time"], r["k880"], r["wl_dim"], r["n_wavelength"]
        ddir = root / "downloads" / DATASET_ID / doi
        # DAS license / semantics (independent substring checks)
        das = (ddir / f"{doi}.das").read_text(encoding="utf-8", errors="replace")
        vblk = das.split(f"\n    {VAR} {{", 1)[1].split("\n    }", 1)[0]
        gblk = das.split("\n    NC_GLOBAL {", 1)[1]
        for blk, needle in ((gblk, f'String license "{LIC}";'),
                            (vblk, f'String ebas_data_license "{LIC}";'),
                            (vblk, 'String ebas_instrument_type "filter_absorption_photometer";'),
                            (vblk, 'String ebas_instrument_manufacturer "Magee";'),
                            (vblk, 'String ebas_instrument_model "AE31";'),
                            (vblk, 'String ebas_statistics "arithmetic mean";'),
                            (vblk, 'String ebas_data_level "2";'),
                            (vblk, 'String units "1/Mm";'),
                            (vblk, f'String ebas_station_code "{r["station"]}";'),
                            (gblk, 'String ebas_resolution_code "1h";')):
            if needle not in blk:
                fail(f"{doi}: DAS lacks {needle}")
        # wavelength coordinate: exact 880.0 at the pinned index
        wl = dap_values((ddir / f"{doi}.wavelength.dods").read_bytes(), r["url_path"],
                        rf"Float64 {dim}\[{dim} = {W}\];", W)
        if wl[k] != 880.0:
            fail(f"{doi}: wavelength[{k}] = {wl[k]} != 880.0")
        # independent decode of the 880 nm row
        vals = dap_values((ddir / f"{doi}.amean880.dods").read_bytes(), r["url_path"],
                          rf"Float64 {VAR}\[{dim} = 1\]\[time = {T}\];", T)
        probe = b"".join(struct.pack(">d", vals[t]) for t in range(0, T, r["probe_time_stride"]))
        if hashlib.sha256(probe).hexdigest() != r["probe_sha256_be"]:
            fail(f"{doi}: probe-slice SHA-256 mismatch")
        # ASCII cross-check of the strided probe slice
        asc = (ddir / f"{doi}.amean880.probe.ascii").read_text(encoding="ascii")
        data_lines = [l for l in asc.splitlines() if l.startswith("[0], ")]
        if len(data_lines) != 1:
            fail(f"{doi}: ASCII rendering malformed")
        txt = [x.strip() for x in data_lines[0][5:].split(",")]
        idx = list(range(0, T, r["probe_time_stride"]))
        if len(txt) != len(idx):
            fail(f"{doi}: ASCII has {len(txt)} values, expected {len(idx)}")
        for t, x in zip(idx, txt):
            v = vals[t]
            if x == "NaN":
                if v == v:
                    fail(f"{doi}: ASCII NaN vs binary {v} at t={t}")
            elif float(x) != v:
                fail(f"{doi}: ASCII {x} vs binary {v} at t={t}")
        # missing-value policy: drop NaN, keep time order; infinities are fatal
        if any(math.isinf(v) for v in vals):
            fail(f"{doi}: infinite value")
        finite = [v for v in vals if v == v]
        nan = T - len(finite)
        want = struct.pack(f"<{len(finite)}d", *finite)
        sample = root / rec["sample_path"]
        raw = sample.read_bytes()
        if raw != want:
            fail(f"{doi}: sample bytes differ from the independently decoded finite row")
        if hashlib.sha256(raw).hexdigest() != rec["sha256"]:
            fail(f"{doi}: sample sha256 mismatch")
        for key, val in (("dataset_id", DATASET_ID), ("series_id", SERIES_ID), ("numeric_kind", "float"),
                         ("bit_width", 64), ("endianness", "little"), ("element_size_bytes", 8),
                         ("float_format", "ieee754"), ("value_count", len(finite)),
                         ("sample_size_bytes", 8 * len(finite)), ("station", r["station"]),
                         ("nan_dropped", nan), ("source_hours", T), ("wavelength_nm", 880.0)):
            if rec.get(key) != val:
                fail(f"{doi}: index {key}={rec.get(key)!r} expected {val!r}")
        if not rec["sample_path"].startswith(f"samples/{DATASET_ID}/{SERIES_ID}/"):
            fail(f"{doi}: sample_path outside the series directory")
        # degeneracy and lattice policy on the stored values
        stored = struct.unpack(f"<{len(finite)}d", raw)
        if len(stored) < 1000 or len(set(stored)) < 100:
            fail(f"{doi}: degenerate content ({len(stored)} values, {len(set(stored))} distinct)")
        if min(stored) != rec["min"] or max(stored) != rec["max"]:
            fail(f"{doi}: min/max mismatch with index")
        if max(abs(min(stored)), abs(max(stored))) > 2000.0:
            fail(f"{doi}: |value| beyond 2000 1/Mm")
        if sum(1 for v in stored if v < 0) != rec["negative_count"]:
            fail(f"{doi}: negative count mismatch")
        nz = [v for v in stored if v != 0.0]
        decs = [ndec(v) for v in nz]
        share6 = sum(1 for d in decs if d == 6) / len(nz)
        if max(decs) != 6 or share6 < 0.8:
            fail(f"{doi}: lattice violation max_dec={max(decs)} share6={share6:.3f}")
        sizes.append(len(stored))
        total_bytes += len(raw)
        total_nan += nan
        print(f"ok {r['station']} {doi} T={T} finite={len(stored)} nan_dropped={nan} share6={share6:.3f} "
              f"neg={rec['negative_count']} min={min(stored)} max={max(stored)}")
    if seen != set(by_doi):
        fail("not every pinned DOI produced a sample")
    files_on_disk = sorted((root / "samples" / DATASET_ID / SERIES_ID).glob("*.f64"))
    if len(files_on_disk) != len(index):
        fail("stray sample files present")
    series = [s for s in manifest["series"] if s["id"] == SERIES_ID]
    if len(series) != 1 or len(manifest["series"]) != 1:
        fail("manifest must declare exactly one series")
    s = series[0]
    if s["sample_count"] != len(index) or s["total_size_bytes"] != total_bytes:
        fail(f"manifest totals {s['sample_count']}/{s['total_size_bytes']} != realized {len(index)}/{total_bytes}")
    if sum(sizes) < 10_000 or statistics.median(sizes) < 1000 or total_bytes > 1_000_000_000:
        fail("floor or cap violated")
    print(f"verify ok samples={len(index)} values={sum(sizes)} bytes={total_bytes} nan_dropped={total_nan} "
          f"median_values={statistics.median(sizes)} stations={len({by_doi[d]['station'] for d in seen})}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
