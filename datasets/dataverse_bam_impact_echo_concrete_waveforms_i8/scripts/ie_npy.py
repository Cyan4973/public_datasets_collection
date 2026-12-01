#!/usr/bin/env python3
"""BAM impact-echo datasets (Harvard Dataverse UNOH2U / EH4E9G): NPY parsing,
download checks and the int8 ADC-code build.

Commands:
  selftest
  check-meta <version.json> <sources.tsv> <specimen>
  check-file <path> <kind> <specimen>
  build <sources.tsv> <download_dir> <data_root> <dataset_id>

The source stores each A-scan as big-endian float64 volts, but every value is
an exact level of the NI USB-5132 8-bit digitizer: v = step * (code + offset).
The build recovers the integer code per sample, checks the lattice to 1e-9
codes on every sample and writes the codes as int8. Pure standard library.
"""
from __future__ import annotations

import ast
import collections
import csv
import hashlib
import json
import math
import os
import struct
import sys

SAMPLES_PER_RECORD = 8192
RECORD_BYTES = SAMPLES_PER_RECORD * 8
GRID = {"radarplatte": 23, "ie_platte": 29}
SPECIMEN_ORDER = ["radarplatte", "ie_platte"]
# One primary series per specimen (never merged). Each series keeps only the
# records on the declared +/-2 V input range (MIRADOR "Input: 2.000"), the
# 16.53 mV/code lattice A. Both specimens contain a few records digitized on
# a ~+/-1 V range instead (8.37 mV/code lattice B); those are excluded as
# off-gain. The excluded point lists are pinned: any other pattern is fatal.
SERIES = {"radarplatte": "radarplatte_impact_echo_adc_codes_i8",
          "ie_platte": "ie_platte_impact_echo_adc_codes_i8"}
EXPECTED_OFF_GAIN = {"radarplatte": [69, 70], "ie_platte": [0, 1, 2, 3, 4, 5, 6, 12]}
DOIS = {"radarplatte": "doi:10.7910/DVN/UNOH2U", "ie_platte": "doi:10.7910/DVN/EH4E9G"}
GRID_SPACING_MM = 50.0

# Pinned digitizer lattices (volts per code, zero offset in codes, chosen in
# (-0.5, 0.5] so that code 0 is the level nearest 0 V). Measured from probe
# records of both files; the build refits LATTICE_A on all kept records.
LATTICE_A = (0.01652742363512516, -0.0392355088654)  # declared +/-2 V range, both specimens
LATTICE_B = (0.0083689875900745392, 0.0772709617998)  # ~+/-1 V range, a few records of each (excluded)
CLASSIFY_TOL = 1e-6      # codes, with the pinned constants
RESIDUAL_TOL = 1e-9      # codes, with the refitted constants
STEP_REL_TOL = 1e-9      # refitted vs pinned step
OFFSET_TOL = 1e-6        # refitted vs pinned offset (codes)
DEAD_MIN_DISTINCT = 8
DEAD_MAX_MODE_SHARE = 0.95
PRETRIGGER = 1638        # 20 % of 8192 (MIRADOR PreTrig 20.00)

INDEX_KEYS = ["dataset_id", "series_id", "sample_path", "numeric_kind", "bit_width", "endianness",
              "element_size_bytes", "sample_size_bytes", "value_count"]


def fail(msg: str) -> None:
    raise SystemExit(f"FATAL: {msg}")


def read_sources(path: str) -> list[dict]:
    with open(path, encoding="utf-8", newline="") as fh:
        rows = list(csv.DictReader(fh, delimiter="\t"))
    # "/" marks a file at the dataset root (empty directoryLabel); an empty
    # TSV field would collapse under bash `read` with IFS=tab.
    for r in rows:
        if r["directory"] == "/":
            r["directory"] = ""
    return rows


