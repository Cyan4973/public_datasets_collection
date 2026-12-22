#!/usr/bin/env python3
"""MSL CheMin ETR (ChmnTransmitRaw) raw CCD frames: discovery, payload
validation and build. Pure standard library.

An ETR product (.dat) is a PDS3 TRANSMIT_RAW_TABLE of ROWS rows of 698,716
bytes (CHMN_EDR_TRANSMIT_RAW.FMT). Each row is one raw CCD frame:
  bytes      0..3      SCIENCE_FRAME_LENGTH        BE uint32 (698,712)
  bytes      4..7      SCI_FRM_CONTROL_AND_STATUS  BE uint32 (0x4FA00001)
  bytes      8..11     SCIENCE_FRAME_DATA_LEN      BE uint32 (698,700)
  bytes     12..311    HOUSEKEEPING (CHMN_EDR_HOUSEKEEPING.FMT, 300 bytes)
  bytes    312..698711 SCIENCE_DATA, 349,200 x MSB_UNSIGNED_INTEGER 2 bytes
                       (582 CCD lines x 600 samples)
  bytes 698712..698715 SCI_FRAME_CHECKSUM          BE uint32
The recipe fetches only the selected rows (HTTP byte ranges), one file per
frame, and emits SCIENCE_DATA as little-endian uint16.

Subcommands
  candidates  index.tab + volume MD5 manifest -> candidates.tsv (all CHEMIN_ETR)
  labelplan   candidates.tsv -> TSV of labels still to fetch
  rowplan     candidates + labels -> TSV of per-row 312-byte header ranges to fetch
  select      candidates + labels + row headers -> selected.tsv (selection rule)
  tailplan    selected.tsv -> TSV of 4-byte checksum ranges to fetch
  finalize    selected.tsv + tails -> sources.tsv
  fetchlist   sources.tsv -> fetch list for download.sh
  check       validate downloaded labels + frame rows against sources.tsv
  build       decode frames into samples + samples.jsonl + build_summary.json
"""
import argparse
import array
import collections
import csv
import hashlib
import json
import re
import struct
import sys
from pathlib import Path

DATASET_ID = "nasa_pds_msl_chemin_etr_raw_ccd_frame_u16"
SERIES_ID = "chemin_etr_raw_ccd_dn_u16"
BASE = "https://pds-geosciences.wustl.edu/msl/msl-m-chemin-2-edr-v1/mslcmn_0xxx/"
ROW_BYTES = 698716
HEADER_BYTES = 312          # 12-byte frame header + 300-byte housekeeping
SCI_OFFSET = 312
LINES, LINE_SAMPLES = 582, 600
SCI_VALUES = LINES * LINE_SAMPLES   # 349,200
SCI_BYTES = 2 * SCI_VALUES          # 698,400
FRAME_WORDS = (698712, 0x4FA00001, 698700)
# Nominal raw-frame acquisition parameters (housekeeping PARAMETERS[n]):
# [26] CCD rows read = 582, [28] integration time = 10 s, [36]/[37] internal
# threshold low/high = 0/4095 (no thresholding).
NOMINAL_PARAMS = {26: 582, 28: 10, 36: 0, 37: 4095}
# INSTRUMENT_STATUS low bits mimic SCI_FRM_CONTROL_AND_STATUS bits 17-32
# (CHMN_EDR_TRANSMIT_RAW.FMT, START_BIT 1 = MSB): 0x0100 ANALYSIS_MODE,
# 0x0080 XRAY_SOURCE_ENABLE_ASSERT, 0x0040 XRAY_SOURCE_POWER_MODE,
# 0x0020 CRYO_COOLER_COOLING_MODE. A frame is kept only when all four are set:
# the X-ray source was ramped up and powered during a science analysis with
# the CCD being cooled (frames 0 and post-analysis frames lack bit 0x0080 and
# carry only bias, hot pixels and cosmic rays).
STATUS_REQUIRED = 0x0100 | 0x0080 | 0x0040 | 0x0020
FRAMES_PER_SOL = 2
# Build-time pixel policy (build and verify): a warm (not yet cooled) CCD has
# a bias median ~3,200 DN; nominal frames sit at 430-530.
MEDIAN_MAX = 1000
MIN_DISTINCT = 100
MAX_CODE = 4095            # 12-bit ADC: values above are a decode error (fatal)
SATURATED_FRACTION_MAX = 0.01

