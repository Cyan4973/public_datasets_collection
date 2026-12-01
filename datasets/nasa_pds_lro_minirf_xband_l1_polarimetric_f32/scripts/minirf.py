#!/usr/bin/env python3
"""LRO Mini-RF X-band baseline Level-1 CDR strips: selection, validation, build.

Pure standard library. Subcommands:
  self-test        parse a synthetic PDS3 label and a synthetic 4-band raster
  select           pick evenly spaced lxb_*_1cd_xiu strips from volume MD5 lists
  discover-finish  turn selected strips + fetched labels + HEAD sizes into sources.tsv
  check-label      validate one downloaded .lbl against sources.tsv
  check-img        validate one downloaded .img (size, MD5, finiteness, coherence)
  build            de-interleave every kept strip into 4 per-band float32 samples
"""
import argparse
import array
import hashlib
import json
import math
import os
import re
import sys

DATA_SET_ID = "LRO-L-MRFLRO-4-CDR-V1.0"
MODE_ID = "BASELINE_X"
BAND_NAMES = (
    "H RECEIVE INTENSITY",
    "V RECEIVE INTENSITY",
    "CROSS POWER INTENSITY (REAL)",
    "CROSS POWER INTENSITY (IMAGINARY)",
)
SERIES = (
    ("h_receive_intensity_f32", 0),
    ("v_receive_intensity_f32", 1),
    ("cross_power_real_f32", 2),
    ("cross_power_imag_f32", 3),
)
PRODUCT_RE = re.compile(r"^lxb_(\d{5})_1cd_xiu_\d{2}[ns]\d{3}_v1$")
REL_DIR_RE = re.compile(r"^lromrf_000[1-5]/data/sar/\d{5}_\d{5}/level1$")
SOURCES_HEADER = ["product", "rel_dir", "orbit", "img_bytes", "img_md5", "lbl_md5", "lines", "line_samples"]
# Exclusion rules shared with verify (scripts/verify_samples.py re-implements them).
MAX_ZERO_FILL_SHARE = 0.25
COHERENCE_TOL = 1.01
MAX_COHERENCE_VIOLATION_SHARE = 0.01
# errata.txt (Release 5): "Since 26 December 2010, the Mini-RF instrument has not
# transmitted the RF energy required to create radar images ... the data appeared
# bad, looking like noise." Only strips that start before this instant are used.
TRANSMITTER_CUTOFF = "2010-12-26T00:00:00"
# Nominal baseline-mode geometry. The few off-nominal collects (34-36, 58 and 70
# degree incidence, the latter a 1986-sample-wide 158 MB strip) are a different
# imaging regime and are left out.
INCIDENCE_RANGE = (43.0, 57.0)
# Only MISSION_PHASE_NAME = "NOMINAL MISSION" strips are used. The 2009
# COMMISSIONING collects (elliptical commissioning orbit: ~2x swath width,
# 14-30% swath-edge fill, darker, different Re/H) are a separate acquisition regime.
MISSION_PHASE = "NOMINAL MISSION"


class GeometryExcluded(ValueError):
    pass


class PhaseExcluded(ValueError):
    pass

if sys.byteorder != "little":
    raise SystemExit("FATAL: this script assumes a little-endian host")


# ----------------------------------------------------------------- PDS3 label
def parse_label(text):
    """Return {key: raw_value}; keys inside OBJECT blocks are prefixed 'OBJ.'."""
    out = {}
    stack = []
    stmt = None

    def balanced(s):
        return s.count('"') % 2 == 0 and s.count("(") <= s.count(")")

    def finish(s):
        key, _, val = s.partition("=")
        key = key.strip()
        val = " ".join(val.split())
        if key == "OBJECT":
            stack.append(val)
            return
        if key == "END_OBJECT":
            if not stack or stack[-1] != val:
                raise ValueError("unbalanced END_OBJECT %s" % val)
            stack.pop()
            return
        full = ".".join(stack + [key])
        if full in out:
            raise ValueError("duplicate label key %s" % full)
        out[full] = val

    for raw in text.replace("\r", "").split("\n"):
        line = raw.split("/*")[0] if stmt is None else raw
        if stmt is not None:
            stmt += " " + line.strip()
            if balanced(stmt):
                finish(stmt)
                stmt = None
            continue
        s = line.strip()
        if not s:
            continue
        if s == "END":
            break
        if "=" not in s:
            raise ValueError("unexpected label line %r" % s)
        if balanced(s):
            finish(s)
        else:
            stmt = s
    if stmt is not None or stack:
        raise ValueError("unterminated label statement or object")
    return out