def npy_header(head: bytes) -> tuple[dict, int]:
    if head[:6] != b"\x93NUMPY":
        fail("not an NPY file (bad magic)")
    major = head[6]
    if major == 1:
        hlen = struct.unpack("<H", head[8:10])[0]
        start = 10
    elif major in (2, 3):
        hlen = struct.unpack("<I", head[8:12])[0]
        start = 12
    else:
        fail(f"unsupported NPY version {major}")
    end = start + hlen
    if len(head) < end:
        fail("NPY header truncated")
    text = head[start:end].decode("latin1").strip()
    hdr = ast.literal_eval(text)
    if not isinstance(hdr, dict) or set(hdr) != {"descr", "fortran_order", "shape"}:
        fail(f"unexpected NPY header {text!r}")
    return hdr, end


def read_npy(path: str, descr: str, shape: tuple) -> tuple[bytes, int]:
    with open(path, "rb") as fh:
        data = fh.read()
    hdr, off = npy_header(data[:4096])
    if hdr["descr"] != descr or hdr["fortran_order"] is not False or tuple(hdr["shape"]) != shape:
        fail(f"{path}: header {hdr} != descr {descr} C-order shape {shape}")
    n = 1
    for s in shape:
        n *= s
    if len(data) != off + 8 * n:
        fail(f"{path}: size {len(data)} != header {off} + {8 * n}")
    return data, off


def read_coords(path: str, n: int) -> list[float]:
    data, off = read_npy(path, "<f8", (n, n))
    return list(struct.unpack(f"<{n * n}d", data[off:]))


def read_index_csv(path: str, n: int) -> list[tuple[int, float, float, str]]:
    with open(path, encoding="utf-8", newline="") as fh:
        lines = fh.read().splitlines()
    if not lines or lines[0].strip() != "# Sample rate 1 MHz":
        fail(f"{path}: first line {lines[:1]!r} != '# Sample rate 1 MHz'")
    rows = list(csv.reader(lines[1:]))
    if [c.strip() for c in rows[0]] != ["No.", "X [mm]", "Y[mm]", "Filename"]:
        fail(f"{path}: unexpected header {rows[0]}")
    out = []
    for r in rows[1:]:
        if not r:
            continue
        out.append((int(r[0]), float(r[1]), float(r[2]), r[3].strip()))
    if len(out) != n * n or [r[0] for r in out] != list(range(n * n)):
        fail(f"{path}: expected points 0..{n * n - 1}, got {len(out)} rows")
    return out


def lattice_residual(values, step: float, offset: float) -> float:
    worst = 0.0
    for v in values:
        q = v / step - offset
        r = abs(q - round(q))
        if r > worst:
            worst = r
    return worst


def classify(values) -> str:
    if lattice_residual(values, *LATTICE_A) < CLASSIFY_TOL:
        return "A"
    if lattice_residual(values, *LATTICE_B) < CLASSIFY_TOL:
        return "B"
    return "?"


def fit_lattice(pairs: set) -> tuple[float, float]:
    """Least squares v = s*code + c over distinct (code, value) pairs."""
    n = len(pairs)
    if n < 3:
        fail("too few lattice levels to fit")
    mx = sum(c for c, _ in pairs) / n
    my = sum(v for _, v in pairs) / n
    sxx = sum((c - mx) ** 2 for c, _ in pairs)
    sxy = sum((c - mx) * (v - my) for c, v in pairs)
    s = sxy / sxx
    return s, (my - s * mx) / s


def record_stats(codes: list[int]) -> dict:
    cnt = collections.Counter(codes)
    n = len(codes)
    h0 = -sum((k / n) * math.log2(k / n) for k in cnt.values())
    mode, mode_n = cnt.most_common(1)[0]
    return {
        "min": min(codes), "max": max(codes), "distinct": len(cnt), "mode": mode,
        "mode_share": mode_n / n, "h0_bits": h0,
        "pretrigger_max_abs": max(abs(c) for c in codes[:PRETRIGGER]),
        "post_max_abs": max(abs(c) for c in codes[PRETRIGGER:]),
    }


def is_dead(st: dict) -> bool:
    return st["distinct"] < DEAD_MIN_DISTINCT or st["mode_share"] > DEAD_MAX_MODE_SHARE


