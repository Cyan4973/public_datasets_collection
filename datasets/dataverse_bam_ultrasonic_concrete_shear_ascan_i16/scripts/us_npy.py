#!/usr/bin/env python3
"""BAM low-frequency ultrasonic pulse-echo shear-wave A-scans (Pk401, Pk266, Pk050).

Pure standard library. Subcommands:
  selftest                                  synthetic NPY round trip + negative cases
  check-meta <json> <sources.tsv> <spec>    Dataverse v1.1 JSON: release, CC0, pinned files
  check-file <path> <kind>                  NPY header / coordinate vector checks
  build <sources.tsv> <download_dir> <data_root> <dataset_id>

The source is a NumPy v1 '<f8' C-order array of shape (201, 81, 4000) holding
16-bit signed DAQ codes as float64. data[ix, iy, :] is the A-scan at
X = 10*ix mm, Y = 10*iy mm. Only ix 7..193 and iy 5..75 are measured points;
the rest are zero-filled padding vectors. One output sample per measured Y
line (the depositor's CSV unit): the 187 A-scans of that line in ascending X,
each 4000 int16 codes, little-endian.
"""
import ast
import collections
import hashlib
import json
import math
import os
import struct
import sys
import tempfile
from array import array

SHAPE = (201, 81, 4000)
X_REAL = (7, 193)    # inclusive index range of measured X points (70..1930 mm)
Y_REAL = (5, 75)     # inclusive index range of measured Y points (50..750 mm)
GRID_MM = 10
DATA_OFFSET = 128    # NPY v1 header length of the pinned files
MIN_DISTINCT = 64    # dead-A-scan rule (build and verify): >= 64 distinct codes
MAX_MODE_FRAC = 0.5  # ... and no single code on more than half of the samples

SPECIMENS = {
    # spec: (DOI suffix, DAQ named in the deposit description, series id)
    "pk401": ("0HHJFF", "USB-6361", "pk401_shear_rot00_ascan_codes_i16"),
    "pk266": ("NUU0WZ", "USB-6316", "pk266_shear_rot00_ascan_codes_i16"),
    "pk050": ("9EID5D", "USB-6316", "pk050_shear_rot00_ascan_codes_i16"),
}
DESCRIPTION_TOKENS = ["M2502", "2 MS/s", "4000 samples", "2000 mV", "16-bit", "187", "71"]


class Fatal(Exception):
    pass


def die(msg):
    print("FATAL: " + msg, file=sys.stderr)
    sys.exit(1)


# ---------------------------------------------------------------- NPY header
def read_npy_header(fh):
    magic = fh.read(6)
    if magic != b"\x93NUMPY":
        raise Fatal("not an NPY file")
    major, minor = fh.read(2)
    if (major, minor) != (1, 0):
        raise Fatal("NPY version %d.%d, expected 1.0" % (major, minor))
    (hlen,) = struct.unpack("<H", fh.read(2))
    text = fh.read(hlen).decode("latin1")
    hdr = ast.literal_eval(text)
    if not isinstance(hdr, dict) or set(hdr) != {"descr", "fortran_order", "shape"}:
        raise Fatal("unexpected NPY header %r" % text)
    return hdr, 10 + hlen


def check_cube_header(path, shape=SHAPE, data_offset=DATA_OFFSET):
    with open(path, "rb") as fh:
        hdr, off = read_npy_header(fh)
    if hdr["descr"] != "<f8" or hdr["fortran_order"] is not False or tuple(hdr["shape"]) != tuple(shape):
        raise Fatal("%s: header %r, expected '<f8' C-order %r" % (path, hdr, shape))
    if off != data_offset:
        raise Fatal("%s: data offset %d, expected %d" % (path, off, data_offset))
    nx, ny, nt = shape
    if os.path.getsize(path) != off + nx * ny * nt * 8:
        raise Fatal("%s: size %d does not match header" % (path, os.path.getsize(path)))
    return off


def read_vector(path):
    with open(path, "rb") as fh:
        hdr, off = read_npy_header(fh)
        body = fh.read()
    fmt = {"<i4": "i", "<f8": "d"}.get(hdr["descr"])
    if fmt is None or hdr["fortran_order"] or len(hdr["shape"]) != 1:
        raise Fatal("%s: unexpected vector header %r" % (path, hdr))
    n = hdr["shape"][0]
    if len(body) != n * struct.calcsize(fmt):
        raise Fatal("%s: body length mismatch" % path)
    return hdr["descr"], list(struct.unpack("<%d%s" % (n, fmt), body))