NAME_RE = re.compile(r"cm[ab]_\d{9}etr\d{11}ch\d{5}m\d")
SOURCE_FIELDS = ["ordinal", "sol", "sclk", "product_id", "sequence_id", "release_id",
                 "product_rows", "row", "byte_start", "hk_time", "hk_raw_frame_number",
                 "hk_status", "sol_eligible", "sol_position", "header_sha256",
                 "checksum_word", "dat_url", "lbl_url", "lbl_bytes", "lbl_md5"]


# --------------------------------------------------------------------------
# ODL label parsing (top-level keywords + OBJECT blocks)
# --------------------------------------------------------------------------
def parse_label(text):
    text = re.sub(r"/\*.*?\*/", "", text, flags=re.S)
    stmts, in_quote = [], False
    for line in text.splitlines():
        if not line.strip():
            continue
        if not in_quote and (re.match(r"^\s*(\^?[A-Za-z][A-Za-z0-9_:]*)\s*=", line) or line.strip() == "END"):
            stmts.append(line.strip())
        elif stmts:
            stmts[-1] += " " + line.strip()
        else:
            raise ValueError("label starts with a continuation line")
        if line.count('"') % 2:
            in_quote = not in_quote
    if in_quote:
        raise ValueError("unterminated quoted string")
    top, objects, stack, group_depth = {}, [], [], 0
    for s in stmts:
        if s == "END":
            break
        k, v = s.split("=", 1)
        k, v = k.strip(), " ".join(v.split())
        if k == "OBJECT":
            stack.append((v, {}))
        elif k == "END_OBJECT":
            if not stack:
                raise ValueError("unbalanced END_OBJECT")
            objects.append(stack.pop())
        elif k == "GROUP":
            group_depth += 1
        elif k == "END_GROUP":
            group_depth -= 1
        elif stack:
            stack[-1][1][k] = v
        elif group_depth == 0:
            if k in top:
                raise ValueError(f"duplicate keyword {k}")
            top[k] = v
    if stack or group_depth:
        raise ValueError("unbalanced OBJECT/GROUP")
    return top, objects


def unq(v):
    v = v.strip()
    if len(v) >= 2 and v[0] == v[-1] == '"':
        v = v[1:-1]
    return v.strip()


def check_label(text, product_id):
    """Return a dict of label facts or raise ValueError (ROWS may be 0)."""
    top, objects = parse_label(text)

    def want(key, value):
        got = unq(top.get(key, ""))
        if got != value:
            raise ValueError(f"{key}={got!r} expected {value!r}")

    names = [n for n, _ in objects]
    if names != ["TRANSMIT_RAW_TABLE"]:
        raise ValueError(f"objects {names}")
    t = objects[0][1]
    rows = int(unq(t.get("ROWS", "-1")))
    if rows < 0:
        raise ValueError("ROWS missing")
    want("PDS_VERSION_ID", "PDS3")
    want("RECORD_TYPE", "FIXED_LENGTH")
    want("RECORD_BYTES", str(rows * ROW_BYTES))
    want("FILE_RECORDS", "1")
    want("DATA_SET_ID", "MSL-M-CHEMIN-2-EDR-V1.0")
    want("INSTRUMENT_ID", "CHEMIN")
    want("PRODUCT_TYPE", "CHEMIN_ETR")
    want("PRODUCT_ID", product_id.upper())
    want("APPLICATION_PROCESS_ID", "162")
    want("APPLICATION_PROCESS_NAME", "ChmnTransmitRaw")
    want("MSL:PRODUCT_COMPLETION_STATUS", "COMPLETE_CHECKSUM_PASS")
    want("MSL:TELEMETRY_SOURCE_SIZE", str(rows * ROW_BYTES))
    ptr = top.get("^TRANSMIT_RAW_TABLE", "").replace(" ", "")
    if ptr != f'("{product_id.upper()}.DAT",1)':
        raise ValueError(f"^TRANSMIT_RAW_TABLE={ptr!r}")
    got = (unq(t.get("INTERCHANGE_FORMAT", "")), unq(t.get("ROW_BYTES", "")),
           unq(t.get("COLUMNS", "")), unq(t.get("^STRUCTURE", "")).upper())
    if got != ("BINARY", str(ROW_BYTES), "20", "CHMN_EDR_TRANSMIT_RAW.FMT"):
        raise ValueError(f"table layout {got}")
    return {
        "rows": rows,
        "sol": int(unq(top["PLANET_DAY_NUMBER"])),
        "sclk": unq(top["SPACECRAFT_CLOCK_START_COUNT"]),
        "sequence_id": unq(top["SEQUENCE_ID"]),
        "release_id": unq(top["RELEASE_ID"]),
        "start_time": unq(top["START_TIME"]),
    }