def unquote(v):
    v = v.strip()
    if len(v) >= 2 and v[0] == '"' and v[-1] == '"':
        v = v[1:-1]
    return " ".join(v.split())


def band_names(v):
    v = v.strip()
    if not (v.startswith("(") and v.endswith(")")):
        raise ValueError("BAND_NAME is not a list: %r" % v)
    return tuple(" ".join(x.split()) for x in re.findall(r'"([^"]*)"', v))


def num(v):
    return float(v.split("<")[0].strip())


def check_label_text(text, product, lines=None, line_samples=None):
    """Validate a Mini-RF X-band baseline L1 CDR label; return (lines, line_samples, label dict)."""
    lab = parse_label(text)
    up = product.upper()
    req = {
        "RECORD_TYPE": "FIXED_LENGTH",
        "DATA_SET_ID": DATA_SET_ID,
        "PRODUCT_ID": up,
        "INSTRUMENT_ID": "MRFLRO",
        "INSTRUMENT_MODE_ID": MODE_ID,
        "INSTRUMENT_MODE_DESC": "SAR",
        "TARGET_NAME": "MOON",
        "^IMAGE": up + ".IMG",
        "IMAGE.SAMPLE_TYPE": "PC_REAL",
        "IMAGE.SAMPLE_BITS": "32",
        "IMAGE.BANDS": "4",
        "IMAGE.BAND_STORAGE_TYPE": "SAMPLE_INTERLEAVED",
    }
    for k, want in req.items():
        if k not in lab:
            raise ValueError("%s: label lacks %s" % (product, k))
        got = unquote(lab[k])
        if got != want:
            raise ValueError("%s: %s=%r, expected %r" % (product, k, got, want))
    names = band_names(lab.get("IMAGE.BAND_NAME", ""))
    if names != BAND_NAMES:
        raise ValueError("%s: BAND_NAME=%r" % (product, names))
    freq = num(lab["CENTER_FREQUENCY"])  # label unit typo <GHz>; value is MHz
    if not 7130.0 <= freq <= 7150.0:
        raise ValueError("%s: CENTER_FREQUENCY=%s not X-band 7140 MHz" % (product, freq))
    start = unquote(lab["START_TIME"])
    if not re.match(r"^20(09|10)-\d\d-\d\dT\d\d:\d\d:\d\d", start) or start >= TRANSMITTER_CUTOFF:
        raise ValueError("%s: START_TIME %s not before the %s transmitter cutoff" % (product, start, TRANSMITTER_CUTOFF))
    if "MISSION_PHASE_NAME" not in lab:
        raise ValueError("%s: label lacks MISSION_PHASE_NAME" % product)
    phase = unquote(lab["MISSION_PHASE_NAME"])
    if phase != MISSION_PHASE:
        raise PhaseExcluded("%s: MISSION_PHASE_NAME %r is not %r" % (product, phase, MISSION_PHASE))
    inc = num(lab["INCIDENCE_ANGLE"])
    if not INCIDENCE_RANGE[0] <= inc <= INCIDENCE_RANGE[1]:
        raise GeometryExcluded("%s: INCIDENCE_ANGLE %.2f outside %s" % (product, inc, INCIDENCE_RANGE))
    if num(lab["IMAGE.SCALED_PIXEL_WIDTH"]) != 75.0 or num(lab["IMAGE.SCALED_PIXEL_HEIGHT"]) != 75.0:
        raise ValueError("%s: pixel spacing is not 75 m" % product)
    orbit = int(unquote(lab["ORBIT_NUMBER"]))
    m = PRODUCT_RE.match(product)
    if not m or int(m.group(1)) != orbit:
        raise ValueError("%s: ORBIT_NUMBER %d does not match product id" % (product, orbit))
    L = int(lab["IMAGE.LINES"])
    S = int(lab["IMAGE.LINE_SAMPLES"])
    if L < 16 or S < 16:
        raise ValueError("%s: degenerate raster %dx%d" % (product, L, S))
    if int(lab["RECORD_BYTES"]) != S * 16 or int(lab["FILE_RECORDS"]) != L:
        raise ValueError("%s: RECORD_BYTES/FILE_RECORDS inconsistent with %dx%dx16" % (product, L, S))
    if lines is not None and (L, S) != (lines, line_samples):
        raise ValueError("%s: label raster %dx%d differs from pin %dx%d" % (product, L, S, lines, line_samples))
    return L, S, lab