def check_vector_file(path, kind):
    descr, v = read_vector(path)
    if kind == "x_values":
        ok = descr == "<i4" and v == [GRID_MM * i for i in range(SHAPE[0])]
    elif kind == "y_values":
        ok = descr == "<i4" and v == [GRID_MM * i for i in range(SHAPE[1])]
    elif kind == "z_values":  # sample times in microseconds at 2 MS/s
        ok = descr == "<f8" and len(v) == SHAPE[2] and all(abs(t - 0.5 * i) < 1e-9 for i, t in enumerate(v))
    else:
        raise Fatal("unknown vector kind %s" % kind)
    if not ok:
        raise Fatal("%s: %s vector is not the documented grid" % (path, kind))


# ---------------------------------------------------------------- extraction
def dead_reason(codes, min_distinct):
    cnt = collections.Counter(codes)
    if len(cnt) < min_distinct:
        return "only %d distinct codes" % len(cnt)
    mode = cnt.most_common(1)[0][1]
    if mode > MAX_MODE_FRAC * len(codes):
        return "one code on %d of %d samples" % (mode, len(codes))
    return None


def extract(path, shape=SHAPE, x_real=X_REAL, y_real=Y_REAL, data_offset=DATA_OFFSET,
            min_distinct=MIN_DISTINCT):
    """Return {iy: array('h')} for measured Y lines, after checking every vector."""
    nx, ny, nt = shape
    check_cube_header(path, shape, data_offset)
    vec_bytes = nt * 8
    slab_bytes = ny * vec_bytes
    zero_vec = bytes(vec_bytes)
    zero_slab = bytes(slab_bytes)
    lines = {iy: array("h") for iy in range(y_real[0], y_real[1] + 1)}
    stats = {"padded_vectors_zero": 0, "real_vectors": 0}
    swap = sys.byteorder != "little"
    with open(path, "rb") as fh:
        fh.seek(data_offset)
        for ix in range(nx):
            slab = fh.read(slab_bytes)
            if len(slab) != slab_bytes:
                raise Fatal("short read at x slab %d" % ix)
            x_is_real = x_real[0] <= ix <= x_real[1]
            if not x_is_real:
                if slab != zero_slab:
                    raise Fatal("padded X slab %d is not all zero" % ix)
                stats["padded_vectors_zero"] += ny
                continue
            for iy in range(ny):
                vec = slab[iy * vec_bytes:(iy + 1) * vec_bytes]
                if not (y_real[0] <= iy <= y_real[1]):
                    if vec != zero_vec:
                        raise Fatal("padded vector (x=%d, y=%d) is not all zero" % (ix, iy))
                    stats["padded_vectors_zero"] += 1
                    continue
                if vec == zero_vec:
                    raise Fatal("measured vector (x=%d, y=%d) is all zero" % (ix, iy))
                d = array("d")
                d.frombytes(vec)
                if swap:
                    d.byteswap()
                try:
                    h = array("h", map(int, d))
                except (OverflowError, ValueError) as exc:
                    raise Fatal("vector (x=%d, y=%d): value not representable as int16 (%s)" % (ix, iy, exc))
                if array("d", h) != d:
                    bad = next(i for i in range(nt) if float(h[i]) != d[i])
                    raise Fatal("vector (x=%d, y=%d): non-integer value %r at t=%d" % (ix, iy, d[bad], bad))
                why = dead_reason(h, min_distinct)
                if why:
                    raise Fatal("measured vector (x=%d, y=%d) is degenerate: %s" % (ix, iy, why))
                lines[iy].extend(h)
                stats["real_vectors"] += 1
    nreal_x = x_real[1] - x_real[0] + 1
    for iy, a in lines.items():
        if len(a) != nreal_x * nt:
            raise Fatal("line y=%d has %d values" % (iy, len(a)))
    return lines, stats


def entropy(counter, total):
    return -sum(c / total * math.log2(c / total) for c in counter.values())