# ---------------------------------------------------------------- commands

def cmd_check_meta(meta_path: str, sources_path: str, specimen: str) -> None:
    j = json.load(open(meta_path, encoding="utf-8"))
    d = j.get("data") or fail("version JSON has no data")
    if d.get("datasetPersistentId") != DOIS[specimen]:
        fail(f"{meta_path}: persistentId {d.get('datasetPersistentId')} != {DOIS[specimen]}")
    if (d.get("versionState"), d.get("versionNumber"), d.get("versionMinorNumber")) != ("RELEASED", 1, 0):
        fail(f"{meta_path}: not RELEASED version 1.0")
    lic = d.get("license") or {}
    if lic.get("name") != "CC0 1.0" or "publicdomain/zero/1.0" not in str(lic.get("uri")):
        fail(f"{meta_path}: license {lic} is not CC0 1.0")
    if d.get("termsOfUse") or d.get("termsOfAccess"):
        fail(f"{meta_path}: unexpected termsOfUse/termsOfAccess override")
    files = {f["dataFile"]["id"]: f for f in d.get("files", [])}
    for row in read_sources(sources_path):
        if row["specimen"] != specimen:
            continue
        f = files.get(int(row["file_id"])) or fail(f"file id {row['file_id']} not in version JSON")
        df = f["dataFile"]
        got = (df["filename"], str(df["filesize"]), df.get("md5"), f.get("directoryLabel") or "", f.get("restricted"))
        want = (row["filename"], row["size"], row["md5"], row["directory"], False)
        if got != want:
            fail(f"file id {row['file_id']}: metadata {got} != pinned {want}")
    print(f"metadata ok specimen={specimen} version=1.0 license=CC0 1.0 files={len(files)}")


def cmd_check_file(path: str, kind: str, specimen: str) -> None:
    n = GRID[specimen]
    if kind == "data_npy":
        with open(path, "rb") as fh:
            head = fh.read(4096)
        hdr, off = npy_header(head)
        if hdr != {"descr": ">f8", "fortran_order": False, "shape": (n, n, SAMPLES_PER_RECORD)}:
            fail(f"{path}: unexpected header {hdr}")
        if os.path.getsize(path) != off + n * n * RECORD_BYTES:
            fail(f"{path}: size mismatch with header")
    elif kind in ("x_npy", "y_npy"):
        vals = read_coords(path, n)
        if any(v % GRID_SPACING_MM != 0 or not 0 < v <= n * GRID_SPACING_MM for v in vals):
            fail(f"{path}: coordinates off the {GRID_SPACING_MM} mm grid")
    elif kind == "index_csv":
        read_index_csv(path, n)
    elif kind == "mhdr":
        text = open(path, encoding="latin1").read()
        for needle in ("Samples: 8192;", "Increment: 0.00000100000000000000;", f"Grid: {n}_{n}_50", "PreTrig: 20.00;"):
            if needle not in text:
                fail(f"{path}: missing {needle!r}")
    else:
        fail(f"unknown kind {kind}")
    print(f"file ok {specimen}/{os.path.basename(path)} kind={kind}")