# ----------------------------------------------------------------- raster
def raster_stats(raw, L, S):
    """Decode a sample-interleaved 4-band PC_REAL raster; return (bands, stats)."""
    if len(raw) != L * S * 16:
        raise ValueError("raster is %d bytes, expected %d" % (len(raw), L * S * 16))
    a = array.array("f")
    a.frombytes(raw)
    bands = [a[b::4] for b in range(4)]
    finite = True
    for b in bands:
        try:
            if not math.isfinite(math.fsum(b)):
                finite = False
        except (ValueError, OverflowError):
            finite = False
    st = {"finite": finite, "pixels": L * S}
    if not finite:
        st["nonfinite_values"] = sum(1 for x in a if not math.isfinite(x))
        return bands, st
    fill = 0
    viol = 0
    neg_int = 0
    h, v, r, i = bands
    for H, V, R, I in zip(h, v, r, i):
        if H == 0.0 and V == 0.0 and R == 0.0 and I == 0.0:
            fill += 1
            continue
        if H < 0.0 or V < 0.0:
            neg_int += 1
            continue
        if R * R + I * I > COHERENCE_TOL * H * V:
            viol += 1
    valid = L * S - fill
    st.update({
        "zero_fill_pixels": fill,
        "zero_fill_share": fill / (L * S),
        "negative_intensity_pixels": neg_int,
        "coherence_violations": viol,
        "coherence_violation_share": (viol / valid) if valid else 1.0,
        "band_min": [min(b) for b in bands],
        "band_max": [max(b) for b in bands],
    })
    return bands, st


def exclusion_reason(st):
    if not st["finite"]:
        return "nonfinite"
    if st["zero_fill_share"] > MAX_ZERO_FILL_SHARE:
        return "zero_fill_share>%.2f" % MAX_ZERO_FILL_SHARE
    return ""


def semantic_errors(st):
    errs = []
    if st["finite"]:
        valid = st["pixels"] - st["zero_fill_pixels"]
        if st["negative_intensity_pixels"] > MAX_COHERENCE_VIOLATION_SHARE * max(valid, 1):
            errs.append("negative H/V intensity in %d pixels" % st["negative_intensity_pixels"])
        if st["coherence_violation_share"] > MAX_COHERENCE_VIOLATION_SHARE:
            errs.append("|Re+jIm|^2 > H*V in %.3f%% of pixels (not a cross-product raster)"
                        % (100 * st["coherence_violation_share"]))
    return errs


# ----------------------------------------------------------------- sources
def read_sources(path):
    rows = []
    with open(path, encoding="ascii") as f:
        header = f.readline().rstrip("\n").split("\t")
        if header != SOURCES_HEADER:
            raise ValueError("sources.tsv header %r" % header)
        for line in f:
            p = line.rstrip("\n").split("\t")
            if len(p) != len(SOURCES_HEADER):
                raise ValueError("bad sources row %r" % line)
            r = dict(zip(SOURCES_HEADER, p))
            for k in ("orbit", "img_bytes", "lines", "line_samples"):
                r[k] = int(r[k])
            if not PRODUCT_RE.match(r["product"]) or not REL_DIR_RE.match(r["rel_dir"]):
                raise ValueError("bad product/rel_dir %r" % line)
            if r["img_bytes"] != r["lines"] * r["line_samples"] * 16:
                raise ValueError("%s: img_bytes != lines*line_samples*16" % r["product"])
            rows.append(r)
    names = [r["product"] for r in rows]
    if len(set(names)) != len(names):
        raise ValueError("duplicate products in sources.tsv")
    return rows


