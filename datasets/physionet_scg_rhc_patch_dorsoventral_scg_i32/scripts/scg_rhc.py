#!/usr/bin/env python3
"""SCG-RHC (PhysioNet scg-rhc-wearable-database 1.0.0) patch_ACC_dv helper.

Pure standard library. Subcommands:

  selftest        synthetic WFDB format-32 round trip (parser, extractor,
                  checksum, rejection paths)
  check-headers   validate the 83 downloaded .hea files against the pinned
                  table (sha256, nsig, nsamp, patch_ACC_dv column/format)
  extract         stream one record's .dat (sha256 checked in the same pass),
                  keep only the patch_ACC_dv column as raw little-endian int32
                  bytes plus a provenance JSON, then delete the .dat
  pending         list records whose extracted column is missing/invalid
  build           emit one sample per record + samples.jsonl + stats
  verify          independent re-derivation of every output

The pinned table scripts/records.tsv lists every record of processed_data/
(from RECORDS, SHA256SUMS.txt and the nginx listing, 2026-12-20).
"""

import argparse
import array
import hashlib
import json
import os
import re
import struct
import sys
import tempfile

DATASET_ID = "physionet_scg_rhc_patch_dorsoventral_scg_i32"
SERIES_ID = "scg_rhc_patch_acc_dv_i32"
SIGNAL = "patch_ACC_dv"
FS = "500"
GAIN = 100000.0
UNITS = "mg"
INVALID = -2147483648  # WFDB format-32 invalid-sample code
CHUNK_FRAMES = 262144
RECIPE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
RECORDS_TSV = os.path.join(RECIPE_DIR, "scripts", "records.tsv")

# Degeneracy / homogeneity thresholds shared by build and verify.
MIN_VALUES = 1000
MIN_DISTINCT_FRACTION = 0.05
MAX_ZERO_DELTA_FRACTION = 0.20
MAX_INVALID_FRACTION = 0.01
MIN_RANGE_CODES = 65536            # 0.65 mg
MEDIAN_ABS_MAX_FLOOR = 1 << 24     # series-level: values really use the upper bytes


def log(msg):
    print(msg, flush=True)


def fail(msg):
    print(f"FATAL: {msg}", file=sys.stderr, flush=True)
    sys.exit(1)