def cmd_build(sources_path: str, download_dir: str, data_root: str, dataset_id: str) -> None:
    sources = read_sources(sources_path)
    local = {(r["specimen"], r["kind"]): os.path.join(download_dir, r["specimen"], r["filename"]) for r in sources}
    for p in local.values():
        if not os.path.isfile(p):
            fail(f"missing download {p}")

    # Pass 1: decode, check coordinates, classify each record's lattice.
    records = []  # dicts with specimen, point, values, lattice, coords
    for spec in SPECIMEN_ORDER:
        n = GRID[spec]
        data, off = read_npy(local[(spec, "data_npy")], ">f8", (n, n, SAMPLES_PER_RECORD))
        xs = read_coords(local[(spec, "x_npy")], n)
        ys = read_coords(local[(spec, "y_npy")], n)
        idx = read_index_csv(local[(spec, "index_csv")], n)
        for k in range(n * n):
            no, xm, ym, fname = idx[k]
            if (xm, ym) != (xs[k], ys[k]) or fname != f"point_{k:04d}.csv":
                fail(f"{spec} point {k}: index.csv ({xm},{ym},{fname}) disagrees with X/Y.npy ({xs[k]},{ys[k]})")
            if (xm, ym) != ((k % n + 1) * GRID_SPACING_MM, (k // n + 1) * GRID_SPACING_MM):
                fail(f"{spec} point {k}: unexpected grid position ({xm},{ym})")
            base = off + k * RECORD_BYTES
            vals = struct.unpack(f">{SAMPLES_PER_RECORD}d", data[base:base + RECORD_BYTES])
            if not all(math.isfinite(v) for v in vals):
                fail(f"{spec} point {k}: non-finite value")
            lat = classify(vals)
            if lat == "?":
                fail(f"{spec} point {k}: record is on neither pinned digitizer lattice")
            records.append({"specimen": spec, "point": k, "row": k // n, "col": k % n,
                            "x_mm": xm, "y_mm": ym, "values": vals, "lattice": lat})
        del data
        off_gain = [r["point"] for r in records if r["specimen"] == spec and r["lattice"] == "B"]
        if off_gain != EXPECTED_OFF_GAIN[spec]:
            fail(f"{spec}: off-gain (8.37 mV/code) records {off_gain} != pinned {EXPECTED_OFF_GAIN[spec]}")

    # Pass 2: one step and one offset per specimen, refitted on the distinct
    # (code, volt) pairs of all its lattice-A records.
    s0, o0 = LATTICE_A
    pairs_by_spec: dict = collections.defaultdict(set)
    lat_by_spec: dict = collections.defaultdict(collections.Counter)
    for r in records:
        lat_by_spec[r["specimen"]][r["lattice"]] += 1
        if r["lattice"] != "A":
            continue
        for v in set(r["values"]):
            pairs_by_spec[r["specimen"]].add((round(v / s0 - o0), v))
    fits = {}
    for spec in SPECIMEN_ORDER:
        step, offset = fit_lattice(pairs_by_spec[spec])
        if abs(step / s0 - 1) > STEP_REL_TOL or abs(offset - o0) > OFFSET_TOL:
            fail(f"{spec}: refitted lattice step={step!r} offset={offset!r} drifted from pinned {LATTICE_A}")
        fits[spec] = (step, offset)
        print(f"lattice_fit specimen={spec} lattice_A_records={lat_by_spec[spec]['A']} "
              f"off_gain_records={lat_by_spec[spec]['B']} levels={len(pairs_by_spec[spec])} "
              f"step={step!r} offset={offset!r} zero_level_volts={step * offset!r}")

    # Pass 3: codes, residual and range checks, dead-record policy, output.
    index_dir = os.path.join(data_root, "index", dataset_id)
    filt_dir = os.path.join(data_root, "filtered", dataset_id)
    sample_root = os.path.join(data_root, "samples", dataset_id)
    for d in (index_dir, filt_dir, sample_root):
        os.makedirs(d, exist_ok=True)
    for name in os.listdir(sample_root):
        if name not in SERIES.values():
            fail(f"unexpected entry {name} under {sample_root}")
    for sid in SERIES.values():
        sd = os.path.join(sample_root, sid)
        os.makedirs(sd, exist_ok=True)
        for name in os.listdir(sd):
            if name.endswith(".bin"):
                os.remove(os.path.join(sd, name))
    index_rows, tsv_rows, seen = [], [], {}
    worst_res = collections.defaultdict(float)
    counts = collections.Counter()
    for r in records:
        spec, k = r["specimen"], r["point"]
        sid = SERIES[spec]
        # Off-gain records are decoded with the pinned lattice B only for the
        # records.tsv statistics; they are never emitted.
        s, o = LATTICE_B if r["lattice"] == "B" else fits[spec]
        codes = []
        res = 0.0
        for v in r["values"]:
            q = v / s - o
            c = round(q)
            e = abs(q - c)
            if e > res:
                res = e
            codes.append(c)
        if r["lattice"] == "A":
            worst_res[spec] = max(worst_res[spec], res)
            if res >= RESIDUAL_TOL:
                fail(f"{spec} point {k}: lattice residual {res:.3e} codes >= {RESIDUAL_TOL}")
            if min(codes) < -128 or max(codes) > 127:
                fail(f"{spec} point {k}: codes {min(codes)}..{max(codes)} outside int8")
        st = record_stats(codes)
        if r["lattice"] == "B":
            status = "excluded_off_gain"
        elif is_dead(st):
            status = "excluded_dead"
        else:
            status = "kept"
        counts[(spec, status)] += 1
        sha = ""
        if status == "kept":
            raw = struct.pack(f"{SAMPLES_PER_RECORD}b", *codes)
            sha = hashlib.sha256(raw).hexdigest()
            if sha in seen:
                fail(f"{spec} point {k}: byte-identical to {seen[sha]}")
            seen[sha] = f"{spec} point {k}"
            fname = f"{spec}_p{k:04d}.bin"
            with open(os.path.join(sample_root, sid, fname), "wb") as fh:
                fh.write(raw)
            step, offset = fits[spec]
            index_rows.append({
                "dataset_id": dataset_id, "series_id": sid, "sample_path": f"samples/{dataset_id}/{sid}/{fname}",
                "numeric_kind": "int", "bit_width": 8, "endianness": "little",
                "element_size_bytes": 1, "sample_size_bytes": SAMPLES_PER_RECORD,
                "value_count": SAMPLES_PER_RECORD, "min": st["min"], "max": st["max"], "sha256": sha,
                "specimen": spec, "source_doi": DOIS[spec], "point_no": k, "grid_row": r["row"],
                "grid_col": r["col"], "x_mm": r["x_mm"], "y_mm": r["y_mm"],
                "volts_per_code": step, "zero_offset_codes": offset,
                "sample_rate_hz": 1_000_000, "pretrigger_samples": PRETRIGGER,
            })
        tsv_rows.append([spec, k, r["x_mm"], r["y_mm"], r["lattice"], status, st["min"], st["max"],
                         st["distinct"], st["mode"], f"{st['mode_share']:.4f}", f"{st['h0_bits']:.4f}",
                         st["pretrigger_max_abs"], st["post_max_abs"], f"{res:.3e}", sha])
    with open(os.path.join(index_dir, "samples.jsonl"), "w", encoding="utf-8") as fh:
        for row in index_rows:
            fh.write(json.dumps(row, sort_keys=False) + "\n")
    with open(os.path.join(filt_dir, "records.tsv"), "w", encoding="utf-8") as fh:
        fh.write("specimen\tpoint_no\tx_mm\ty_mm\tlattice\tstatus\tmin\tmax\tdistinct\tmode\tmode_share\t"
                 "h0_bits\tpretrigger_max_abs\tpost_max_abs\tmax_residual_codes\tsha256\n")
        for t in tsv_rows:
            fh.write("\t".join(str(x) for x in t) + "\n")
    per_series = {}
    for spec, sid in SERIES.items():
        rows = [r for r in index_rows if r["series_id"] == sid]
        if not rows:
            fail(f"series {sid}: no samples kept")
        per_series[sid] = {
            "specimen": spec, "kept_samples": len(rows), "kept_bytes": len(rows) * SAMPLES_PER_RECORD,
            "lattice_step_volts_per_code": fits[spec][0], "lattice_zero_offset_codes": fits[spec][1],
            "max_residual_codes_kept": worst_res[spec],
            "code_min": min(r["min"] for r in rows), "code_max": max(r["max"] for r in rows),
            "lattice_counts": dict(sorted(lat_by_spec[spec].items())),
        }
        print(f"series {sid} kept={len(rows)} bytes={len(rows) * SAMPLES_PER_RECORD} "
              f"max_residual={worst_res[spec]:.3e} code_range={per_series[sid]['code_min']}..{per_series[sid]['code_max']}")
    summary = {
        "dataset_id": dataset_id, "kept_samples": len(index_rows),
        "kept_bytes": len(index_rows) * SAMPLES_PER_RECORD,
        "status_counts": {f"{a}:{b}": c for (a, b), c in sorted(counts.items())},
        "series": per_series,
    }
    with open(os.path.join(filt_dir, "build_summary.json"), "w", encoding="utf-8") as fh:
        json.dump(summary, fh, indent=2)
        fh.write("\n")
    for (a, b), c in sorted(counts.items()):
        print(f"records specimen={a} status={b} count={c}")
    print(f"build_summary kept={len(index_rows)} bytes={len(index_rows) * SAMPLES_PER_RECORD}")


# ---------------------------------------------------------------- selftest

def _npy_bytes(descr: str, shape: tuple, payload: bytes, major: int = 1) -> bytes:
    h = repr({"descr": descr, "fortran_order": False, "shape": shape}).encode("latin1")
    pre = 12 if major == 2 else 10
    pad = (-(pre + len(h) + 1)) % 64
    h = h + b" " * pad + b"\n"
    lenf = struct.pack("<I", len(h)) if major == 2 else struct.pack("<H", len(h))
    return b"\x93NUMPY" + bytes([major, 0]) + lenf + h + payload


def cmd_selftest() -> None:
    import random
    import tempfile
    rng = random.Random(7)
    s, o = LATTICE_A
    codes = [rng.randint(-128, 127) for _ in range(SAMPLES_PER_RECORD)]
    vals = [s * (c + o) for c in codes]
    assert classify(vals) == "A", "lattice A not recognised"
    back = [round(v / s - o) for v in vals]
    assert back == codes, "code round trip failed"
    assert lattice_residual(vals, s, o) < 1e-12
    sb, ob = LATTICE_B
    assert classify([sb * (c + ob) for c in codes]) == "B", "lattice B not recognised"
    assert classify([v * 1.01 for v in vals]) == "?", "foreign lattice accepted"
    pairs = {(c, v) for c, v in zip(codes, vals)}
    fs, fo = fit_lattice(pairs)
    assert abs(fs / s - 1) < 1e-12 and abs(fo - o) < 1e-9, (fs, fo)
    with tempfile.TemporaryDirectory() as td:
        for major in (1, 2):
            payload = struct.pack(f">{2 * 2 * 4}d", *range(16))
            p = os.path.join(td, f"t{major}.npy")
            open(p, "wb").write(_npy_bytes(">f8", (2, 2, 4), payload, major))
            data, off = read_npy(p, ">f8", (2, 2, 4))
            assert struct.unpack(">16d", data[off:]) == tuple(float(i) for i in range(16))
            assert off % 64 == 0
        p = os.path.join(td, "bad.npy")
        open(p, "wb").write(_npy_bytes("<f8", (2, 2, 4), b"\0" * 128))
        try:
            read_npy(p, ">f8", (2, 2, 4))
        except SystemExit:
            pass
        else:
            raise AssertionError("descr mismatch accepted")
    st = record_stats([0] * 8000 + [1] * 192)
    assert is_dead(st)
    assert not is_dead(record_stats(codes))
    assert struct.pack("3b", -128, 0, 127) == b"\x80\x00\x7f"
    print("selftest ok")


def main() -> None:
    if len(sys.argv) < 2:
        fail(__doc__)
    cmd, args = sys.argv[1], sys.argv[2:]
    if cmd == "selftest":
        cmd_selftest()
    elif cmd == "check-meta":
        cmd_check_meta(*args)
    elif cmd == "check-file":
        cmd_check_file(args[0], args[1], args[2])
    elif cmd == "build":
        cmd_build(*args)
    else:
        fail(f"unknown command {cmd}")


if __name__ == "__main__":
    main()
