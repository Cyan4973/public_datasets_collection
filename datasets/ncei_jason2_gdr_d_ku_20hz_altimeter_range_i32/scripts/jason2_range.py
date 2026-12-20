#!/usr/bin/env python3
"""Jason-2 GDR-D 20 Hz Ku-band altimeter range (range_20hz_ku) recipe helper.

Pure standard library.  Network I/O is done by the shell scripts with curl;
this module only parses what curl fetched.

Subcommands
  selftest                       synthetic CDF-1/CDF-2 header + extraction + policy tests
  discover-select --lists DIR    choose cycles/passes from saved directory listings
  check-header --prefix F --name N --cycle C --pass P [--out-hdr H]
                                 parse a fetched header prefix; exit 3 if truncated;
                                 prints "begin vsize header_len n_time"
  check-range --hdr H --data D --name N --cycle C --pass P
                                 validate a fetched range_20hz_ku byte range
  build / verify --sources S --downloads D --data-root R --manifest M
"""
import argparse
import array
import hashlib
import json
import os
import re
import struct
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import nc3hdr  # noqa: E402

DATASET_ID = "ncei_jason2_gdr_d_ku_20hz_altimeter_range_i32"
SERIES_ID = "jason2_gdr_d_range_20hz_ku_i32"
VAR = "range_20hz_ku"
FILL = 2147483647
MAX_FILL_FRACTION = 0.80      # passes with more fill than this are dropped (build and verify)
MIN_VALID_VALUES = 1000       # passes with fewer valid 20 Hz ranges are dropped
CYCLE_MIN, CYCLE_MAX = 1, 303  # original reference-mission repeat orbit (GDR-D files)
N_CYCLES = 3
PASSES_PER_CYCLE = 254
NAME_RE = re.compile(r"^JA2_GPN_2PdP(\d{3})_(\d{3})_(\d{8})_(\d{6})_(\d{8})_(\d{6})\.nc$")
# Plausible stored counts: range = 1,300,000 m + v * 1e-4 m must lie in 1,250..1,450 km
VALID_LO, VALID_HI = -500_000_000, 1_500_000_000

EXPECTED_GATTS = {
    "Conventions": "CF-1.1",
    "title": "GDR - Standard dataset",
    "institution": "CNES",
    "source": "radar altimeter",
    "processing_center": "SALP",
    "mission_name": "OSTM/Jason-2",
    "altimeter_sensor_name": "Poseidon-3",
}
EXPECTED_VATTS = {
    "_FillValue": [FILL],
    "long_name": "20 Hz Ku band corrected altimeter range",
    "standard_name": "altimeter_range",
    "units": "m",
    "add_offset": [1300000.0],
    "scale_factor": [0.0001],
}


def die(msg, code=1):
    print("ERROR: " + msg, file=sys.stderr)
    sys.exit(code)


def stem(name):
    return name[:-3] if name.endswith(".nc") else name


# ------------------------------------------------------------------ header validation
def validate_header(h, name, cycle, pas):
    """Return dict(begin, vsize, n_time, header_len, references) or raise ValueError."""
    m = NAME_RE.match(name)
    if not m:
        raise ValueError("filename %s is not a GDR-D (2PdP) pass file name" % name)
    if int(m.group(1)) != int(cycle) or int(m.group(2)) != int(pas):
        raise ValueError("filename cycle/pass mismatch for %s" % name)
    if h["version"] not in (1, 2):  # archive files are CDF-1; CDF-2 has the same data layout
        raise ValueError("expected netCDF classic CDF-1/CDF-2, got version %d" % h["version"])
    g = h["gatts"]
    for k, v in EXPECTED_GATTS.items():
        if g.get(k) != v:
            raise ValueError("global attribute %s=%r, expected %r" % (k, g.get(k), v))
    if g.get("cycle_number") != [int(cycle)] or g.get("pass_number") != [int(pas)]:
        raise ValueError("cycle_number/pass_number attributes %r/%r do not match %s/%s"
                         % (g.get("cycle_number"), g.get("pass_number"), cycle, pas))
    dims = dict(h["dims"])
    if dims.get("meas_ind") != 20:
        raise ValueError("meas_ind dimension %r != 20" % dims.get("meas_ind"))
    v = h["vars"].get(VAR)
    if v is None:
        raise ValueError("variable %s missing" % VAR)
    if v["dims"] != ["time", "meas_ind"] or v["type_name"] != "int" or v["is_record"]:
        raise ValueError("unexpected %s layout dims=%r type=%s record=%s"
                         % (VAR, v["dims"], v["type_name"], v["is_record"]))
    for k, ev in EXPECTED_VATTS.items():
        if v["attrs"].get(k) != ev:
            raise ValueError("%s attribute %s=%r, expected %r" % (VAR, k, v["attrs"].get(k), ev))
    n_time = v["shape"][0]
    if n_time <= 0:
        raise ValueError("time dimension is %d" % n_time)
    if v["vsize"] != n_time * 20 * 4:
        raise ValueError("vsize %d != time*20*4 = %d" % (v["vsize"], n_time * 80))
    if v["begin"] < h["header_len"]:
        raise ValueError("begin %d inside header (%d)" % (v["begin"], h["header_len"]))
    # no other variable may overlap the block
    lo, hi = v["begin"], v["begin"] + v["vsize"]
    for o in h["vars"].values():
        if o["name"] == VAR or o["is_record"]:
            continue
        if o["begin"] < hi and lo < o["begin"] + o["vsize"]:
            raise ValueError("variable %s overlaps %s" % (o["name"], VAR))
    return {"begin": v["begin"], "vsize": v["vsize"], "n_time": n_time,
            "header_len": h["header_len"], "references": g.get("references", "")}