def series_stats(lines, nt):
    vals = collections.Counter()
    deltas = collections.Counter()
    n = 0
    nd = 0
    rails = 0
    lo, hi = 32767, -32768
    for a in lines.values():
        vals.update(a)
        n += len(a)
        lo = min(lo, min(a))
        hi = max(hi, max(a))
        rails += a.count(32767) + a.count(-32768)
        for s in range(0, len(a), nt):
            seg = a[s:s + nt]
            deltas.update(map(int.__sub__, seg[1:], seg[:-1]))
            nd += nt - 1
    absd = collections.Counter()
    for k, c in deltas.items():
        absd[abs(k)] += c

    def pct(p):
        target = p * nd
        acc = 0
        for k in sorted(absd):
            acc += absd[k]
            if acc >= target:
                return k
        return max(absd)

    return {
        "values": n,
        "min": lo,
        "max": hi,
        "rail_hits_pm32767": rails,
        "distinct_codes": len(vals),
        "order0_entropy_bits": round(entropy(vals, n), 4),
        "delta_count": nd,
        "delta_entropy_bits": round(entropy(deltas, nd), 4),
        "mean_abs_delta": round(sum(k * c for k, c in absd.items()) / nd, 3),
        "abs_delta_p50": pct(0.5),
        "abs_delta_p90": pct(0.9),
        "abs_delta_p99": pct(0.99),
        "abs_delta_max": max(absd),
        "frac_delta_fits_int8": round(sum(c for k, c in deltas.items() if -128 <= k <= 127) / nd, 6),
    }


# ---------------------------------------------------------------- metadata
def read_sources(path):
    rows = []
    with open(path, encoding="utf-8") as fh:
        head = fh.readline().rstrip("\n").split("\t")
        for line in fh:
            if line.strip():
                rows.append(dict(zip(head, line.rstrip("\n").split("\t"))))
    return rows


def check_meta(meta_path, sources_path, spec):
    doc = json.load(open(meta_path, encoding="utf-8"))
    if doc.get("status") != "OK":
        raise Fatal("%s: status %r" % (meta_path, doc.get("status")))
    d = doc["data"]
    doi, daq, _ = SPECIMENS[spec]
    if d.get("datasetPersistentId") != "doi:10.7910/DVN/" + doi:
        raise Fatal("%s: persistent id %r" % (meta_path, d.get("datasetPersistentId")))
    if (d.get("versionNumber"), d.get("versionMinorNumber"), d.get("versionState")) != (1, 1, "RELEASED"):
        raise Fatal("%s: not RELEASED v1.1" % meta_path)
    lic = d.get("license") or {}
    if lic.get("name") != "CC0 1.0" or lic.get("uri") != "http://creativecommons.org/publicdomain/zero/1.0":
        raise Fatal("%s: license %r" % (meta_path, lic))
    for k in ("termsOfUse", "termsOfAccess", "restrictions", "conditions"):
        if d.get(k):
            raise Fatal("%s: unexpected %s override" % (meta_path, k))
    desc = " ".join(v["dsDescriptionValue"]["value"]
                    for f in d["metadataBlocks"]["citation"]["fields"] if f["typeName"] == "dsDescription"
                    for v in f["value"])
    for tok in DESCRIPTION_TOKENS + [daq]:
        if tok not in desc:
            raise Fatal("%s: description lacks %r" % (meta_path, tok))
    files = {f["dataFile"]["id"]: f for f in d["files"]}
    n = 0
    for r in read_sources(sources_path):
        if r["specimen"] != spec:
            continue
        f = files.get(int(r["file_id"]))
        if f is None:
            raise Fatal("%s: file id %s absent" % (meta_path, r["file_id"]))
        df = f["dataFile"]
        got = (df["filename"], f.get("directoryLabel", ""), str(df["filesize"]), df.get("md5"), f.get("restricted"))
        want = (r["filename"], r["directory"], r["size"], r["md5"], False)
        if got != want:
            raise Fatal("%s: file %s metadata %r != pinned %r" % (meta_path, r["file_id"], got, want))
        n += 1
    if n != 4:
        raise Fatal("%s: %d pinned files for %s, expected 4" % (meta_path, n, spec))
    print("meta ok %s doi=%s v1.1 CC0 daq=%s files=%d" % (spec, doi, daq, n))