# --------------------------------------------------------------------------
# Frame header / row decode
# --------------------------------------------------------------------------
def parse_header(hdr):
    """Facts of a 312-byte frame header, or raise ValueError."""
    if len(hdr) < HEADER_BYTES:
        raise ValueError(f"header size {len(hdr)}")
    if hdr[:64].lstrip().lower().startswith((b"<html", b"<!doctype")):
        raise ValueError("HTML error page")
    words = struct.unpack(">III", hdr[:12])
    if words != FRAME_WORDS:
        raise ValueError(f"frame header words {words}")
    hk = hdr[12:312]
    params = struct.unpack(">64H", hk[:128])
    return {
        "params": params,
        "hk_time": struct.unpack(">I", hk[192:196])[0],
        "hk_status": struct.unpack(">I", hk[196:200])[0],
        "hk_raw_frame_number": struct.unpack(">H", hk[218:220])[0],
        "hk_sample_wheel_position": struct.unpack(">H", hk[208:210])[0],
        "hk_frames_per_major_frame": params[35],
        "hk_temperatures": list(struct.unpack(">16H", hk[160:192])),
    }


def header_reason(h):
    """None when the frame header is eligible, else the reason."""
    for i, v in NOMINAL_PARAMS.items():
        if h["params"][i] != v:
            return f"housekeeping PARAMETERS[{i}]={h['params'][i]} != {v}"
    if h["hk_status"] & STATUS_REQUIRED != STATUS_REQUIRED:
        return f"instrument status 0x{h['hk_status']:08x} lacks 0x{STATUS_REQUIRED:04x}"
    return None


def decode_row(raw):
    """Row bytes -> (header facts, little-endian uint16 science bytes, values)."""
    if len(raw) != ROW_BYTES:
        raise ValueError(f"row size {len(raw)} != {ROW_BYTES}")
    h = parse_header(raw[:HEADER_BYTES])
    a = array.array("H")
    a.frombytes(raw[SCI_OFFSET:SCI_OFFSET + SCI_BYTES])
    if sys.byteorder == "little":
        a.byteswap()  # MSB -> host little-endian
    return h, a


def frame_stats(a):
    hist = collections.Counter(a)
    n = len(a)
    keys = sorted(hist)
    acc, med, p01, p99 = 0, None, None, None
    for k in keys:
        acc += hist[k]
        if p01 is None and acc >= n * 0.01:
            p01 = k
        if med is None and acc >= n // 2 + 1:
            med = k
        if p99 is None and acc >= n * 0.99:
            p99 = k
    return {"min": keys[0], "max": keys[-1], "median": med, "p01": p01, "p99": p99,
            "distinct": len(keys), "saturated": hist.get(MAX_CODE, 0),
            "bright_300": sum(c for k, c in hist.items() if k > med + 300)}


def pixel_reason(st):
    if st["max"] > MAX_CODE:
        raise ValueError(f"value {st['max']} exceeds 12-bit range (misaligned decode)")
    if st["median"] > MEDIAN_MAX:
        return f"median {st['median']} > {MEDIAN_MAX} (warm CCD)"
    if st["distinct"] < MIN_DISTINCT:
        return f"distinct values {st['distinct']} < {MIN_DISTINCT}"
    if st["saturated"] > SATURATED_FRACTION_MAX * SCI_VALUES:
        return f"saturated pixels {st['saturated']} > {SATURATED_FRACTION_MAX:.0%}"
    return None


# --------------------------------------------------------------------------
# Discovery
# --------------------------------------------------------------------------
def read_index(path):
    with open(path, encoding="ascii", newline="") as f:
        return [[x.strip() for x in next(csv.reader([line]))] for line in f]


def read_md5(path):
    md = {}
    with open(path, encoding="ascii") as f:
        for line in f:
            if line.strip():
                h, p = line.split(None, 1)
                md[p.strip().replace("\\", "/").lower()] = h.lower()
    return md


def load_tsv(path):
    with open(path, encoding="utf-8", newline="") as f:
        return list(csv.DictReader(f, delimiter="\t"))