def source_row(rows, product):
    for r in rows:
        if r["product"] == product:
            return r
    raise ValueError("%s not in sources.tsv" % product)


def md5_file(path):
    h = hashlib.md5()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


# ----------------------------------------------------------------- commands
def cmd_candidates(args):
    import csv
    starts = {}
    with open(args.cumindex, encoding="ascii", newline="") as f:
        for row in csv.reader(f):
            pid = row[2].strip().lower()
            if PRODUCT_RE.match(pid):
                starts[pid] = row[6].strip()
    entries = {}
    for path in args.md5:
        with open(path, encoding="latin-1") as f:
            for line in f:
                p = line.split()
                if len(p) != 2:
                    continue
                md5, rel = p[0].lower(), p[1].replace("\\", "/")
                entries[rel.lower()] = md5
    imgs = []
    late = 0
    for rel, md5 in entries.items():
        d, _, name = rel.rpartition("/")
        stem, dot, ext = name.partition(".")
        if ext != "img" or not PRODUCT_RE.match(stem) or not REL_DIR_RE.match(d):
            continue
        lbl = d + "/" + stem + ".lbl"
        if lbl not in entries:
            raise SystemExit("FATAL: %s has no label in the MD5 lists" % rel)
        if stem not in starts:
            raise SystemExit("FATAL: %s missing from cumindex.tab" % stem)
        if starts[stem] >= TRANSMITTER_CUTOFF:
            late += 1
            continue
        imgs.append((int(stem.split("_")[1]), stem, d, md5, entries[lbl]))
    imgs.sort()
    with open(args.out, "w", encoding="ascii") as f:
        f.write("product\trel_dir\torbit\timg_md5\tlbl_md5\n")
        for orbit, stem, d, md5, lmd5 in imgs:
            f.write("%s\t%s\t%d\t%s\t%s\n" % (stem, d, orbit, md5, lmd5))
    print("lxb_xiu_strips=%d excluded_after_transmitter_cutoff=%d candidates=%d" % (len(imgs) + late, late, len(imgs)))