# ---------------------------------------------------------------- build
def build(sources_path, download_dir, data_root, dataset_id):
    rows = read_sources(sources_path)
    samples_root = os.path.join(data_root, "samples", dataset_id)
    index_dir = os.path.join(data_root, "index", dataset_id)
    filtered_dir = os.path.join(data_root, "filtered", dataset_id)
    for p in (index_dir, filtered_dir):
        os.makedirs(p, exist_ok=True)
    index_rows = []
    report = {"dataset_id": dataset_id, "series": {}}
    digests = set()
    nx_real = X_REAL[1] - X_REAL[0] + 1
    nt = SHAPE[2]
    for spec in ("pk401", "pk266", "pk050"):
        doi, daq, series_id = SPECIMENS[spec]
        byk = {r["kind"]: r for r in rows if r["specimen"] == spec}
        for kind in ("x_values", "y_values", "z_values"):
            check_vector_file(os.path.join(download_dir, spec, byk[kind]["filename"]), kind)
        src = byk["shear_rot00"]
        path = os.path.join(download_dir, spec, src["filename"])
        print("extract %s %s" % (spec, path), flush=True)
        lines, st = extract(path)
        out_dir = os.path.join(samples_root, series_id)
        if os.path.isdir(out_dir):
            for name in os.listdir(out_dir):
                if name.endswith(".bin"):
                    os.remove(os.path.join(out_dir, name))
        os.makedirs(out_dir, exist_ok=True)
        for iy in sorted(lines):
            a = lines[iy]
            raw = a.tobytes() if sys.byteorder == "little" else _swapped(a)
            dig = hashlib.sha256(raw).hexdigest()
            if dig in digests:
                raise Fatal("byte-identical sample at %s y=%d" % (spec, iy))
            digests.add(dig)
            name = "%s_y%03dmm.bin" % (spec, iy * GRID_MM)
            rel = os.path.join("samples", dataset_id, series_id, name)
            with open(os.path.join(data_root, rel), "wb") as fh:
                fh.write(raw)
            index_rows.append({
                "dataset_id": dataset_id, "series_id": series_id, "sample_path": rel,
                "numeric_kind": "int", "bit_width": 16, "endianness": "little",
                "element_size_bytes": 2, "sample_size_bytes": len(raw), "value_count": len(a),
                "specimen": spec, "doi": "10.7910/DVN/" + doi, "daq": "NI " + daq,
                "source_file_id": int(src["file_id"]), "y_index": iy, "y_mm": iy * GRID_MM,
                "x_index_first": X_REAL[0], "x_index_last": X_REAL[1],
                "x_mm_first": X_REAL[0] * GRID_MM, "x_mm_last": X_REAL[1] * GRID_MM,
                "ascan_count": nx_real, "samples_per_ascan": nt,
                "min": min(a), "max": max(a), "sha256": dig,
            })
        s = series_stats(lines, nt)
        s.update(st)
        s.update({"specimen": spec, "daq": "NI " + daq, "samples": len(lines),
                  "bytes": 2 * s["values"]})
        report["series"][series_id] = s
        print("series %s samples=%d values=%d min=%d max=%d rails=%d distinct=%d H0=%.3f Hdelta=%.3f "
              "mean|d|=%.1f p50|d|=%d p99|d|=%d int8-deltas=%.4f padded_zero=%d"
              % (series_id, len(lines), s["values"], s["min"], s["max"], s["rail_hits_pm32767"],
                 s["distinct_codes"], s["order0_entropy_bits"], s["delta_entropy_bits"],
                 s["mean_abs_delta"], s["abs_delta_p50"], s["abs_delta_p99"],
                 s["frac_delta_fits_int8"], st["padded_vectors_zero"]), flush=True)
        del lines
    with open(os.path.join(index_dir, "samples.jsonl"), "w", encoding="utf-8") as fh:
        for r in index_rows:
            fh.write(json.dumps(r, sort_keys=True) + "\n")
    with open(os.path.join(filtered_dir, "build_report.json"), "w", encoding="utf-8") as fh:
        json.dump(report, fh, indent=1, sort_keys=True)
    total = sum(r["sample_size_bytes"] for r in index_rows)
    print("build_summary samples=%d bytes=%d" % (len(index_rows), total))


def _swapped(a):
    b = array("h", a)
    b.byteswap()
    return b.tobytes()


# ---------------------------------------------------------------- selftest
def write_npy(path, data_doubles, shape, descr="<f8"):
    hdr = "{'descr': '%s', 'fortran_order': False, 'shape': %r, }" % (descr, tuple(shape))
    pad = 64 - (10 + len(hdr) + 1) % 64
    hdr = hdr + " " * pad + "\n"
    with open(path, "wb") as fh:
        fh.write(b"\x93NUMPY\x01\x00" + struct.pack("<H", len(hdr)) + hdr.encode("latin1"))
        fh.write(struct.pack(("<" if descr[0] == "<" else ">") + "%dd" % len(data_doubles), *data_doubles))
    return 10 + len(hdr)