def write_tsv(path, rows, fields):
    with open(path, "w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=fields, delimiter="\t", lineterminator="\n",
                           extrasaction="ignore")
        w.writeheader()
        w.writerows(rows)


def cmd_candidates(a):
    md = read_md5(a.md5)
    out = []
    for r in read_index(a.index):
        if r[7] != "CHEMIN_ETR":
            continue
        if r[1] != "MSL-M-CHEMIN-2-EDR-V1.0" or r[3] != "CHEMIN":
            raise SystemExit(f"unexpected index row {r[:8]}")
        rel = (r[4] + r[5]).lower()
        name = Path(rel).stem
        sol = int(r[12])
        if not NAME_RE.fullmatch(name) or name != r[8].lower() or rel != f"data/sol{sol:05d}/{name}.lbl":
            raise SystemExit(f"unexpected product path {rel}")
        dat = rel[:-4] + ".dat"
        try:
            dat_md5, lbl_md5 = md["mslcmn_0xxx/" + dat], md["mslcmn_0xxx/" + rel]
        except KeyError as e:
            raise SystemExit(f"missing from MD5 manifest: {e}")
        out.append({"sol": sol, "sclk": r[16], "product_id": name, "sequence_id": r[18],
                    "release_id": r[6], "dat_url": BASE + dat, "dat_md5": dat_md5,
                    "lbl_url": BASE + rel, "lbl_md5": lbl_md5})
    out.sort(key=lambda x: (x["sol"], float(x["sclk"]), x["product_id"]))
    if len({x["product_id"] for x in out}) != len(out):
        raise SystemExit("duplicate products")
    write_tsv(a.out, out, list(out[0]))
    print(f"candidates={len(out)} sols={len({x['sol'] for x in out})}", file=sys.stderr)


def cmd_labelplan(a):
    pdir = Path(a.label_dir)
    for c in load_tsv(a.candidates):
        if not (pdir / (c["product_id"] + ".lbl")).exists():
            print(f"{c['product_id']}.lbl\t{c['lbl_url']}")


def eligible_products(cands, label_dir):
    """Products whose label passes check_label and matches the manifest MD5."""
    out, rejected = [], []
    for c in cands:
        raw = (Path(label_dir) / (c["product_id"] + ".lbl")).read_bytes()
        if hashlib.md5(raw).hexdigest() != c["lbl_md5"]:
            rejected.append((c["product_id"], "label md5 differs from volume manifest"))
            continue
        try:
            facts = check_label(raw.decode("ascii"), c["product_id"])
        except (ValueError, UnicodeDecodeError, KeyError) as e:
            rejected.append((c["product_id"], str(e)))
            continue
        if facts["sol"] != int(c["sol"]) or facts["sequence_id"] != c["sequence_id"]:
            rejected.append((c["product_id"], "label/index disagreement"))
            continue
        out.append(dict(c, lbl_bytes=len(raw), sclk=facts["sclk"], product_rows=facts["rows"]))
    return out, rejected


def cmd_rowplan(a):
    prods, _ = eligible_products(load_tsv(a.candidates), a.label_dir)
    hdir = Path(a.header_dir)
    for p in prods:
        for r in range(p["product_rows"]):
            name = f"{p['product_id']}_r{r:02d}.hdr"
            if not (hdir / name).exists():
                s = r * ROW_BYTES
                print(f"{name}\t{p['dat_url']}\t{s}-{s + HEADER_BYTES - 1}")