def load_table(path=RECORDS_TSV):
    rows = []
    with open(path, encoding="utf-8") as fh:
        header = fh.readline().rstrip("\n").split("\t")
        for line in fh:
            if not line.strip():
                continue
            row = dict(zip(header, line.rstrip("\n").split("\t")))
            for key in ("nsig", "nsamp", "dv_column", "dat_bytes", "hea_bytes"):
                row[key] = int(row[key])
            rows.append(row)
    names = [r["record"] for r in rows]
    if names != sorted(names) or len(set(names)) != len(names):
        fail("records.tsv must be sorted and unique")
    return rows


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for block in iter(lambda: fh.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


# ---------------------------------------------------------------- header ----

def parse_header(text, record):
    """Split-based WFDB header parser used by download/build."""
    lines = [ln.strip() for ln in text.splitlines()]
    lines = [ln for ln in lines if ln and not ln.startswith("#")]
    if not lines:
        raise ValueError("empty header")
    rec = lines[0].split()
    if len(rec) < 4 or rec[0] != record:
        raise ValueError(f"record line {lines[0]!r} does not name {record}")
    nsig = int(rec[1])
    fs = rec[2]
    nsamp = int(rec[3])
    if len(lines) < 1 + nsig:
        raise ValueError("fewer signal lines than nsig")
    sigs = []
    for ln in lines[1:1 + nsig]:
        f = ln.split()
        if len(f) < 9:
            raise ValueError(f"short signal line {ln!r}")
        m = re.fullmatch(r"([0-9.eE+-]+)(?:\(([-0-9]+)\))?/(\S+)", f[2])
        if not m:
            raise ValueError(f"cannot parse gain field {f[2]!r}")
        sigs.append({
            "file": f[0], "fmt": f[1], "gain": float(m.group(1)),
            "baseline": int(m.group(2)) if m.group(2) is not None else None,
            "units": m.group(3), "adc_res": f[3], "adc_zero": f[4],
            "init": int(f[5]), "checksum": int(f[6]), "block": f[7],
            "name": " ".join(f[8:]),
        })
    return {"record": record, "nsig": nsig, "fs": fs, "nsamp": nsamp, "signals": sigs}


def locate_signal(hdr):
    """Return (column, signal dict) for patch_ACC_dv, or raise ValueError(reason)."""
    names = [s["name"] for s in hdr["signals"]]
    if names.count(SIGNAL) != 1:
        raise ValueError(f"{SIGNAL} occurs {names.count(SIGNAL)} times in {names}")
    col = names.index(SIGNAL)
    s = hdr["signals"][col]
    if hdr["fs"] != FS:
        raise ValueError(f"sampling frequency {hdr['fs']} != {FS}")
    for s2 in hdr["signals"]:
        if s2["fmt"] != "32":
            raise ValueError(f"signal {s2['name']} has format {s2['fmt']} (all must be 32)")
        if s2["file"] != hdr["record"] + ".dat":
            raise ValueError(f"signal {s2['name']} in file {s2['file']}")
    if s["gain"] != GAIN or s["baseline"] != 0 or s["units"] != UNITS:
        raise ValueError(f"{SIGNAL} gain/baseline/units {s['gain']}/{s['baseline']}/{s['units']}")
    if s["block"] != "0":
        raise ValueError(f"{SIGNAL} block size {s['block']}")
    return col, s


def wfdb_checksum(total):
    return total & 0xFFFF


# --------------------------------------------------------------- extract ----

def extract_column(dat_path, nsig, col, nsamp, out_path):
    """Stream a format-32 .dat; write column `col` as LE int32. Returns dict."""
    if array.array("i").itemsize != 4:
        fail("array('i') is not 4 bytes on this platform")
    h_dat = hashlib.sha256()
    h_col = hashlib.sha256()
    frame_bytes = 4 * nsig
    total = 0
    count = 0
    first = None
    vmin = None
    vmax = None
    invalid = 0
    with open(dat_path, "rb") as src, open(out_path, "wb") as dst:
        while True:
            buf = src.read(CHUNK_FRAMES * frame_bytes)
            if not buf:
                break
            h_dat.update(buf)
            if len(buf) % frame_bytes:
                raise ValueError("dat size is not a whole number of frames")
            a = array.array("i")
            a.frombytes(buf)
            if sys.byteorder != "little":
                a.byteswap()
            c = a[col::nsig]
            if first is None and len(c):
                first = c[0]
            total += sum(c)
            count += len(c)
            lo, hi = min(c), max(c)
            vmin = lo if vmin is None else min(vmin, lo)
            vmax = hi if vmax is None else max(vmax, hi)
            invalid += c.count(INVALID)
            if sys.byteorder != "little":
                c.byteswap()
            raw = c.tobytes()
            h_col.update(raw)
            dst.write(raw)
    if count != nsamp:
        raise ValueError(f"decoded {count} frames, header says {nsamp}")
    return {"dat_sha256": h_dat.hexdigest(), "column_sha256": h_col.hexdigest(),
            "column_bytes": 4 * count, "value_count": count, "first_value": first,
            "checksum16": wfdb_checksum(total), "min": vmin, "max": vmax,
            "invalid_sample_count": invalid}


def extract_record(row, download_dir, extracted_dir, keep_dat):
    rec = row["record"]
    hea = os.path.join(download_dir, "processed_data", rec + ".hea")
    dat = os.path.join(download_dir, "processed_data", rec + ".dat")
    col_dir = os.path.join(extracted_dir, SIGNAL)
    os.makedirs(col_dir, exist_ok=True)
    out = os.path.join(col_dir, rec + ".i32")
    prov_path = os.path.join(col_dir, rec + ".json")
    skip_path = os.path.join(col_dir, rec + ".skip")
    if sha256_file(hea) != row["hea_sha256"]:
        raise ValueError("header sha256 mismatch")
    hdr = parse_header(open(hea, encoding="ascii").read(), rec)
    try:
        col, sig = locate_signal(hdr)
    except ValueError as exc:
        with open(skip_path, "w", encoding="utf-8") as fh:
            fh.write(f"{rec}\t{exc}\n")
        log(f"skip record={rec} reason={exc}")
        return "skipped"
    if hdr["nsig"] != row["nsig"] or hdr["nsamp"] != row["nsamp"] or col != row["dv_column"]:
        raise ValueError("header layout disagrees with pinned table")
    size = os.path.getsize(dat)
    if size != row["dat_bytes"] or size != 4 * hdr["nsig"] * hdr["nsamp"]:
        raise ValueError(f"dat size {size} != pinned {row['dat_bytes']}")
    tmp = out + ".part"
    info = extract_column(dat, hdr["nsig"], col, hdr["nsamp"], tmp)
    if info["dat_sha256"] != row["dat_sha256"]:
        os.remove(tmp)
        raise ValueError("dat sha256 mismatch against SHA256SUMS.txt pin")
    if info["first_value"] != sig["init"]:
        os.remove(tmp)
        raise ValueError(f"first value {info['first_value']} != header init {sig['init']}")
    if info["checksum16"] != wfdb_checksum(sig["checksum"]):
        os.remove(tmp)
        raise ValueError(f"WFDB checksum {info['checksum16']} != header {sig['checksum']}")
    # every other channel's checksum is not computed (only one column is kept),
    # but the whole-file sha256 pins all of them.
    prov = {"record": rec, "dat_bytes": size, "nsig": hdr["nsig"], "nsamp": hdr["nsamp"],
            "column": col, "header_init": sig["init"], "header_checksum": sig["checksum"]}
    prov.update(info)
    os.replace(tmp, out)
    with open(prov_path + ".part", "w", encoding="utf-8") as fh:
        json.dump(prov, fh, sort_keys=True)
        fh.write("\n")
    os.replace(prov_path + ".part", prov_path)
    if not keep_dat:
        os.remove(dat)
    log(f"extracted record={rec} values={info['value_count']} min={info['min']} max={info['max']} "
        f"dat_deleted={not keep_dat}")
    return "ok"


def column_ok(row, extracted_dir):
    col_dir = os.path.join(extracted_dir, SIGNAL)
    rec = row["record"]
    if os.path.exists(os.path.join(col_dir, rec + ".skip")):
        return True
    out = os.path.join(col_dir, rec + ".i32")
    prov_path = os.path.join(col_dir, rec + ".json")
    if not (os.path.isfile(out) and os.path.isfile(prov_path)):
        return False
    try:
        prov = json.load(open(prov_path, encoding="utf-8"))
    except ValueError:
        return False
    return (prov.get("dat_sha256") == row["dat_sha256"]
            and os.path.getsize(out) == 4 * row["nsamp"]
            and prov.get("column_bytes") == 4 * row["nsamp"])


# ----------------------------------------------------------------- stats ----

def column_stats(vals):
    n = len(vals)
    zero = 0
    prev = vals[0]
    for v in vals[1:]:
        if v == prev:
            zero += 1
        prev = v
    return {
        "value_count": n, "min": min(vals), "max": max(vals),
        "distinct_values": len(set(vals)),
        "zero_delta_fraction": round(zero / max(1, n - 1), 9),
        "invalid_sample_count": vals.count(INVALID),
        "checksum16": wfdb_checksum(sum(vals)),
    }


def degenerate_reason(st):
    n = st["value_count"]
    if n < MIN_VALUES:
        return f"only {n} values"
    if st["distinct_values"] < MIN_DISTINCT_FRACTION * n:
        return f"distinct {st['distinct_values']} < {MIN_DISTINCT_FRACTION} * {n}"
    if st["zero_delta_fraction"] > MAX_ZERO_DELTA_FRACTION:
        return f"zero-delta fraction {st['zero_delta_fraction']}"
    if st["invalid_sample_count"] > MAX_INVALID_FRACTION * n:
        return f"{st['invalid_sample_count']} invalid samples"
    if st["max"] - st["min"] < MIN_RANGE_CODES:
        return f"range {st['max'] - st['min']} codes"
    return None


# ----------------------------------------------------------------- build ----

def cmd_build(args):
    table = load_table()
    col_dir = os.path.join(args.extracted_dir, SIGNAL)
    out_dir = os.path.join(args.samples_root, SERIES_ID)
    os.makedirs(out_dir, exist_ok=True)
    os.makedirs(os.path.dirname(args.index), exist_ok=True)
    os.makedirs(os.path.dirname(args.stats), exist_ok=True)
    for name in os.listdir(out_dir):
        if name.endswith(".bin"):
            os.remove(os.path.join(out_dir, name))
    rows_out = []
    skipped = []
    digests = set()
    for row in table:
        rec = row["record"]
        skip = os.path.join(col_dir, rec + ".skip")
        if os.path.exists(skip):
            skipped.append(open(skip, encoding="utf-8").read().strip())
            log(f"skip record={rec} (logged at download)")
            continue
        hea = os.path.join(args.download_dir, "processed_data", rec + ".hea")
        if sha256_file(hea) != row["hea_sha256"]:
            fail(f"{rec}: header sha256 mismatch")
        hdr = parse_header(open(hea, encoding="ascii").read(), rec)
        col, sig = locate_signal(hdr)
        prov = json.load(open(os.path.join(col_dir, rec + ".json"), encoding="utf-8"))
        if prov["dat_sha256"] != row["dat_sha256"] or prov["column"] != col or prov["nsamp"] != hdr["nsamp"]:
            fail(f"{rec}: provenance disagrees with header/pins")
        raw = open(os.path.join(col_dir, rec + ".i32"), "rb").read()
        if hashlib.sha256(raw).hexdigest() != prov["column_sha256"]:
            fail(f"{rec}: extracted column sha256 changed since download")
        a = array.array("i")
        a.frombytes(raw)
        if sys.byteorder != "little":
            a.byteswap()
        if len(a) != hdr["nsamp"]:
            fail(f"{rec}: {len(a)} values != nsamp {hdr['nsamp']}")
        if a[0] != sig["init"]:
            fail(f"{rec}: first value != header init")
        st = column_stats(a.tolist())
        if st["checksum16"] != wfdb_checksum(sig["checksum"]):
            fail(f"{rec}: WFDB checksum mismatch")
        reason = degenerate_reason(st)
        if reason:
            fail(f"{rec}: degenerate channel: {reason}")
        digest = hashlib.sha256(raw).hexdigest()
        if digest in digests:
            fail(f"{rec}: duplicate sample content")
        digests.add(digest)
        rel = os.path.join("samples", DATASET_ID, SERIES_ID, rec + ".bin")
        with open(os.path.join(args.data_root, rel), "wb") as fh:
            fh.write(raw)  # already canonical little-endian int32
        patient, session = rec.split("-")
        rows_out.append({
            "dataset_id": DATASET_ID, "series_id": SERIES_ID, "sample_path": rel,
            "numeric_kind": "int", "bit_width": 32, "endianness": "little",
            "element_size_bytes": 4, "sample_size_bytes": len(raw), "value_count": len(a),
            "record": rec, "patient": patient, "session": session,
            "source_signal": SIGNAL, "source_nsig": hdr["nsig"], "source_column": col,
            "sampling_hz": 500, "duration_s": round(len(a) / 500.0, 3),
            "gain_codes_per_mg": GAIN, "baseline": 0, "units": UNITS,
            "header_init": sig["init"], "header_checksum": sig["checksum"],
            "min": st["min"], "max": st["max"], "distinct_values": st["distinct_values"],
            "zero_delta_fraction": st["zero_delta_fraction"],
            "invalid_sample_count": st["invalid_sample_count"],
            "sample_sha256": digest, "source_dat_sha256": row["dat_sha256"],
        })
        log(f"sample record={rec} values={len(a)} min={st['min']} max={st['max']} "
            f"distinct={st['distinct_values']}")
    if not rows_out:
        fail("no samples")
    absmax = sorted(max(abs(r["min"]), abs(r["max"])) for r in rows_out)
    med_absmax = absmax[len(absmax) // 2]
    if med_absmax < MEDIAN_ABS_MAX_FLOOR:
        fail(f"median per-record max|value| {med_absmax} < 2^24: not a genuine 32-bit stream")
    with open(args.index + ".part", "w", encoding="utf-8") as fh:
        for r in rows_out:
            fh.write(json.dumps(r, sort_keys=True) + "\n")
    os.replace(args.index + ".part", args.index)
    counts = sorted(r["value_count"] for r in rows_out)
    stats = {
        "dataset_id": DATASET_ID, "series_id": SERIES_ID,
        "sample_count": len(rows_out),
        "patients": len({r["patient"] for r in rows_out}),
        "total_values": sum(counts), "total_size_bytes": 4 * sum(counts),
        "median_values": counts[len(counts) // 2],
        "min_values": counts[0], "max_values": counts[-1],
        "median_abs_max": med_absmax,
        "skipped_records": skipped,
    }
    with open(args.stats, "w", encoding="utf-8") as fh:
        json.dump(stats, fh, indent=2, sort_keys=True)
        fh.write("\n")
    log("build summary " + json.dumps(stats, sort_keys=True))


# ---------------------------------------------------------------- verify ----

def regex_header(text):
    """Independent header reader (regex over the whole text) used by verify."""
    body = [ln for ln in text.split("\n") if ln.strip() and not ln.lstrip().startswith("#")]
    m = re.match(r"^(\S+)\s+(\d+)\s+(\d+(?:\.\d+)?)\s+(\d+)", body[0])
    name, nsig, fs, nsamp = m.group(1), int(m.group(2)), m.group(3), int(m.group(4))
    pat = re.compile(r"^(\S+)\s+(\d+)\s+([0-9.]+)\((-?\d+)\)/(\S+)\s+(\d+)\s+(-?\d+)\s+(-?\d+)\s+(-?\d+)\s+(\d+)\s+(.+?)\s*$")
    sigs = []
    for ln in body[1:1 + nsig]:
        g = pat.match(ln)
        if not g:
            raise ValueError(f"unparsed signal line {ln!r}")
        sigs.append(g.groups())
    return name, nsig, fs, nsamp, sigs


def struct_column(path):
    vals = []
    with open(path, "rb") as fh:
        while True:
            buf = fh.read(4 * 1048576)
            if not buf:
                break
            vals.extend(struct.unpack("<%di" % (len(buf) // 4), buf))
    return vals


def struct_dat_column(path, nsig, col):
    vals = []
    fmt = "<%di" % nsig
    with open(path, "rb") as fh:
        while True:
            buf = fh.read(4 * nsig * 65536)
            if not buf:
                break
            vals.extend(fr[col] for fr in struct.iter_unpack(fmt, buf))
    return vals


def cmd_verify(args):
    import tomllib
    table = load_table()
    col_dir = os.path.join(args.extracted_dir, SIGNAL)
    manifest = tomllib.loads(open(args.manifest, encoding="utf-8").read())
    series = [s for s in manifest["series"] if s["id"] == SERIES_ID]
    if len(series) != 1 or len(manifest["series"]) != 1:
        fail("manifest must declare exactly the one series")
    series = series[0]
    index = [json.loads(ln) for ln in open(args.index, encoding="utf-8") if ln.strip()]
    by_rec = {r["record"]: r for r in index}
    if len(by_rec) != len(index):
        fail("duplicate records in index")
    expected = []
    for row in table:
        if os.path.exists(os.path.join(col_dir, row["record"] + ".skip")):
            continue
        expected.append(row["record"])
    if [r["record"] for r in index] != expected:
        fail(f"index records {len(index)} differ from expected {len(expected)}")
    out_dir = os.path.join(args.data_root, "samples", DATASET_ID, SERIES_ID)
    on_disk = sorted(n for n in os.listdir(out_dir))
    if on_disk != sorted(r + ".bin" for r in expected):
        fail("sample directory contents differ from index")
    total_bytes = 0
    total_vals = 0
    digests = set()
    absmax = []
    dat_checked = 0
    for row in table:
        rec = row["record"]
        if rec not in by_rec:
            continue
        ir = by_rec[rec]
        hea = os.path.join(args.download_dir, "processed_data", rec + ".hea")
        text = open(hea, "rb").read()
        if hashlib.sha256(text).hexdigest() != row["hea_sha256"]:
            fail(f"{rec}: header sha256")
        name, nsig, fs, nsamp, sigs = regex_header(text.decode("ascii"))
        cols = [i for i, g in enumerate(sigs) if g[10] == SIGNAL]
        if name != rec or fs != "500" or len(cols) != 1:
            fail(f"{rec}: header identity")
        col = cols[0]
        g = sigs[col]
        if (g[0], g[1], float(g[2]), int(g[3]), g[4], g[9]) != (rec + ".dat", "32", GAIN, 0, UNITS, "0"):
            fail(f"{rec}: patch_ACC_dv header fields {g}")
        init, chk = int(g[7]), int(g[8])
        sample_path = os.path.join(args.data_root, ir["sample_path"])
        if ir["sample_path"] != os.path.join("samples", DATASET_ID, SERIES_ID, rec + ".bin"):
            fail(f"{rec}: sample_path")
        vals = struct_column(sample_path)
        raw_col = open(os.path.join(col_dir, rec + ".i32"), "rb").read()
        raw_sample = open(sample_path, "rb").read()
        if raw_col != raw_sample:
            fail(f"{rec}: sample bytes differ from extracted column")
        prov = json.load(open(os.path.join(col_dir, rec + ".json"), encoding="utf-8"))
        if prov["dat_sha256"] != row["dat_sha256"] or prov["column"] != col:
            fail(f"{rec}: provenance")
        if hashlib.sha256(raw_sample).hexdigest() != prov["column_sha256"]:
            fail(f"{rec}: column sha256 vs provenance")
        dat = os.path.join(args.download_dir, "processed_data", rec + ".dat")
        if os.path.isfile(dat):  # only when SCG_RHC_KEEP_DAT=1 kept the source
            if sha256_file(dat) != row["dat_sha256"]:
                fail(f"{rec}: dat sha256")
            if struct_dat_column(dat, nsig, col) != vals:
                fail(f"{rec}: re-extraction from .dat differs")
            dat_checked += 1
        if len(vals) != nsamp or vals[0] != init:
            fail(f"{rec}: length/init")
        s = 0
        for v in vals:
            s += v
        if s % 65536 != chk % 65536:
            fail(f"{rec}: WFDB checksum")
        vmin, vmax = min(vals), max(vals)
        distinct = len(set(vals))
        zero = sum(1 for i in range(1, len(vals)) if vals[i] == vals[i - 1])
        inv = sum(1 for v in vals if v == INVALID)
        st = {"value_count": len(vals), "min": vmin, "max": vmax, "distinct_values": distinct,
              "zero_delta_fraction": round(zero / max(1, len(vals) - 1), 9),
              "invalid_sample_count": inv}
        reason = degenerate_reason(st)
        if reason:
            fail(f"{rec}: degenerate: {reason}")
        expect = {"dataset_id": DATASET_ID, "series_id": SERIES_ID, "numeric_kind": "int",
                  "bit_width": 32, "endianness": "little", "element_size_bytes": 4,
                  "sample_size_bytes": 4 * len(vals), "value_count": len(vals),
                  "source_column": col, "source_nsig": nsig, "header_init": init,
                  "header_checksum": chk, "min": vmin, "max": vmax,
                  "distinct_values": distinct, "zero_delta_fraction": st["zero_delta_fraction"],
                  "invalid_sample_count": inv, "sample_sha256": prov["column_sha256"],
                  "source_dat_sha256": row["dat_sha256"]}
        for k, v in expect.items():
            if ir.get(k) != v:
                fail(f"{rec}: index field {k}={ir.get(k)!r} expected {v!r}")
        if ir["sample_sha256"] in digests:
            fail(f"{rec}: duplicate sample")
        digests.add(ir["sample_sha256"])
        absmax.append(max(abs(vmin), abs(vmax)))
        total_bytes += 4 * len(vals)
        total_vals += len(vals)
        log(f"verified record={rec} values={len(vals)}")
    absmax.sort()
    if absmax[len(absmax) // 2] < MEDIAN_ABS_MAX_FLOOR:
        fail("median max|value| below 2^24")
    counts = sorted(r["value_count"] for r in index)
    median = counts[len(counts) // 2]
    if not (total_vals >= 10000 or total_bytes >= 100000) or median < 1000:
        fail("acceptance floors not met")
    if total_bytes > 1_000_000_000:
        fail("primary output exceeds 1 GB")
    if series["sample_count"] != len(index) or series["total_size_bytes"] != total_bytes:
        fail(f"manifest totals {series['sample_count']}/{series['total_size_bytes']} != "
             f"realized {len(index)}/{total_bytes}")
    stats = json.load(open(args.stats, encoding="utf-8"))
    if stats["sample_count"] != len(index) or stats["total_size_bytes"] != total_bytes:
        fail("stats file disagrees")
    log(f"verify ok samples={len(index)} values={total_vals} bytes={total_bytes} "
        f"median_values={median} dat_reextracted={dat_checked}")


# ------------------------------------------------------------ subcommands ----

def cmd_check_headers(args):
    table = load_table()
    for row in table:
        rec = row["record"]
        hea = os.path.join(args.download_dir, "processed_data", rec + ".hea")
        if not os.path.isfile(hea) or sha256_file(hea) != row["hea_sha256"]:
            fail(f"{rec}: header missing or sha256 mismatch")
        hdr = parse_header(open(hea, encoding="ascii").read(), rec)
        if hdr["nsig"] != row["nsig"] or hdr["nsamp"] != row["nsamp"]:
            fail(f"{rec}: header nsig/nsamp disagree with pinned table")
        try:
            col, _ = locate_signal(hdr)
            if col != row["dv_column"]:
                fail(f"{rec}: {SIGNAL} column {col} != pinned {row['dv_column']}")
        except ValueError as exc:
            log(f"note record={rec} will be skipped: {exc}")
    log(f"headers_ok records={len(table)}")


def cmd_extract(args):
    table = {r["record"]: r for r in load_table()}
    row = table.get(args.record)
    if row is None:
        fail(f"unknown record {args.record}")
    try:
        extract_record(row, args.download_dir, args.extracted_dir, args.keep_dat)
    except (ValueError, OSError) as exc:
        dat = os.path.join(args.download_dir, "processed_data", args.record + ".dat")
        if "sha256" in str(exc) and os.path.exists(dat):
            os.remove(dat)
        fail(f"{args.record}: {exc}")


def cmd_pending(args):
    table = load_table()
    todo = [r for r in table if not column_ok(r, args.extracted_dir)]
    todo.sort(key=lambda r: -r["dat_bytes"])  # largest first: better parallel makespan
    with open(args.out, "w", encoding="utf-8") as fh:
        for r in todo:
            fh.write(f"{r['record']}\t{r['dat_bytes']}\n")
    log(f"pending records={len(todo)} bytes={sum(r['dat_bytes'] for r in todo)}")


def cmd_selftest(_args):
    with tempfile.TemporaryDirectory() as tmp:
        rec = "TRM001-RHC1"
        nsig, n = 5, 3001
        import random
        rnd = random.Random(7)
        cols = [[rnd.randint(-2**31 + 1, 2**31 - 1) for _ in range(n)] for _ in range(nsig)]
        cols[2] = [98000000 + int(2000000 * ((i % 500) / 500.0)) + rnd.randint(-5000, 5000) for i in range(n)]
        names = ["patch_ECG", "patch_ACC_lat", "patch_ACC_dv", "RHC_pressure", "ECG lead II"]
        units = ["mV", "mg", "mg", "mmHg", "mV"]
        frames = b"".join(struct.pack("<%di" % nsig, *[cols[c][i] for c in range(nsig)]) for i in range(n))
        os.makedirs(os.path.join(tmp, "processed_data"))
        dat = os.path.join(tmp, "processed_data", rec + ".dat")
        open(dat, "wb").write(frames)
        lines = [f"{rec} {nsig} 500 {n} 10:00:00"]
        for c in range(nsig):
            lines.append(f"{rec}.dat 32 100000.0(0)/{units[c]} 32 0 {cols[c][0]} "
                         f"{sum(cols[c]) & 0xFFFF} 0 {names[c]}")
        text = "\n".join(lines) + "\n"
        hea = os.path.join(tmp, "processed_data", rec + ".hea")
        open(hea, "w").write(text)
        hdr = parse_header(text, rec)
        col, sig = locate_signal(hdr)
        assert col == 2 and sig["init"] == cols[2][0]
        rname, rnsig, rfs, rn, rsigs = regex_header(text)
        assert (rname, rnsig, rfs, rn) == (rec, nsig, "500", n) and rsigs[4][10] == "ECG lead II"
        row = {"record": rec, "nsig": nsig, "nsamp": n, "dv_column": 2,
               "dat_bytes": len(frames), "dat_sha256": hashlib.sha256(frames).hexdigest(),
               "hea_bytes": len(text), "hea_sha256": hashlib.sha256(text.encode()).hexdigest()}
        ext = os.path.join(tmp, "ext")
        assert extract_record(row, tmp, ext, keep_dat=True) == "ok"
        out = open(os.path.join(ext, SIGNAL, rec + ".i32"), "rb").read()
        assert out == struct.pack("<%di" % n, *cols[2])
        assert struct_dat_column(dat, nsig, 2) == cols[2] == struct_column(os.path.join(ext, SIGNAL, rec + ".i32"))
        assert column_ok(row, ext)
        assert degenerate_reason(column_stats(cols[2])) is None
        assert degenerate_reason(column_stats([5] * 2000)) is not None
        # wrong sha must be rejected
        bad = dict(row, dat_sha256="0" * 64)
        try:
            extract_record(bad, tmp, os.path.join(tmp, "ext2"), keep_dat=True)
            raise AssertionError("sha mismatch accepted")
        except ValueError:
            pass
        # corrupted checksum must be rejected
        text_bad = text.replace(f" {sum(cols[2]) & 0xFFFF} 0 patch_ACC_dv", f" {(sum(cols[2]) + 1) & 0xFFFF} 0 patch_ACC_dv")
        open(hea, "w").write(text_bad)
        try:
            extract_record(dict(row, hea_sha256=hashlib.sha256(text_bad.encode()).hexdigest()),
                           tmp, os.path.join(tmp, "ext3"), keep_dat=True)
            raise AssertionError("checksum mismatch accepted")
        except ValueError:
            pass
        # wrong format / missing signal must be refused by locate_signal
        for t in (text.replace("32 100000.0(0)/mg 32 0 98", "16 100000.0(0)/mg 32 0 98"),
                  text.replace("patch_ACC_dv", "patch_ACC_xx")):
            try:
                locate_signal(parse_header(t, rec))
                raise AssertionError("bad header accepted")
            except ValueError:
                pass
        # missing signal -> logged skip
        text_skip = text.replace("patch_ACC_dv", "patch_ACC_xx")
        open(hea, "w").write(text_skip)
        r2 = dict(row, hea_sha256=hashlib.sha256(text_skip.encode()).hexdigest())
        assert extract_record(r2, tmp, os.path.join(tmp, "ext4"), keep_dat=True) == "skipped"
    log("selftest ok")


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("selftest")
    p = sub.add_parser("check-headers")
    p.add_argument("--download-dir", required=True)
    p = sub.add_parser("extract")
    p.add_argument("--record", required=True)
    p.add_argument("--download-dir", required=True)
    p.add_argument("--extracted-dir", required=True)
    p.add_argument("--keep-dat", action="store_true")
    p = sub.add_parser("pending")
    p.add_argument("--extracted-dir", required=True)
    p.add_argument("--out", required=True)
    for name in ("build", "verify"):
        p = sub.add_parser(name)
        p.add_argument("--download-dir", required=True)
        p.add_argument("--extracted-dir", required=True)
        p.add_argument("--samples-root", required=True)
        p.add_argument("--index", required=True)
        p.add_argument("--stats", required=True)
        p.add_argument("--data-root", required=True)
        if name == "verify":
            p.add_argument("--manifest", required=True)
    args = ap.parse_args()
    {"selftest": cmd_selftest, "check-headers": cmd_check_headers, "extract": cmd_extract,
     "pending": cmd_pending, "build": cmd_build, "verify": cmd_verify}[args.cmd](args)


if __name__ == "__main__":
    main()