def selftest():
    import random
    shape = (6, 5, 32)
    xr, yr = (1, 4), (1, 3)
    nx, ny, nt = shape
    rng = random.Random(7)
    vals = []
    expect = {iy: [] for iy in range(yr[0], yr[1] + 1)}
    for ix in range(nx):
        for iy in range(ny):
            real = xr[0] <= ix <= xr[1] and yr[0] <= iy <= yr[1]
            for it in range(nt):
                v = rng.randint(-32768, 32767) if real else 0
                if real and it == 0:
                    v = -32768 if ix == 1 else 32767  # rails must pass through
                vals.append(float(v))
                if real:
                    expect[iy].append(v)
    with tempfile.TemporaryDirectory() as tmp:
        p = os.path.join(tmp, "a.npy")
        off = write_npy(p, vals, shape)
        assert off == 128, off
        lines, st = extract(p, shape, xr, yr, off, min_distinct=4)
        assert sorted(lines) == [1, 2, 3]
        for iy in lines:
            assert list(lines[iy]) == expect[iy], iy
        assert st["real_vectors"] == 12 and st["padded_vectors_zero"] == nx * ny - 12, st

        def flat(ix, iy, it):
            return (ix * ny + iy) * nt + it

        def expect_fail(mutate, what, descr="<f8", min_distinct=4):
            v = list(vals)
            mutate(v)
            write_npy(p, v, shape, descr)
            try:
                extract(p, shape, xr, yr, off, min_distinct=min_distinct)
            except Fatal:
                return
            raise AssertionError("selftest: %s not rejected" % what)

        expect_fail(lambda v: v.__setitem__(flat(2, 2, 5), 12.5), "non-integer value")
        expect_fail(lambda v: v.__setitem__(flat(2, 2, 5), 32768.0), "int16 overflow")
        expect_fail(lambda v: v.__setitem__(flat(2, 2, 5), -32769.0), "int16 underflow")
        expect_fail(lambda v: v.__setitem__(flat(2, 2, 5), float("nan")), "NaN")
        expect_fail(lambda v: v.__setitem__(flat(0, 2, 5), 1.0), "nonzero padded X slab")
        expect_fail(lambda v: v.__setitem__(flat(2, 4, 5), 1.0), "nonzero padded Y vector")
        expect_fail(lambda v: v.__setitem__(slice(flat(3, 1, 0), flat(3, 1, 0) + nt), [0.0] * nt), "zero real vector")
        expect_fail(lambda v: v.__setitem__(slice(flat(3, 1, 0), flat(3, 1, 0) + nt), [5.0] * (nt - 3) + [1.0, 2.0, 3.0]),
                    "dead real vector")
        expect_fail(lambda v: None, "big-endian descr", descr=">f8")
        expect_fail(lambda v: None, "dead rule threshold", min_distinct=nt + 1)
        # stats sanity
        s = series_stats({1: array("h", [0, 2, 4, 6, 0, -1])}, 3)
        # deltas stay inside each 3-value A-scan: (2, 2) and (-6, -1)
        assert s["delta_count"] == 4 and s["abs_delta_max"] == 6 and s["mean_abs_delta"] == 2.75, s
        assert s["min"] == -1 and s["max"] == 6 and s["frac_delta_fits_int8"] == 1.0, s
    print("selftest ok")


def main(argv):
    try:
        if argv[1:2] == ["selftest"]:
            selftest()
        elif argv[1:2] == ["check-meta"] and len(argv) == 5:
            check_meta(argv[2], argv[3], argv[4])
        elif argv[1:2] == ["check-file"] and len(argv) == 4:
            if argv[3] == "shear_rot00":
                check_cube_header(argv[2])
            else:
                check_vector_file(argv[2], argv[3])
            print("file ok %s %s" % (argv[3], argv[2]))
        elif argv[1:2] == ["build"] and len(argv) == 6:
            build(argv[2], argv[3], argv[4], argv[5])
        else:
            die("usage: us_npy.py selftest|check-meta|check-file|build ...")
    except Fatal as exc:
        die(str(exc))


if __name__ == "__main__":
    main(sys.argv)