def decode_be_i32(data, n_expected):
    if len(data) != n_expected * 4:
        raise ValueError("range block is %d bytes, expected %d" % (len(data), n_expected * 4))
    return list(struct.unpack(">%di" % n_expected, data))


def sample_stats(vals):
    n = len(vals)
    valid = [x for x in vals if x != FILL]
    nf = n - len(valid)
    st = {"value_count": n, "fill_count": nf, "fill_fraction": round(nf / n, 6) if n else 1.0,
          "valid_count": len(valid)}
    if valid:
        st["valid_min"] = min(valid)
        st["valid_max"] = max(valid)
        st["distinct_valid"] = len(set(valid))
        mean = sum(valid) / len(valid)
        st["valid_mean"] = round(mean, 3)
        st["valid_std"] = round((sum((x - mean) ** 2 for x in valid) / len(valid)) ** 0.5, 3)
        d = sorted(abs(valid[i + 1] - valid[i]) for i in range(len(valid) - 1))
        st["median_abs_delta_valid"] = d[len(d) // 2] if d else 0
        bad = [x for x in valid if not (VALID_LO <= x <= VALID_HI)]
        st["implausible_count"] = len(bad)
    return st


def keep_decision(st):
    """Shared drop rule (build and verify).  Returns (keep, reason)."""
    if st["fill_fraction"] > MAX_FILL_FRACTION:
        return False, "fill_fraction %.4f > %.2f" % (st["fill_fraction"], MAX_FILL_FRACTION)
    if st["valid_count"] < MIN_VALID_VALUES:
        return False, "valid_count %d < %d" % (st["valid_count"], MIN_VALID_VALUES)
    return True, ""


def check_kept_sample(st, label):
    """Degeneracy checks for a kept sample; raise ValueError."""
    if st.get("implausible_count", 0):
        raise ValueError("%s: %d implausible non-fill values" % (label, st["implausible_count"]))
    if st["distinct_valid"] < 500:
        raise ValueError("%s: only %d distinct valid values" % (label, st["distinct_valid"]))
    if st["valid_std"] <= 0 or st["valid_min"] == st["valid_max"]:
        raise ValueError("%s: constant valid values" % label)
    if st["median_abs_delta_valid"] <= 0:
        raise ValueError("%s: median |delta| is zero" % label)


# ------------------------------------------------------------------ sources
def read_sources(path):
    rows = []
    with open(path) as f:
        hdr = f.readline().rstrip("\n").split("\t")
        for line in f:
            if not line.strip():
                continue
            rows.append(dict(zip(hdr, line.rstrip("\n").split("\t"))))
    want = ["cycle", "pass", "filename", "size", "etag", "last_modified", "sha256_header", "sha256_range"]
    if hdr != want:
        die("sources.tsv header %r != %r" % (hdr, want))
    names = [r["filename"] for r in rows]
    if len(set(names)) != len(names):
        die("duplicate filenames in sources.tsv")
    return rows


def local_paths(downloads, name):
    s = stem(name)
    return (os.path.join(downloads, "hdr", s + ".hdr"),
            os.path.join(downloads, "ku20", s + "." + VAR + ".be"))


def sha256_bytes(b):
    return hashlib.sha256(b).hexdigest()


def load_and_check(row, downloads):
    """Read local header + range block for one source row, validate pins; return (meta, raw_be)."""
    hp, dp = local_paths(downloads, row["filename"])
    with open(hp, "rb") as f:
        hb = f.read()
    with open(dp, "rb") as f:
        db = f.read()
    if row["sha256_header"] not in ("", "-") and sha256_bytes(hb) != row["sha256_header"]:
        raise ValueError("%s: header sha256 mismatch with pin" % row["filename"])
    if row["sha256_range"] not in ("", "-") and sha256_bytes(db) != row["sha256_range"]:
        raise ValueError("%s: range sha256 mismatch with pin" % row["filename"])
    h = nc3hdr.parse_header(hb)
    if h["header_len"] != len(hb):
        raise ValueError("%s: stored header has %d bytes but parses to %d" % (row["filename"], len(hb), h["header_len"]))
    meta = validate_header(h, row["filename"], row["cycle"], row["pass"])
    if meta["begin"] + meta["vsize"] > int(row["size"]):
        raise ValueError("%s: block end beyond pinned file size" % row["filename"])
    if len(db) != meta["vsize"]:
        raise ValueError("%s: range block %d bytes != vsize %d" % (row["filename"], len(db), meta["vsize"]))
    meta["sha256_header"] = sha256_bytes(hb)
    meta["sha256_range"] = sha256_bytes(db)
    return meta, db


# ------------------------------------------------------------------ manifest helpers
def manifest_series_totals(path):
    txt = open(path).read()
    sc = re.findall(r"^sample_count\s*=\s*(\d+)", txt, re.M)
    tb = re.findall(r"^total_size_bytes\s*=\s*(\d+)", txt, re.M)
    if len(sc) != 1 or len(tb) != 1:
        die("manifest must have exactly one sample_count and total_size_bytes")
    return int(sc[0]), int(tb[0])


# ------------------------------------------------------------------ commands
def cmd_discover_select(a):
    cycles = {}
    for fn in sorted(os.listdir(a.lists)):
        if not fn.endswith(".html"):
            continue
        c = int(fn[:-5])
        if not (CYCLE_MIN <= c <= CYCLE_MAX):
            continue
        txt = open(os.path.join(a.lists, fn), encoding="utf-8", errors="replace").read()
        names = sorted(set(re.findall(r"JA2_GPN_2PdP\d{3}_\d{3}_\d{8}_\d{6}_\d{8}_\d{6}\.nc", txt)))
        others = set(re.findall(r"JA2_[A-Za-z0-9_]+\.nc", txt)) - set(names)
        if others:
            die("cycle %03d listing has non-GDR-D files: %s" % (c, sorted(others)[:3]))
        byp = {}
        for n in names:
            m = NAME_RE.match(n)
            if int(m.group(1)) != c:
                die("listing of cycle %03d contains %s" % (c, n))
            byp.setdefault(int(m.group(2)), []).append(n)
        if any(len(v) != 1 for v in byp.values()):
            die("cycle %03d has duplicate pass files" % c)
        if sorted(byp) == list(range(1, PASSES_PER_CYCLE + 1)):
            cycles[c] = byp
    cand = sorted(cycles)
    if len(cand) < N_CYCLES:
        die("only %d complete cycles found" % len(cand))
    print("complete cycles in %d..%d: %d" % (CYCLE_MIN, CYCLE_MAX, len(cand)), file=sys.stderr)
    chosen = [cand[round(k * (len(cand) - 1) / (N_CYCLES - 1))] for k in range(N_CYCLES)]
    print("chosen cycles: %s" % chosen, file=sys.stderr)
    for c in chosen:
        for p in range(1, PASSES_PER_CYCLE + 1):
            print("%03d\t%03d\t%s" % (c, p, cycles[c][p][0]))


def cmd_check_header(a):
    buf = open(a.prefix, "rb").read()
    try:
        h = nc3hdr.parse_header(buf)
    except nc3hdr.Truncated:
        sys.exit(3)
    except ValueError as e:
        die("%s: %s" % (a.name, e))
    try:
        meta = validate_header(h, a.name, a.cycle, getattr(a, "pass"))
    except ValueError as e:
        die("%s: %s" % (a.name, e))
    if a.out_hdr:
        tmp = a.out_hdr + ".tmp"
        with open(tmp, "wb") as f:
            f.write(buf[:meta["header_len"]])
        os.replace(tmp, a.out_hdr)
    print("%d %d %d %d" % (meta["begin"], meta["vsize"], meta["header_len"], meta["n_time"]))


def cmd_check_range(a):
    hb = open(a.hdr, "rb").read()
    try:
        h = nc3hdr.parse_header(hb)
        meta = validate_header(h, a.name, a.cycle, getattr(a, "pass"))
        db = open(a.data, "rb").read()
        vals = decode_be_i32(db, meta["n_time"] * 20)
        st = sample_stats(vals)
        if st["valid_count"] and st["implausible_count"]:
            raise ValueError("%d implausible non-fill values" % st["implausible_count"])
    except (ValueError, nc3hdr.Truncated) as e:
        die("%s: %s" % (a.name, e))
    keep, why = keep_decision(st)
    print("ok %s sha256_header=%s sha256_range=%s n_time=%d fill_fraction=%.4f %s references=%s"
          % (a.name, sha256_bytes(hb), sha256_bytes(db), meta["n_time"], st["fill_fraction"],
             "keep" if keep else "drop(" + why.replace(" ", "_") + ")",
             meta["references"].replace(" ", "_")))


def _process_all(a, mode):
    rows = read_sources(a.sources)
    dr = a.data_root
    sample_dir = os.path.join(dr, "samples", DATASET_ID, SERIES_ID)
    index_path = os.path.join(dr, "index", DATASET_ID, "samples.jsonl")
    filt_path = os.path.join(dr, "filtered", DATASET_ID, "ingest_stats.json")
    if mode == "build":
        os.makedirs(sample_dir, exist_ok=True)
        for fn in os.listdir(sample_dir):
            if fn.endswith(".i32"):
                os.remove(os.path.join(sample_dir, fn))
        os.makedirs(os.path.dirname(index_path), exist_ok=True)
        os.makedirs(os.path.dirname(filt_path), exist_ok=True)
    index_rows, dropped, refs, seen = [], [], {}, {}
    for row in rows:
        meta, db = load_and_check(row, a.downloads)
        n = meta["n_time"] * 20
        if mode == "build":
            vals = decode_be_i32(db, n)
            le = struct.pack("<%di" % n, *vals)
        else:
            # independent path: array module + byteswap, own fill/stat pass
            arr = array.array("i")
            if arr.itemsize != 4:
                die("array('i') is not 32-bit here")
            arr.frombytes(db)
            if sys.byteorder == "little":
                arr.byteswap()
            vals = arr.tolist()
            le_arr = array.array("i", vals)
            if sys.byteorder == "big":
                le_arr.byteswap()
            le = le_arr.tobytes()
        st = sample_stats(vals)
        keep, why = keep_decision(st)
        refs[meta["references"]] = refs.get(meta["references"], 0) + 1
        label = "c%s_p%s" % (row["cycle"], row["pass"])
        if not keep:
            dropped.append({"source_file": row["filename"], "reason": why,
                            "fill_fraction": st["fill_fraction"], "value_count": n})
            continue
        check_kept_sample(st, label)
        rel = os.path.join("samples", DATASET_ID, SERIES_ID, label + ".i32")
        path = os.path.join(dr, rel)
        if mode == "build":
            with open(path + ".tmp", "wb") as f:
                f.write(le)
            os.replace(path + ".tmp", path)
        else:
            with open(path, "rb") as f:
                got = f.read()
            if got != le:
                die("%s: sample bytes differ from independent re-derivation" % rel)
        h = sha256_bytes(le)
        if h in seen:
            die("%s duplicates %s" % (label, seen[h]))
        seen[h] = label
        ir = {"dataset_id": DATASET_ID, "series_id": SERIES_ID, "sample_path": rel,
              "numeric_kind": "int", "bit_width": 32, "endianness": "little",
              "element_size_bytes": 4, "sample_size_bytes": len(le), "value_count": n,
              "shape": [meta["n_time"], 20], "cycle": int(row["cycle"]), "pass": int(row["pass"]),
              "source_file": row["filename"], "source_begin": meta["begin"], "source_vsize": meta["vsize"],
              "source_sha256_range": meta["sha256_range"], "sha256": h}
        for k in ("fill_count", "fill_fraction", "valid_count", "valid_min", "valid_max",
                  "distinct_valid", "valid_mean", "valid_std", "median_abs_delta_valid"):
            ir[k] = st[k]
        index_rows.append(ir)
    total_bytes = sum(r["sample_size_bytes"] for r in index_rows)
    total_vals = sum(r["value_count"] for r in index_rows)
    total_fill = sum(r["fill_count"] for r in index_rows)
    sizes = sorted(r["value_count"] for r in index_rows)
    summary = {"dataset_id": DATASET_ID, "sources": len(rows), "samples": len(index_rows),
               "dropped": dropped, "total_values": total_vals, "total_bytes": total_bytes,
               "fill_fraction_overall": round(total_fill / total_vals, 6) if total_vals else None,
               "median_sample_values": sizes[len(sizes) // 2] if sizes else 0,
               "min_sample_values": sizes[0] if sizes else 0, "max_sample_values": sizes[-1] if sizes else 0,
               "valid_min": min(r["valid_min"] for r in index_rows) if index_rows else None,
               "valid_max": max(r["valid_max"] for r in index_rows) if index_rows else None,
               "references_attribute_counts": refs,
               "cycles": sorted({r["cycle"] for r in index_rows})}
    if len(index_rows) < 20:
        die("only %d samples kept" % len(index_rows))
    if summary["median_sample_values"] < 1000:
        die("median sample below 1000 values")
    if total_bytes > 1_000_000_000:
        die("primary output exceeds 1 GB")
    msc, mtb = manifest_series_totals(a.manifest)
    if mode == "build":
        with open(index_path + ".tmp", "w") as f:
            for r in index_rows:
                f.write(json.dumps(r, sort_keys=True) + "\n")
        os.replace(index_path + ".tmp", index_path)
        with open(filt_path, "w") as f:
            json.dump(summary, f, indent=1, sort_keys=True)
        if (msc, mtb) != (len(index_rows), total_bytes):
            print("WARNING: manifest sample_count/total_size_bytes %d/%d != realized %d/%d"
                  % (msc, mtb, len(index_rows), total_bytes))
    else:
        got = [json.loads(l) for l in open(index_path) if l.strip()]
        if len(got) != len(index_rows):
            die("index has %d rows, expected %d" % (len(got), len(index_rows)))
        for g, e in zip(got, index_rows):
            for k, v in e.items():
                gv = g.get(k)
                if isinstance(v, float):
                    if gv is None or abs(gv - v) > 1e-3 * max(1.0, abs(v)):
                        die("index mismatch %s %s: %r vs %r" % (e["sample_path"], k, gv, v))
                elif gv != v:
                    die("index mismatch %s %s: %r vs %r" % (e["sample_path"], k, gv, v))
        on_disk = sorted(fn for fn in os.listdir(sample_dir) if fn.endswith(".i32"))
        if on_disk != sorted(os.path.basename(r["sample_path"]) for r in index_rows):
            die("sample directory contents differ from expected sample set")
        if (msc, mtb) != (len(index_rows), total_bytes):
            die("manifest sample_count/total_size_bytes %d/%d != realized %d/%d"
                % (msc, mtb, len(index_rows), total_bytes))
    print(json.dumps({k: v for k, v in summary.items() if k != "dropped"}, sort_keys=True))
    print("dropped %d passes: %s" % (len(dropped), [d["source_file"] + " " + d["reason"] for d in dropped]))
    print("%s ok: %d samples, %d values, %d bytes" % (mode, len(index_rows), total_vals, total_bytes))


# ------------------------------------------------------------------ selftest
def cmd_selftest(_a):
    import random
    rnd = random.Random(7)
    for version in (1, 2):
        nt = 37
        vals = [rnd.randrange(390_000_000, 560_000_000) for _ in range(nt * 20)]
        for i in range(100, 260):
            vals[i] = FILL
        data = struct.pack(">%di" % len(vals), *vals)
        lat = struct.pack(">%di" % (nt * 20), *range(nt * 20))
        gatts = {k: (2, v) for k, v in EXPECTED_GATTS.items()}
        gatts["cycle_number"] = (4, [100])
        gatts["pass_number"] = (4, [50])
        gatts["references"] = (2, "L1 library=V3.1, L2 library=V4.2")
        gatts["ellipsoid_axis"] = (6, [6378136.3])
        vatts = {"_FillValue": (4, [FILL]), "long_name": (2, EXPECTED_VATTS["long_name"]),
                 "standard_name": (2, "altimeter_range"), "units": (2, "m"),
                 "add_offset": (6, [1300000.0]), "scale_factor": (6, [0.0001]), "odd": (2, "abc")}
        variables = [("lat_20hz", [0, 1], {"units": (2, "deg")}, 4, lat),
                     ("flag", [0], {}, 1, bytes(nt)),
                     (VAR, [0, 1], vatts, 4, data)]
        blob, begins = nc3hdr.write_synthetic(version, [("time", nt), ("meas_ind", 20)], gatts, variables)
        h = nc3hdr.parse_header(blob)
        assert h["version"] == version
        assert h["dims"] == [("time", nt), ("meas_ind", 20)]
        assert h["gatts"]["ellipsoid_axis"] == [6378136.3]
        v = h["vars"][VAR]
        assert v["begin"] == begins[2] and v["vsize"] == nt * 80, (v, begins)
        assert h["vars"]["flag"]["vsize"] == 40  # 37 bytes padded to 4
        name = "JA2_GPN_2PdP100_050_20110322_144839_20110322_154452.nc"
        meta = validate_header(h, name, "100", "050")
        got = decode_be_i32(blob[meta["begin"]:meta["begin"] + meta["vsize"]], nt * 20)
        assert got == vals
        st = sample_stats(got)
        assert st["fill_count"] == 160 and st["valid_count"] == nt * 20 - 160
        assert keep_decision(st)[0] is False  # 580 valid < MIN_VALID_VALUES
        # truncation is detected at every cut inside the header
        for cut in range(0, h["header_len"], 7):
            try:
                nc3hdr.parse_header(blob[:cut])
            except nc3hdr.Truncated:
                continue
            raise AssertionError("truncation at %d not detected" % cut)
        # wrong version / magic / attributes rejected
        for bad in (b"CDF\x05" + blob[4:], b"HDF\x01" + blob[4:]):
            try:
                nc3hdr.parse_header(bad)
                raise AssertionError("bad magic accepted")
            except ValueError:
                pass
        for bad_name, c, p in (("JA2_GPN_2PfP100_050_20110322_144839_20110322_154452.nc", "100", "050"),
                               (name, "101", "050"), (name, "100", "051")):
            try:
                validate_header(h, bad_name, c, p)
                raise AssertionError("bad name/cycle accepted")
            except ValueError:
                pass
    # a different fill pattern: mostly fill -> dropped; good -> kept and checked
    good = [400_000_000 + 37 * i + rnd.randrange(-3000, 3000) for i in range(4000)]
    st = sample_stats(good)
    assert keep_decision(st)[0] and st["fill_fraction"] == 0
    check_kept_sample(st, "synthetic")
    mostly = [FILL] * 4000 + good[:900]
    assert keep_decision(sample_stats(mostly))[0] is False
    edge = [FILL] * 8000 + good[:2000]          # exactly 0.80 fill -> kept
    assert keep_decision(sample_stats(edge))[0] is True
    try:
        check_kept_sample(sample_stats([5] * 3000), "const")
        raise AssertionError("constant accepted")
    except ValueError:
        pass
    # LE re-encoding of both paths agrees
    arr = array.array("i", good)
    if sys.byteorder == "big":
        arr.byteswap()
    assert arr.tobytes() == struct.pack("<%di" % len(good), *good)
    print("selftest ok")


def main():
    ap = argparse.ArgumentParser()
    sp = ap.add_subparsers(dest="cmd", required=True)
    sp.add_parser("selftest")
    p = sp.add_parser("discover-select")
    p.add_argument("--lists", required=True)
    p = sp.add_parser("check-header")
    p.add_argument("--prefix", required=True)
    p.add_argument("--name", required=True)
    p.add_argument("--cycle", required=True)
    p.add_argument("--pass", required=True)
    p.add_argument("--out-hdr")
    p = sp.add_parser("check-range")
    for k in ("--hdr", "--data", "--name", "--cycle", "--pass"):
        p.add_argument(k, required=True)
    for c in ("build", "verify"):
        p = sp.add_parser(c)
        for k in ("--sources", "--downloads", "--data-root", "--manifest"):
            p.add_argument(k, required=True)
    a = ap.parse_args()
    if a.cmd == "selftest":
        cmd_selftest(a)
    elif a.cmd == "discover-select":
        cmd_discover_select(a)
    elif a.cmd == "check-header":
        cmd_check_header(a)
    elif a.cmd == "check-range":
        cmd_check_range(a)
    else:
        _process_all(a, a.cmd)


if __name__ == "__main__":
    main()