def select_evenly(n, k):
    if n <= k:
        return list(range(n))
    return [((2 * j + 1) * n) // (2 * k) for j in range(k)]


def cmd_select(a):
    cands = load_tsv(a.candidates)
    prods, rejected = eligible_products(cands, a.label_dir)
    hdir = Path(a.header_dir)
    reasons = collections.Counter()
    seen_key, by_sol = {}, collections.defaultdict(list)
    n_frames = 0
    # Global order: sol, label SCLK, product id, row. First occurrence of an
    # acquisition key wins; later copies are re-downlinks of stored frames.
    for p in prods:
        for r in range(p["product_rows"]):
            n_frames += 1
            hdr = (hdir / f"{p['product_id']}_r{r:02d}.hdr").read_bytes()
            try:
                h = parse_header(hdr)
            except ValueError as e:
                reasons[f"header: {str(e)[:40]}"] += 1
                continue
            why = header_reason(h)
            if why:
                reasons[why.split("=")[0].split(" 0x")[0]] += 1
                continue
            key = (h["hk_time"], h["hk_raw_frame_number"])
            if key in seen_key:
                reasons["re-downlinked frame (duplicate housekeeping TIME, RAW_FRAME_NUMBER)"] += 1
                continue
            seen_key[key] = (p["product_id"], r)
            by_sol[int(p["sol"])].append(dict(
                p, row=r, byte_start=r * ROW_BYTES, hk_time=h["hk_time"],
                hk_raw_frame_number=h["hk_raw_frame_number"], hk_status=f"0x{h['hk_status']:08x}",
                header_sha256=hashlib.sha256(hdr[:HEADER_BYTES]).hexdigest()))
    out = []
    for sol in sorted(by_sol):
        elig = by_sol[sol]
        for pos in select_evenly(len(elig), FRAMES_PER_SOL):
            out.append(dict(elig[pos], sol_eligible=len(elig), sol_position=pos))
    for i, c in enumerate(out, 1):
        c["ordinal"] = i
    write_tsv(a.out, out, SOURCE_FIELDS)
    for pid, why in rejected:
        print(f"label_rejected {pid}: {why}", file=sys.stderr)
    for why, n in reasons.most_common():
        print(f"frame_excluded {n} {why}", file=sys.stderr)
    print(f"products={len(cands)} label_ok={len(prods)} frames={n_frames} "
          f"eligible_frames={sum(len(v) for v in by_sol.values())} sols={len(by_sol)} "
          f"selected={len(out)} row_bytes={len(out) * ROW_BYTES}", file=sys.stderr)


def cmd_tailplan(a):
    tdir = Path(a.tail_dir)
    for r in load_tsv(a.selected):
        name = f"{r['product_id']}_r{int(r['row']):02d}.tail"
        if not (tdir / name).exists():
            e = int(r["byte_start"]) + ROW_BYTES
            print(f"{name}\t{r['dat_url']}\t{e - 4}-{e - 1}")


def cmd_finalize(a):
    tdir = Path(a.tail_dir)
    rows = load_tsv(a.selected)
    for r in rows:
        t = (tdir / f"{r['product_id']}_r{int(r['row']):02d}.tail").read_bytes()
        if len(t) != 4:
            raise SystemExit(f"bad tail for {r['product_id']} row {r['row']}")
        r["checksum_word"] = f"0x{struct.unpack('>I', t)[0]:08x}"
    write_tsv(a.out, rows, SOURCE_FIELDS)
    print(f"sources={len(rows)}", file=sys.stderr)


# --------------------------------------------------------------------------
# Download validation and build
# --------------------------------------------------------------------------
def frame_name(r):
    return f"{r['product_id']}_r{int(r['row']):02d}.row"


def label_name(r):
    return f"{r['product_id']}.lbl"


def check_sources_plan(rows):
    if [int(r["ordinal"]) for r in rows] != list(range(1, len(rows) + 1)):
        raise ValueError("ordinal sequence")
    keys = set()
    for r in rows:
        pid = r["product_id"]
        if not NAME_RE.fullmatch(pid):
            raise ValueError(f"unsafe product id {pid}")
        stem = f"{BASE}data/sol{int(r['sol']):05d}/{pid}"
        if r["dat_url"] != stem + ".dat" or r["lbl_url"] != stem + ".lbl":
            raise ValueError(f"non-official URL for {pid}")
        row, rows_ = int(r["row"]), int(r["product_rows"])
        if not 0 <= row < rows_ or int(r["byte_start"]) != row * ROW_BYTES:
            raise ValueError(f"row position for {pid}")
        if not re.fullmatch(r"[0-9a-f]{64}", r["header_sha256"]) or not re.fullmatch(r"[0-9a-f]{32}", r["lbl_md5"]):
            raise ValueError(f"pinned hash for {pid}")
        if not re.fullmatch(r"0x[0-9a-f]{8}", r["checksum_word"]):
            raise ValueError(f"pinned checksum for {pid}")
        k = (pid, row)
        if k in keys:
            raise ValueError(f"duplicate frame {k}")
        keys.add(k)


def check_frame(ddir, r, label_cache):
    """Validate label + frame row; return (label facts, header facts, values, raw)."""
    lname = label_name(r)
    if lname not in label_cache:
        lraw = (ddir / "labels" / lname).read_bytes()
        if len(lraw) != int(r["lbl_bytes"]) or hashlib.md5(lraw).hexdigest() != r["lbl_md5"]:
            raise ValueError("label size/md5")
        label_cache[lname] = check_label(lraw.decode("ascii"), r["product_id"])
    facts = label_cache[lname]
    if facts["rows"] != int(r["product_rows"]) or facts["sol"] != int(r["sol"]) or facts["sclk"] != r["sclk"]:
        raise ValueError("label disagrees with sources.tsv")
    raw = (ddir / "frames" / frame_name(r)).read_bytes()
    if len(raw) != ROW_BYTES:
        raise ValueError(f"frame size {len(raw)}")
    if hashlib.sha256(raw[:HEADER_BYTES]).hexdigest() != r["header_sha256"]:
        raise ValueError("frame header differs from pinned SHA-256 (wrong row or corrupt)")
    if f"0x{struct.unpack('>I', raw[-4:])[0]:08x}" != r["checksum_word"]:
        raise ValueError("SCI_FRAME_CHECKSUM word differs from pinned value")
    h, vals = decode_row(raw)
    if (h["hk_time"], h["hk_raw_frame_number"]) != (int(r["hk_time"]), int(r["hk_raw_frame_number"])):
        raise ValueError("housekeeping key differs from sources.tsv")
    if header_reason(h):
        raise ValueError(f"ineligible header: {header_reason(h)}")
    if max(vals) > MAX_CODE:
        raise ValueError(f"value {max(vals)} exceeds 12-bit range")
    return facts, h, vals, raw


def cmd_fetchlist(a):
    rows = load_tsv(a.sources)
    check_sources_plan(rows)
    seen = set()
    for r in rows:
        if r["product_id"] not in seen:
            seen.add(r["product_id"])
            print(f"labels/{label_name(r)}\t{r['lbl_url']}\t0-\t{r['lbl_bytes']}\tmd5\t{r['lbl_md5']}")
        s = int(r["byte_start"])
        print(f"frames/{frame_name(r)}\t{r['dat_url']}\t{s}-{s + ROW_BYTES - 1}\t{ROW_BYTES}"
              f"\thead312\t{r['header_sha256']}")
    print(f"source_plan=ok frames={len(rows)} labels={len(seen)}", file=sys.stderr)


def cmd_check(a):
    ddir = Path(a.download_dir)
    rows = load_tsv(a.sources)
    check_sources_plan(rows)
    cache = {}
    for r in rows:
        try:
            check_frame(ddir, r, cache)
        except (ValueError, OSError, UnicodeDecodeError, KeyError) as e:
            raise SystemExit(f"{r['product_id']} row {r['row']}: {e}")
    print(f"validated_frames={len(rows)} labels={len(cache)} bytes={len(rows) * ROW_BYTES}")


def cmd_build(a):
    ddir = Path(a.download_dir)
    sdir = Path(a.samples_dir)
    root = Path(a.data_root).resolve()
    sdir.mkdir(parents=True, exist_ok=True)
    for old in sdir.glob("*.u16"):
        old.unlink()
    Path(a.index).parent.mkdir(parents=True, exist_ok=True)
    Path(a.stats).parent.mkdir(parents=True, exist_ok=True)
    rows = load_tsv(a.sources)
    check_sources_plan(rows)
    index, records, dropped, seen, cache = [], [], [], {}, {}
    for r in rows:
        try:
            facts, h, vals, _ = check_frame(ddir, r, cache)
        except (ValueError, OSError, UnicodeDecodeError, KeyError) as e:
            raise SystemExit(f"{r['product_id']} row {r['row']}: {e}")
        st = frame_stats(vals)
        why = pixel_reason(st)
        le = vals.tobytes() if sys.byteorder == "little" else _swapped(vals)
        digest = hashlib.sha256(le).hexdigest()
        if not why and digest in seen:
            why = f"duplicate SCIENCE_DATA payload of {seen[digest]}"
        if why:
            dropped.append({"product_id": r["product_id"].upper(), "row": int(r["row"]),
                            "sol": int(r["sol"]), "reason": why})
            print(f"dropped {r['product_id']} row {r['row']}: {why}")
            continue
        tag = f"{r['product_id'].upper()}_r{int(r['row']):02d}"
        seen[digest] = tag
        out = sdir / f"{int(r['ordinal']):04d}_sol{int(r['sol']):05d}_{r['product_id']}_r{int(r['row']):02d}.u16"
        out.write_bytes(le)
        index.append({
            "dataset_id": DATASET_ID, "series_id": SERIES_ID,
            "sample_path": str(out.resolve().relative_to(root)),
            "numeric_kind": "uint", "bit_width": 16, "endianness": "little",
            "element_size_bytes": 2, "sample_size_bytes": SCI_BYTES, "value_count": SCI_VALUES,
            "shape": [LINES, LINE_SAMPLES], "axes": ["ccd_line", "ccd_sample"],
            "product_id": r["product_id"].upper(), "row": int(r["row"]), "sol": int(r["sol"]),
            "sclk": r["sclk"], "sequence_id": r["sequence_id"],
            "hk_time": h["hk_time"], "hk_raw_frame_number": h["hk_raw_frame_number"],
            "min": st["min"], "max": st["max"], "sha256": digest,
        })
        records.append(dict(tag=tag, sol=int(r["sol"]), sclk=r["sclk"], start_time=facts["start_time"],
                            sequence_id=r["sequence_id"], release_id=facts["release_id"],
                            hk_time=h["hk_time"], hk_raw_frame_number=h["hk_raw_frame_number"],
                            hk_status=f"0x{h['hk_status']:08x}",
                            hk_sample_wheel_position=h["hk_sample_wheel_position"],
                            hk_frames_per_major_frame=h["hk_frames_per_major_frame"],
                            hk_temperatures=h["hk_temperatures"], **st))
    with open(a.index, "w", encoding="utf-8") as f:
        for row in index:
            f.write(json.dumps(row, sort_keys=True) + "\n")

    def spread(key):
        v = sorted(x[key] for x in records)
        return [v[0], v[len(v) // 20], v[len(v) // 2], v[len(v) * 19 // 20], v[-1]] if v else None

    summary = {
        "dataset_id": DATASET_ID, "series_id": SERIES_ID, "pinned_frames": len(rows),
        "emitted": len(index), "dropped": dropped, "total_bytes": len(index) * SCI_BYTES,
        "sols": len({x["sol"] for x in records}),
        "sol_range": [min(x["sol"] for x in records), max(x["sol"] for x in records)] if records else None,
        "min_p5_median_p95_max": {k: spread(k) for k in ("median", "p99", "max", "distinct", "bright_300")},
        "records": records,
    }
    Path(a.stats).write_text(json.dumps(summary, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    print(f"emitted={len(index)} dropped={len(dropped)} bytes={len(index) * SCI_BYTES} "
          f"sols={summary['sols']} sol_range={summary['sol_range']} spreads={summary['min_p5_median_p95_max']}")


def _swapped(vals):
    b = array.array("H", vals)
    b.byteswap()
    return b.tobytes()


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("candidates"); p.add_argument("--index", required=True); p.add_argument("--md5", required=True); p.add_argument("--out", required=True)
    p = sub.add_parser("labelplan"); p.add_argument("--candidates", required=True); p.add_argument("--label-dir", required=True)
    p = sub.add_parser("rowplan"); p.add_argument("--candidates", required=True); p.add_argument("--label-dir", required=True); p.add_argument("--header-dir", required=True)
    p = sub.add_parser("select")
    for k in ("--candidates", "--label-dir", "--header-dir", "--out"):
        p.add_argument(k, required=True)
    p = sub.add_parser("tailplan"); p.add_argument("--selected", required=True); p.add_argument("--tail-dir", required=True)
    p = sub.add_parser("finalize"); p.add_argument("--selected", required=True); p.add_argument("--tail-dir", required=True); p.add_argument("--out", required=True)
    p = sub.add_parser("fetchlist"); p.add_argument("--sources", required=True)
    p = sub.add_parser("check"); p.add_argument("--sources", required=True); p.add_argument("--download-dir", required=True)
    p = sub.add_parser("build")
    for k in ("--sources", "--download-dir", "--samples-dir", "--index", "--stats", "--data-root"):
        p.add_argument(k, required=True)
    a = ap.parse_args()
    {"candidates": cmd_candidates, "labelplan": cmd_labelplan, "rowplan": cmd_rowplan,
     "select": cmd_select, "tailplan": cmd_tailplan, "finalize": cmd_finalize,
     "fetchlist": cmd_fetchlist, "check": cmd_check, "build": cmd_build}[a.cmd](a)


if __name__ == "__main__":
    main()