def cmd_select(args):
    """Label-check every candidate, drop off-nominal geometry, pick COUNT evenly spaced."""
    keep = []
    geo = 0
    phase = 0
    with open(args.candidates, encoding="ascii") as f:
        f.readline()
        for line in f:
            stem, d, orbit, md5, lmd5 = line.rstrip("\n").split("\t")
            lpath = os.path.join(args.labels_dir, stem + ".lbl")
            if md5_file(lpath) != lmd5:
                raise SystemExit("FATAL: %s label MD5 differs from the volume MD5 list" % stem)
            with open(lpath, encoding="latin-1") as lf:
                try:
                    check_label_text(lf.read(), stem)
                except PhaseExcluded as e:
                    phase += 1
                    print("phase-excluded %s" % e)
                    continue
                except GeometryExcluded as e:
                    geo += 1
                    print("geometry-excluded %s" % e)
                    continue
            keep.append((int(orbit), stem, d, md5, lmd5))
    keep.sort()
    n = len(keep)
    if n < args.count:
        raise SystemExit("FATAL: only %d eligible strips" % n)
    sel = [keep[(2 * i + 1) * n // (2 * args.count)] for i in range(args.count)]
    with open(args.out, "w", encoding="ascii") as f:
        f.write("product\trel_dir\torbit\timg_md5\tlbl_md5\n")
        for orbit, stem, d, md5, lmd5 in sel:
            f.write("%s\t%s\t%d\t%s\t%s\n" % (stem, d, orbit, md5, lmd5))
    print("phase_excluded=%d geometry_excluded=%d eligible=%d selected=%d" % (phase, geo, n, len(sel)))


def cmd_discover_finish(args):
    heads = {}
    with open(args.heads, encoding="ascii") as f:
        for line in f:
            p = line.split()
            heads[p[0]] = int(p[1])
    out = []
    with open(args.selected, encoding="ascii") as f:
        f.readline()
        for line in f:
            stem, d, orbit, md5, lmd5 = line.rstrip("\n").split("\t")
            lpath = os.path.join(args.labels_dir, stem + ".lbl")
            if md5_file(lpath) != lmd5:
                raise SystemExit("FATAL: %s label MD5 differs from the volume MD5 list" % stem)
            with open(lpath, encoding="latin-1") as lf:
                L, S, _ = check_label_text(lf.read(), stem)
            if heads.get(stem) != L * S * 16:
                raise SystemExit("FATAL: %s HEAD size %s != %d" % (stem, heads.get(stem), L * S * 16))
            out.append((stem, d, orbit, L * S * 16, md5, lmd5, L, S))
    with open(args.out, "w", encoding="ascii") as f:
        f.write("\t".join(SOURCES_HEADER) + "\n")
        for r in out:
            f.write("\t".join(str(x) for x in r) + "\n")
    print("products=%d img_bytes=%d" % (len(out), sum(r[3] for r in out)))


def cmd_check_label(args):
    r = source_row(read_sources(args.sources), args.product)
    if md5_file(args.label) != r["lbl_md5"]:
        raise SystemExit("FATAL: %s label MD5 differs from the pin" % args.product)
    with open(args.label, encoding="latin-1") as f:
        check_label_text(f.read(), r["product"], r["lines"], r["line_samples"])


def cmd_check_img(args):
    r = source_row(read_sources(args.sources), args.product)
    with open(args.label, encoding="latin-1") as f:
        L, S, _ = check_label_text(f.read(), r["product"], r["lines"], r["line_samples"])
    if os.path.getsize(args.img) != r["img_bytes"]:
        raise SystemExit("FATAL: %s size %d != %d" % (args.product, os.path.getsize(args.img), r["img_bytes"]))
    if md5_file(args.img) != r["img_md5"]:
        raise SystemExit("FATAL: %s MD5 differs from the pin" % args.product)
    with open(args.img, "rb") as f:
        _, st = raster_stats(f.read(), L, S)
    errs = semantic_errors(st)
    if errs:
        raise SystemExit("FATAL: %s: %s" % (args.product, "; ".join(errs)))
    print("ok %s %dx%d finite=%s zero_fill_share=%.4f" % (
        args.product, L, S, st["finite"], st.get("zero_fill_share", float("nan"))))


def cmd_build(args):
    rows = read_sources(args.sources)
    root = args.data_root
    sample_root = os.path.join(root, "samples", args.dataset_id)
    index_dir = os.path.join(root, "index", args.dataset_id)
    os.makedirs(index_dir, exist_ok=True)
    for sid, _ in SERIES:
        os.makedirs(os.path.join(sample_root, sid), exist_ok=True)
    index_rows = []
    excluded = []
    for n, r in enumerate(rows, 1):
        d = os.path.join(args.download_dir, r["rel_dir"])
        lpath = os.path.join(d, r["product"] + ".lbl")
        ipath = os.path.join(d, r["product"] + ".img")
        with open(lpath, encoding="latin-1") as f:
            L, S, _ = check_label_text(f.read(), r["product"], r["lines"], r["line_samples"])
        with open(ipath, "rb") as f:
            raw = f.read()
        if len(raw) != r["img_bytes"] or hashlib.md5(raw).hexdigest() != r["img_md5"]:
            raise SystemExit("FATAL: %s size/MD5 differs from the pin" % r["product"])
        bands, st = raster_stats(raw, L, S)
        errs = semantic_errors(st)
        if errs:
            raise SystemExit("FATAL: %s: %s" % (r["product"], "; ".join(errs)))
        why = exclusion_reason(st)
        if why:
            excluded.append({"product": r["product"], "reason": why,
                             "zero_fill_share": st.get("zero_fill_share")})
            print("exclude %d/%d %s reason=%s" % (n, len(rows), r["product"], why))
            continue
        for sid, b in SERIES:
            rel = os.path.join("samples", args.dataset_id, sid, r["product"] + ".bin")
            data = bands[b].tobytes()
            with open(os.path.join(root, rel), "wb") as f:
                f.write(data)
            index_rows.append({
                "dataset_id": args.dataset_id,
                "series_id": sid,
                "sample_path": rel,
                "numeric_kind": "float",
                "bit_width": 32,
                "float_format": "ieee754",
                "endianness": "little",
                "element_size_bytes": 4,
                "sample_size_bytes": len(data),
                "value_count": L * S,
                "shape": [L, S],
                "axes": ["line", "line_sample"],
                "product_id": r["product"].upper(),
                "orbit": r["orbit"],
                "band_index": b + 1,
                "band_name": BAND_NAMES[b],
                "zero_fill_share": round(st["zero_fill_share"], 6),
                "min": st["band_min"][b],
                "max": st["band_max"][b],
                "source_md5": r["img_md5"],
            })
        print("kept %d/%d %s %dx%d zero_fill_share=%.4f coh_viol=%d" % (
            n, len(rows), r["product"], L, S, st["zero_fill_share"], st["coherence_violations"]))
    with open(os.path.join(index_dir, "samples.jsonl"), "w", encoding="ascii") as f:
        for row in index_rows:
            f.write(json.dumps(row, sort_keys=True) + "\n")
    with open(os.path.join(index_dir, "excluded.json"), "w", encoding="ascii") as f:
        json.dump(excluded, f, indent=1, sort_keys=True)
    per = {}
    for row in index_rows:
        c = per.setdefault(row["series_id"], [0, 0, 0])
        c[0] += 1
        c[1] += row["sample_size_bytes"]
        c[2] += row["value_count"]
    for sid, _ in SERIES:
        c = per.get(sid, [0, 0, 0])
        print("series=%s sample_count=%d total_size_bytes=%d values=%d" % (sid, c[0], c[1], c[2]))
    print("strips=%d kept=%d excluded=%d" % (len(rows), len(rows) - len(excluded), len(excluded)))
    if len(rows) - len(excluded) < 50:
        raise SystemExit("FATAL: fewer than 50 strips kept")


# ----------------------------------------------------------------- self-test
SYNTH_LABEL = """PDS_VERSION_ID                =  PDS3
RECORD_TYPE                   =  FIXED_LENGTH
RECORD_BYTES                  =  {rb}
FILE_RECORDS                  =  {lines}
^IMAGE                        =  "LXB_01234_1CD_XIU_10N020_V1.IMG"
DATA_SET_ID                   =  "LRO-L-MRFLRO-4-CDR-V1.0"
DATA_SET_NAME                 =  "LRO MOON MINI-RF 4 CALIBRATED DATA RECORD
V1.0"
PRODUCT_ID                    =  "LXB_01234_1CD_XIU_10N020_V1"
INSTRUMENT_ID                 =  MRFLRO
TARGET_NAME                   =  MOON
START_TIME                    =  2010-12-13T11:02:51.783775
ORBIT_NUMBER                  =  1234
MISSION_PHASE_NAME            =  "NOMINAL MISSION"
CENTER_FREQUENCY              =  7139.99996636 <GHz>
INSTRUMENT_MODE_ID            =  "BASELINE_X"
INSTRUMENT_MODE_DESC          =  "SAR"
INCIDENCE_ANGLE               =  50.50899830 <deg>
LRO:RANGE_COEFFICIENT_SET     =  (  ("2010-12-13T11:02:51.814",
68028.626885,  7.429193E-01),
("2010-12-13T11:02:59.039",  68028.625482,  7.434478E-01)  )
/* Data Object Description. */
OBJECT                        =  IMAGE
  SCALED_PIXEL_HEIGHT           =  75.000000000000
  SCALED_PIXEL_WIDTH            =  75.000000000000
  LINES                         =  {lines}
  LINE_SAMPLES                  =  {samples}
  SAMPLE_TYPE                   =  PC_REAL
  SAMPLE_BITS                   =  32
  BANDS                         =  4
  BAND_STORAGE_TYPE             =  SAMPLE_INTERLEAVED
  BAND_NAME                     =  ("H RECEIVE INTENSITY", "V RECEIVE
  INTENSITY", "CROSS POWER INTENSITY (REAL)", "CROSS POWER INTENSITY
  (IMAGINARY)")
  DESCRIPTION                   =  "multi-line
  description"
END_OBJECT                    =  IMAGE
END
"""


def cmd_self_test(_args):
    import random
    import struct
    rnd = random.Random(7)
    L, S = 20, 17
    text = SYNTH_LABEL.format(rb=S * 16, lines=L, samples=S)
    gL, gS, lab = check_label_text(text, "lxb_01234_1cd_xiu_10n020_v1")
    assert (gL, gS) == (L, S), (gL, gS)
    assert unquote(lab["DATA_SET_NAME"]) == "LRO MOON MINI-RF 4 CALIBRATED DATA RECORD V1.0"
    for bad in (text.replace("BASELINE_X", "BASELINE_S"),
                text.replace('"V RECEIVE\n  INTENSITY"', '"V RECEIVE POWER"'),
                text.replace("SAMPLE_INTERLEAVED", "BAND_SEQUENTIAL"),
                text.replace("7139.99996636", "2379.99"),
                text.replace("2010-12-13T11:02", "2010-12-27T11:02"),
                text.replace("50.50899830", "70.31139834"),
                text.replace('"NOMINAL MISSION"', '"COMMISSIONING"'),
                text.replace('MISSION_PHASE_NAME            =  "NOMINAL MISSION"\n', ""),
                text.replace("RECORD_BYTES                  =  %d" % (S * 16), "RECORD_BYTES = 999")):
        try:
            check_label_text(bad, "lxb_01234_1cd_xiu_10n020_v1")
        except (ValueError, KeyError):
            pass
        else:
            raise AssertionError("bad label accepted")
    pix = []
    for k in range(L * S):
        if k % 10 == 0:
            pix.append((0.0, 0.0, 0.0, 0.0))
            continue
        h, v = rnd.uniform(0.01, 1), rnd.uniform(0.01, 1)
        c, ph = rnd.uniform(0, 0.99) * math.sqrt(h * v), rnd.uniform(-math.pi, math.pi)
        pix.append((h, v, c * math.cos(ph), c * math.sin(ph)))
    raw = b"".join(struct.pack("<4f", *p) for p in pix)
    bands, st = raster_stats(raw, L, S)
    for b in range(4):
        want = struct.pack("<%df" % (L * S), *[p[b] for p in pix])
        assert bands[b].tobytes() == want, b
    assert st["finite"] and st["zero_fill_pixels"] == (L * S + 9) // 10, st
    assert st["coherence_violations"] == 0 and not semantic_errors(st) and not exclusion_reason(st)
    swapped = b"".join(struct.pack("<4f", p[2], p[3], p[0], p[1]) for p in pix)
    assert semantic_errors(raster_stats(swapped, L, S)[1]), "band swap not detected"
    nan = bytearray(raw)
    nan[16 * 5:16 * 5 + 4] = struct.pack("<f", float("nan"))
    assert exclusion_reason(raster_stats(bytes(nan), L, S)[1]) == "nonfinite"
    try:
        raster_stats(raw[:-16], L, S)
    except ValueError:
        pass
    else:
        raise AssertionError("short raster accepted")
    print("self-test ok")


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("self-test")
    p = sub.add_parser("candidates")
    p.add_argument("--md5", nargs="+", required=True)
    p.add_argument("--cumindex", required=True)
    p.add_argument("--out", required=True)
    p = sub.add_parser("select")
    p.add_argument("--candidates", required=True)
    p.add_argument("--labels-dir", required=True)
    p.add_argument("--count", type=int, required=True)
    p.add_argument("--out", required=True)
    p = sub.add_parser("discover-finish")
    p.add_argument("--selected", required=True)
    p.add_argument("--labels-dir", required=True)
    p.add_argument("--heads", required=True)
    p.add_argument("--out", required=True)
    for name in ("check-label", "check-img"):
        p = sub.add_parser(name)
        p.add_argument("--sources", required=True)
        p.add_argument("--product", required=True)
        p.add_argument("--label", required=True)
        if name == "check-img":
            p.add_argument("--img", required=True)
    p = sub.add_parser("build")
    p.add_argument("--sources", required=True)
    p.add_argument("--download-dir", required=True)
    p.add_argument("--data-root", required=True)
    p.add_argument("--dataset-id", required=True)
    args = ap.parse_args()
    {"self-test": cmd_self_test, "candidates": cmd_candidates, "select": cmd_select, "discover-finish": cmd_discover_finish,
     "check-label": cmd_check_label, "check-img": cmd_check_img, "build": cmd_build}[args.cmd](args)


if __name__ == "__main__":
    main()
