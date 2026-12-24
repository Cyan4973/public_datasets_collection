#!/usr/bin/env python3
"""CogWear (PhysioNet consumer-grade-wearables 1.0.0) Muse S raw EEG helper.

Subcommands:
  selftest        validate the zip-member reader, both CSV parsers, the lattice
                  classifier, the window fingerprints and the float64 writer on
                  synthetic inputs (run by download, build and verify)
  check-download  download helper: pinned zip size and central-directory hash,
                  member table, SHA256SUMS/LICENSE/README hashes, per-member
                  SHA-256 of all 85 muse_eeg.csv members and their headers
  build           emit one little-endian float64 [4, T] channel-major sample
                  per muse_eeg.csv recording plus the sample index and stats
  verify          independently re-parse every member (manual line splitting,
                  rational lattice test, struct packing) and check samples,
                  index, exclusions, stats, floors and manifest totals

Pure standard library; no network access (download.sh does all transfers).
"""
from __future__ import annotations

import argparse
import array
import collections
import csv
import hashlib
import io
import json
import math
import re
import statistics
import struct
import sys
import tomllib
import zipfile
import zlib
from fractions import Fraction
from pathlib import Path

DATASET_ID = "physionet_cogwear_muse_s_raw_eeg_microvolt_lattice_f64"
SERIES_ID = "cogwear_muse_s_raw_eeg_uv_4ch_f64"
VERSION = "1.0.0"
ZIP_NAME = "consumer-grade-wearables-1.0.0.zip"
ZIP_SIZE = 187_856_113
CD_OFFSET = 187_762_847              # central directory + EOCD run to end of file
CD_SHA256 = "fed6b155e36da8f13948ac5841d77f0cc935b604d34a24999390e2287e2f8b4c"
ZIP_ENTRIES = 548
PREFIX = "cogwear-can-we-detect-cognitive-effort-with-consumer-grade-wearables-1.0.0/"
SUMS_SHA256 = "9d1911dae8740be98608179ff45a30ca604f74b3712d8aa63bde3a35dc2a9510"
LICENSE_SHA256 = "bcdfcd4f31c790e30fb645dc36414907172405897adff329ad379eed85d12017"
README_SHA256 = "54f98b6b9a6063d3ac9b6dfff298d5fd96e7609d18a23159dfacd184acab24d5"
EXPECTED_MEMBERS = 85
EXPECTED_UNCOMPRESSED = 2_884_773_613

CHANNELS = ["RAW_TP9", "RAW_AF7", "RAW_AF8", "RAW_TP10"]
REQUIRED_COLUMNS = CHANNELS + ["HeadBandOn", "Elements", "time"]
# Lattice: value = k * 1100/2730 uV = k * 110/273 uV with integer ADC code k.
LAT_NUM, LAT_DEN = 110, 273
CODE_MIN, CODE_MAX = 0, 8191         # generous bound; observed codes are reported
LATTICE_CODE_TOL = 1e-9              # on-lattice iff |v*273/110 - k| <= 1e-9 code units
ULP_BUCKET_CAP = 8                   # ulp-distance histogram bucket "8" means >= 8 ulp
MAX_OFF_LATTICE_FRACTION = 1e-4      # more than this over the whole build is fatal
SAMPLE_RATE_HZ = 256.0
GAP_S = 1.0                          # forward time step above this is a counted gap (kept)
SPLICE_BACK_S = 1.0                  # a backward time step above this = spliced streams -> excluded
WINDOW = 32                          # rows per fingerprint window
ANCHOR_MOD = 32                      # anchor row if crc32(row bytes) % ANCHOR_MOD == 0
WINDOW_MIN_DISTINCT = 4              # informative window: >= this many distinct values per channel
OVERLAP_EXCLUDE_FRACTION = 0.05      # >= 5% informative windows seen earlier -> excluded
MIN_ROWS = 2560                      # fewer kept rows (10 s) -> excluded as degenerate
MIN_DISTINCT_CODES = 16              # any channel with fewer distinct codes -> excluded
MAX_EXCLUDED = 6
MIN_TOTAL_VALUES = 10_000
MIN_MEDIAN_VALUES = 1_000
NAME_RE = re.compile(
    r"^(pilot)/(\d+)/(baseline|cognitive_load)/muse_eeg\.csv$"
    r"|^(survey_gamification)/(\d+)/(pre|post)/(baseline|cognitive_load|survey)/muse_eeg\.csv$")
SCRIPT_DIR = Path(__file__).resolve().parent
MEMBER_TABLE = SCRIPT_DIR / "muse_members.tsv"
BIG_ENDIAN = sys.byteorder == "big"


def log(msg: str) -> None:
    print(msg, flush=True)


def fail(msg: str) -> None:
    raise SystemExit(f"FATAL: {msg}")


# --------------------------------------------------------------------------
# inventory
# --------------------------------------------------------------------------

def load_table() -> list[dict]:
    rows = []
    lines = MEMBER_TABLE.read_text(encoding="utf-8").splitlines()
    header = lines[0].split("\t")
    if header != ["path", "compressed_size", "uncompressed_size", "crc32", "local_header_offset", "sha256"]:
        fail("muse_members.tsv header changed")
    for line in lines[1:]:
        if not line:
            continue
        path, comp, uncomp, crc, off, sha = line.split("\t")
        if not NAME_RE.match(path):
            fail(f"unexpected member path {path}")
        rows.append({"path": path, "compressed_size": int(comp), "uncompressed_size": int(uncomp),
                     "crc32": int(crc, 16), "local_header_offset": int(off), "sha256": sha})
    if len(rows) != EXPECTED_MEMBERS or sum(r["uncompressed_size"] for r in rows) != EXPECTED_UNCOMPRESSED:
        fail("muse_members.tsv does not hold the pinned 85 members")
    if [r["path"] for r in rows] != sorted((r["path"] for r in rows), key=canonical_key):
        fail("muse_members.tsv is not in canonical order")
    return rows


def canonical_key(path: str) -> tuple:
    m = NAME_RE.match(path)
    if m.group(1):
        return (0, int(m.group(2)), 0, ["baseline", "cognitive_load", "survey"].index(m.group(3)))
    return (1, int(m.group(5)), {"pre": 0, "post": 1}[m.group(6)],
            ["baseline", "cognitive_load", "survey"].index(m.group(7)))


def sample_name(path: str) -> str:
    return path[: -len("/muse_eeg.csv")].replace("/", "_") + ".bin"


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def open_zip(zip_path: Path, table: list[dict]) -> zipfile.ZipFile:
    if zip_path.stat().st_size != ZIP_SIZE:
        fail(f"{zip_path} has {zip_path.stat().st_size} bytes, expected {ZIP_SIZE}")
    with zip_path.open("rb") as handle:
        handle.seek(CD_OFFSET)
        cd = handle.read()
    if hashlib.sha256(cd).hexdigest() != CD_SHA256:
        fail("zip central directory hash differs from the pinned release archive")
    zf = zipfile.ZipFile(zip_path)
    infos = zf.infolist()
    if len(infos) != ZIP_ENTRIES:
        fail(f"zip has {len(infos)} entries, expected {ZIP_ENTRIES}")
    by_name = {i.filename: i for i in infos}
    for row in table:
        info = by_name.get(PREFIX + row["path"])
        if info is None:
            fail(f"zip lacks member {row['path']}")
        got = (info.compress_size, info.file_size, info.CRC, info.header_offset, info.compress_type)
        want = (row["compressed_size"], row["uncompressed_size"], row["crc32"], row["local_header_offset"], zipfile.ZIP_DEFLATED)
        if got != want:
            fail(f"zip member {row['path']} metadata {got} != pinned {want}")
    muse = sorted(n for n in by_name if n.endswith("/muse_eeg.csv"))
    if len(muse) != EXPECTED_MEMBERS:
        fail(f"zip lists {len(muse)} muse_eeg.csv members, expected {EXPECTED_MEMBERS}")
    return zf


# --------------------------------------------------------------------------
# lattice classification (build path: float arithmetic + exact table)
# --------------------------------------------------------------------------

LATTICE = [float(Fraction(LAT_NUM * k, LAT_DEN)) for k in range(CODE_MAX + 1)]
LATTICE_ULP = [math.ulp(v) if v else math.ulp(LATTICE[1]) for v in LATTICE]


def classify_build(v: float) -> tuple[int, int]:
    """Return (code, ulp distance from the correctly rounded k*110/273, capped)
    or (-1, -1) when off-lattice. The CSV prints 16 significant digits, so
    values above ~512 uV sit several ulp from the exact lattice double."""
    if not math.isfinite(v):
        return -1, -1
    q = v * LAT_DEN / LAT_NUM
    k = round(q)
    if k < CODE_MIN or k > CODE_MAX or abs(q - k) > LATTICE_CODE_TOL:
        return -1, -1
    d = abs(v - LATTICE[k]) / LATTICE_ULP[k]
    return k, min(int(round(d)), ULP_BUCKET_CAP)


# --------------------------------------------------------------------------
# fingerprints (shared definition, implemented separately in build/verify)
# --------------------------------------------------------------------------

def window_fingerprints_build(chans: list[array.array]) -> list[bytes]:
    """Content-anchored 32-row windows over the row-packed <4d bytes."""
    n = len(chans[0])
    rowbytes = []
    for i in range(n):
        rowbytes.append(struct.pack("<4d", chans[0][i], chans[1][i], chans[2][i], chans[3][i]))
    out = []
    for i in range(n - WINDOW + 1):
        if zlib.crc32(rowbytes[i]) % ANCHOR_MOD:
            continue
        if any(len(set(c[i:i + WINDOW])) < WINDOW_MIN_DISTINCT for c in chans):
            continue
        out.append(hashlib.sha1(b"".join(rowbytes[i:i + WINDOW])).digest())
    return out


# --------------------------------------------------------------------------
# build-path parser (csv module)
# --------------------------------------------------------------------------

def parse_member_build(stream) -> dict:
    text = io.TextIOWrapper(stream, encoding="ascii", newline="")
    reader = csv.reader(text)
    header = next(reader)
    missing = [c for c in REQUIRED_COLUMNS if c not in header]
    if missing:
        fail(f"header lacks {missing}")
    idx = [header.index(c) for c in CHANNELS]
    i_el, i_hb, i_t = header.index("Elements"), header.index("HeadBandOn"), header.index("time")
    width = len(header)
    chans = [array.array("d") for _ in CHANNELS]
    codes = [set() for _ in CHANNELS]
    st = {"header_sha256": hashlib.sha256(",".join(header).encode()).hexdigest(),
          "rows_total": 0, "rows_kept": 0, "rows_dropped_all_blank": 0,
          "rows_dropped_partial_blank": 0, "dropped_with_element": 0,
          "elements": collections.Counter(), "headbandon": collections.Counter(),
          "ulp": collections.Counter(), "off_lattice": 0, "code_zero": 0,
          "back_steps": 0, "max_back_s": 0.0, "gaps": 0, "max_gap_s": 0.0}
    prev_t = None
    t_first = t_last = None
    for row in reader:
        st["rows_total"] += 1
        if len(row) != width:
            fail(f"row {st['rows_total']} has {len(row)} fields, header has {width}")
        if row[i_el]:
            st["elements"][row[i_el]] += 1
        fields = [row[i] for i in idx]
        blanks = sum(1 for f in fields if f == "")
        if blanks:
            if blanks == 4:
                st["rows_dropped_all_blank"] += 1
            else:
                st["rows_dropped_partial_blank"] += 1
            if row[i_el]:
                st["dropped_with_element"] += 1
            continue
        for j, f in enumerate(fields):
            v = float(f)
            if not math.isfinite(v):
                fail(f"non-finite {CHANNELS[j]} value {f!r} at row {st['rows_total']}")
            k, d = classify_build(v)
            if k < 0:
                st["off_lattice"] += 1
            else:
                st["ulp"][d] += 1
                codes[j].add(k)
                if k == 0:
                    st["code_zero"] += 1
            chans[j].append(v)
        st["rows_kept"] += 1
        st["headbandon"][row[i_hb]] += 1
        t = float(row[i_t])
        if not math.isfinite(t):
            fail(f"non-finite time at row {st['rows_total']}")
        if t_first is None:
            t_first = t
        t_last = t
        if prev_t is not None:
            dt = t - prev_t
            if dt < 0:
                st["back_steps"] += 1
                st["max_back_s"] = max(st["max_back_s"], -dt)
            elif dt > GAP_S:
                st["gaps"] += 1
                st["max_gap_s"] = max(st["max_gap_s"], dt)
        prev_t = t
    st["duration_s"] = (t_last - t_first) if t_first is not None else 0.0
    st["distinct_codes"] = [len(c) for c in codes]
    st["code_min"] = [min(c) if c else -1 for c in codes]
    st["code_max"] = [max(c) if c else -1 for c in codes]
    st["elements"] = dict(sorted(st["elements"].items()))
    st["headbandon"] = dict(sorted(st["headbandon"].items()))
    st["ulp"] = {str(k): v for k, v in sorted(st["ulp"].items())}
    return {"chans": chans, "stats": st}


def pack_channel_major(chans: list[array.array]) -> bytes:
    out = array.array("d")
    for c in chans:
        out.extend(c)
    if BIG_ENDIAN:
        out.byteswap()
    return out.tobytes()


def decide_exclusion(path: str, st: dict, overlap: float, sha: str, seen_sha: set) -> str:
    if sha in seen_sha:
        return "byte_identical_duplicate_member"
    if st["max_back_s"] > SPLICE_BACK_S:
        return f"spliced_streams_backward_time_step_{st['max_back_s']:.3f}s"
    if overlap >= OVERLAP_EXCLUDE_FRACTION:
        return f"content_overlap_with_earlier_recording_{overlap:.4f}"
    if st["rows_kept"] < MIN_ROWS:
        return f"degenerate_too_few_rows_{st['rows_kept']}"
    if min(st["distinct_codes"]) < MIN_DISTINCT_CODES:
        return f"degenerate_channel_distinct_codes_{min(st['distinct_codes'])}"
    return ""


# --------------------------------------------------------------------------
# verify-path parser (manual splitting, rational lattice)
# --------------------------------------------------------------------------

NUM_RE = re.compile(r"^-?[0-9]+(?:\.[0-9]+)?(?:[eE][-+]?[0-9]+)?$")


def lattice_rational(text: str, cache: dict) -> tuple[int, int]:
    hit = cache.get(text)
    if hit is not None:
        return hit
    if not NUM_RE.match(text):
        fail(f"malformed number {text!r}")
    v = float(text)
    q = Fraction(v) * LAT_DEN / LAT_NUM          # exact code-domain value
    k = math.floor(q + Fraction(1, 2))
    res = (-1, -1)
    if CODE_MIN <= k <= CODE_MAX:
        exact = Fraction(LAT_NUM * k, LAT_DEN)
        nearest = float(exact)
        unit = math.ulp(nearest) if nearest else math.ulp(float(Fraction(LAT_NUM, LAT_DEN)))
        dist = abs(Fraction(v) - Fraction(nearest)) / Fraction(unit)
        # residual in code units, exact rational arithmetic
        if abs(q - k) <= Fraction(1, 10**9):
            res = (k, min(round(dist), ULP_BUCKET_CAP))
    cache[text] = res
    return res


def parse_member_verify(raw: bytes) -> dict:
    text = raw.decode("ascii")
    if '"' in text:
        fail("quoted CSV field (manual splitter assumes none)")
    lines = text.split("\r\n")
    if lines[-1] != "":
        fail("member does not end with CRLF")
    lines.pop()
    header = lines[0].split(",")
    pos = {c: header.index(c) for c in REQUIRED_COLUMNS}
    cols = [pos[c] for c in CHANNELS]
    vals: list[list[float]] = [[], [], [], []]
    cache: dict = {}
    ulp = collections.Counter()
    off = 0
    allblank = partial = with_el = 0
    hb = collections.Counter()
    back = 0
    maxback = 0.0
    gaps = 0
    codes = [set(), set(), set(), set()]
    times = []
    for n, line in enumerate(lines[1:], 1):
        parts = line.split(",")
        if len(parts) != len(header):
            fail(f"line {n}: {len(parts)} fields")
        f = [parts[c] for c in cols]
        empty = f.count("")
        if empty:
            if empty == 4:
                allblank += 1
            else:
                partial += 1
            if parts[pos["Elements"]] != "":
                with_el += 1
            continue
        for j in range(4):
            k, d = lattice_rational(f[j], cache)
            v = float(f[j])
            if v != v or v in (math.inf, -math.inf):
                fail("non-finite value")
            if k < 0:
                off += 1
            else:
                ulp[d] += 1
                codes[j].add(k)
            vals[j].append(v)
        hb[parts[pos["HeadBandOn"]]] += 1
        times.append(float(parts[pos["time"]]))
    for a, b in zip(times, times[1:]):
        if b < a:
            back += 1
            maxback = max(maxback, a - b)
        elif b - a > GAP_S:
            gaps += 1
    return {"vals": vals, "rows_total": len(lines) - 1, "rows_kept": len(vals[0]),
            "all_blank": allblank, "partial": partial, "with_el": with_el,
            "ulp": {str(k): v for k, v in sorted(ulp.items())}, "off": off,
            "hb": dict(sorted(hb.items())), "back": back, "maxback": maxback, "gaps": gaps,
            "distinct": [len(c) for c in codes],
            "header_sha256": hashlib.sha256(lines[0].encode()).hexdigest()}


def window_fingerprints_verify(vals: list[list[float]]) -> list[bytes]:
    n = len(vals[0])
    packed = struct.pack(f"<{4 * n}d", *[x for row in zip(*vals) for x in row])
    mv = memoryview(packed)
    out = []
    step = 32  # bytes per row (4 doubles)
    for i in range(n - WINDOW + 1):
        if zlib.crc32(mv[i * step:(i + 1) * step]) % ANCHOR_MOD != 0:
            continue
        ok = True
        for j in range(4):
            if len(set(vals[j][i:i + WINDOW])) < WINDOW_MIN_DISTINCT:
                ok = False
                break
        if ok:
            out.append(hashlib.sha1(mv[i * step:(i + WINDOW) * step]).digest())
    return out


# --------------------------------------------------------------------------
# selftest
# --------------------------------------------------------------------------

def synthetic_csv(rows: list[list[str]]) -> bytes:
    hdr = ("Delta_TP9,RAW_TP9,RAW_AF7,RAW_AF8,RAW_TP10,AUX_RIGHT,HeadBandOn,Elements,time").split(",")
    out = [",".join(hdr)]
    for r in rows:
        out.append(",".join(r))
    return ("\r\n".join(out) + "\r\n").encode("ascii")


def cmd_selftest(_args) -> None:
    lat = lambda k: "%.16g" % (k * 1100 / 2730)
    rows = []
    for i in range(300):
        ks = [(1367 + 37 * i) % 4096, (i * i) % 4096, 2000 + (i % 7), 4095 - i]
        rows.append(["0.5"] + [lat(k) for k in ks] + [lat(9), "1.0", "", f"{1760000000 + i / 256:.3f}"])
    rows.insert(10, [""] * 7 + ["/muse/elements/blink", "1760000000.5"])
    rows.insert(20, [""] * 7 + ["/Marker/1", "1760000000.6"])
    # a value one ulp off the lattice double and a value printed with 17 digits
    rows[30][1] = repr(math.nextafter(LATTICE[1500], math.inf))
    rows[31][2] = "%.17g" % LATTICE[77]
    blob = synthetic_csv(rows)
    b = parse_member_build(io.BytesIO(blob))
    v = parse_member_verify(blob)
    st = b["stats"]
    assert st["rows_total"] == 302 and st["rows_kept"] == 300, st
    assert st["rows_dropped_all_blank"] == 2 and st["dropped_with_element"] == 2
    assert st["off_lattice"] == 0 and v["off"] == 0, (st["off_lattice"], v["off"])
    assert st["ulp"] == v["ulp"], (st["ulp"], v["ulp"])
    assert st["ulp"].get("1", 0) >= 1
    assert [list(c) for c in b["chans"]] == v["vals"]
    assert st["back_steps"] == 0 and v["back"] == 0
    # values are stored exactly as printed (float(text)), not recomputed
    assert b["chans"][0][28] == math.nextafter(LATTICE[1500], math.inf)
    blob_bytes = pack_channel_major(b["chans"])
    n = 300
    ref = struct.pack(f"<{4 * n}d", *(v["vals"][0] + v["vals"][1] + v["vals"][2] + v["vals"][3]))
    assert blob_bytes == ref
    assert struct.unpack_from("<d", blob_bytes, 8 * n)[0] == v["vals"][1][0]  # channel-major
    fb = window_fingerprints_build(b["chans"])
    fv = window_fingerprints_verify(v["vals"])
    assert fb == fv and len(fb) > 0, (len(fb), len(fv))
    # off-lattice detection on both paths
    bad = [r[:] for r in rows]
    bad[40][1] = "800.123"
    bad[41][3] = "-0.4029304029304029"
    sb = parse_member_build(io.BytesIO(synthetic_csv(bad)))["stats"]
    sv = parse_member_verify(synthetic_csv(bad))
    assert sb["off_lattice"] == 2 and sv["off"] == 2, (sb["off_lattice"], sv["off"])
    # backward time step
    back = [r[:] for r in rows]
    back[100][-1] = "1759999990.000"
    sb = parse_member_build(io.BytesIO(synthetic_csv(back)))["stats"]
    assert sb["back_steps"] == 1 and sb["max_back_s"] > SPLICE_BACK_S
    assert parse_member_verify(synthetic_csv(back))["maxback"] == sb["max_back_s"]
    # non-finite is fatal
    for txt in ("nan", "inf"):
        nf = [r[:] for r in rows]
        nf[50][2] = txt
        try:
            parse_member_build(io.BytesIO(synthetic_csv(nf)))
        except SystemExit:
            pass
        else:
            raise AssertionError("non-finite accepted by build parser")
        try:
            parse_member_verify(synthetic_csv(nf))
        except SystemExit:
            pass
        else:
            raise AssertionError("non-finite accepted by verify parser")
    # lattice table sanity
    assert classify_build(802.6373626373627)[0] == 1992
    assert lattice_rational("802.6373626373627", {})[0] == 1992
    # zip member streaming round trip
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr(PREFIX + "pilot/0/baseline/muse_eeg.csv", blob)
    with zipfile.ZipFile(io.BytesIO(buf.getvalue())) as zf:
        with zf.open(PREFIX + "pilot/0/baseline/muse_eeg.csv") as fh:
            again = parse_member_build(fh)
    assert pack_channel_major(again["chans"]) == blob_bytes
    assert sample_name("survey_gamification/11/post/cognitive_load/muse_eeg.csv") == "survey_gamification_11_post_cognitive_load.bin"
    log("selftest ok")


# --------------------------------------------------------------------------
# download check
# --------------------------------------------------------------------------

def cmd_check_download(args) -> None:
    table = load_table()
    zip_path = Path(args.zip)
    zf = open_zip(zip_path, table)
    small = {"SHA256SUMS.txt": SUMS_SHA256, "LICENSE.txt": LICENSE_SHA256, "README.md": README_SHA256}
    blobs = {}
    for name, want in small.items():
        data = zf.read(PREFIX + name)
        if hashlib.sha256(data).hexdigest() != want:
            fail(f"{name} inside the zip does not match the pinned hash")
        blobs[name] = data
    sums = {}
    for line in blobs["SHA256SUMS.txt"].decode("utf-8").splitlines():
        if line.strip():
            h, p = line.split(None, 1)
            sums[p.strip()] = h
    muse_sums = {p: h for p, h in sums.items() if p.endswith("/muse_eeg.csv")}
    if muse_sums != {r["path"]: r["sha256"] for r in table}:
        fail("SHA256SUMS.txt muse_eeg.csv entries differ from muse_members.tsv")
    if not blobs["LICENSE.txt"].startswith(b"## ODC Open Database License (ODbL)"):
        fail("LICENSE.txt is not the ODbL text")
    if b"muse_eeg.csv - Delta, Theta, Alpha" not in blobs["README.md"]:
        fail("README.md no longer describes muse_eeg.csv")
    headers = collections.Counter()
    for row in table:
        digest = hashlib.sha256()
        first = b""
        with zf.open(PREFIX + row["path"]) as fh:
            for chunk in iter(lambda: fh.read(1 << 22), b""):
                if not first:
                    first = chunk[:4096]
                digest.update(chunk)
        if digest.hexdigest() != row["sha256"]:
            fail(f"{row['path']}: SHA-256 mismatch")
        header = first.split(b"\r\n", 1)[0].decode("ascii").split(",")
        missing = [c for c in REQUIRED_COLUMNS if c not in header]
        if missing:
            fail(f"{row['path']}: header lacks {missing}")
        headers[",".join(header)] += 1
    if len(headers) != 1:
        log(f"WARNING: {len(headers)} distinct muse_eeg.csv headers: {dict(headers)}")
    zip_sha = sha256_file(zip_path)
    Path(args.marker).write_text(json.dumps({
        "zip": ZIP_NAME, "zip_size": ZIP_SIZE, "zip_sha256": zip_sha,
        "central_directory_sha256": CD_SHA256, "members_checked": len(table),
        "distinct_headers": len(headers)}, indent=2) + "\n")
    log(f"download_ok members={len(table)} distinct_headers={len(headers)} zip_sha256={zip_sha}")


# --------------------------------------------------------------------------
# build
# --------------------------------------------------------------------------

def cmd_build(args) -> None:
    cmd_selftest(args)
    table = load_table()
    data_root = Path(args.data_root)
    zf = open_zip(Path(args.zip), table)
    samples_dir = Path(args.samples_root) / SERIES_ID
    samples_dir.mkdir(parents=True, exist_ok=True)
    for old in samples_dir.glob("*.bin"):
        old.unlink()
    index_path = Path(args.index)
    index_path.parent.mkdir(parents=True, exist_ok=True)
    stats_path = Path(args.stats)
    stats_path.parent.mkdir(parents=True, exist_ok=True)
    seen_windows: set[bytes] = set()
    seen_sha: set[str] = set()
    per_file = []
    index_rows = []
    agg = hashlib.sha256()
    headers = collections.Counter()
    for row in table:
        with zf.open(PREFIX + row["path"]) as fh:
            parsed = parse_member_build(fh)
        st = parsed["stats"]
        headers[st["header_sha256"]] += 1
        chans = parsed["chans"]
        fps = window_fingerprints_build(chans)
        overlap = (sum(1 for f in fps if f in seen_windows) / len(fps)) if fps else 0.0
        reason = decide_exclusion(row["path"], st, overlap, row["sha256"], seen_sha)
        seen_sha.add(row["sha256"])
        entry = {"path": row["path"], "excluded": reason, "windows": len(fps),
                 "windows_seen_earlier": sum(1 for f in fps if f in seen_windows),
                 **{k: v for k, v in st.items()}}
        if not reason:
            seen_windows.update(fps)
            payload = pack_channel_major(chans)
            name = sample_name(row["path"])
            out = samples_dir / name
            out.write_bytes(payload)
            agg.update(payload)
            stored = array.array("d", payload)
            if BIG_ENDIAN:
                stored.byteswap()
            n = len(chans[0])
            chan_minmax = []
            for j in range(4):
                seg = stored[j * n:(j + 1) * n]
                lo, hi = min(seg), max(seg)
                if lo == hi:
                    fail(f"{row['path']}: constant channel {CHANNELS[j]}")
                chan_minmax.append([lo, hi])
            sha = hashlib.sha256(payload).hexdigest()
            entry["sample_sha256"] = sha
            index_rows.append({
                "dataset_id": DATASET_ID, "series_id": SERIES_ID,
                "sample_path": str(out.relative_to(data_root)),
                "numeric_kind": "float", "bit_width": 64, "float_format": "ieee754",
                "endianness": "little", "element_size_bytes": 8,
                "sample_size_bytes": len(payload), "value_count": 4 * n,
                "shape": [4, n], "channel_order": CHANNELS, "sample_rate_hz": SAMPLE_RATE_HZ,
                "source_member": row["path"], "source_sha256": row["sha256"],
                "min": min(x[0] for x in chan_minmax), "max": max(x[1] for x in chan_minmax),
                "channel_min_max": chan_minmax, "sha256": sha,
            })
        per_file.append(entry)
        log(f"{row['path']}: rows={st['rows_total']} kept={st['rows_kept']} blank={st['rows_dropped_all_blank']}"
            f" partial={st['rows_dropped_partial_blank']} off_lattice={st['off_lattice']} ulp={st['ulp']}"
            f" hb={st['headbandon']} back={st['back_steps']}/{st['max_back_s']:.3f}s gaps={st['gaps']}"
            f" overlap={overlap:.4f} distinct={st['distinct_codes']} {('EXCLUDED ' + reason) if reason else 'kept'}")
    excluded = [e for e in per_file if e["excluded"]]
    if len(excluded) > MAX_EXCLUDED:
        fail(f"{len(excluded)} recordings excluded (> {MAX_EXCLUDED}); rules need review")
    total_values = sum(r["value_count"] for r in index_rows)
    off = sum(e["off_lattice"] for e in per_file)
    on = sum(sum(e["ulp"].values()) for e in per_file)
    if off > MAX_OFF_LATTICE_FRACTION * (on + off):
        fail(f"{off} off-lattice values of {on + off}; the 110/273 uV lattice claim does not hold")
    ulp_tot = collections.Counter()
    for e in per_file:
        ulp_tot.update({k: v for k, v in e["ulp"].items()})
    counts = sorted(r["value_count"] for r in index_rows)
    with index_path.open("w", encoding="utf-8") as fh:
        for r in index_rows:
            fh.write(json.dumps(r, sort_keys=True) + "\n")
    summary = {
        "dataset_id": DATASET_ID, "series_id": SERIES_ID,
        "members": len(table), "samples": len(index_rows), "excluded": [{"path": e["path"], "reason": e["excluded"]} for e in excluded],
        "total_values": total_values, "total_bytes": 8 * total_values,
        "median_values": statistics.median(counts), "min_values": counts[0], "max_values": counts[-1],
        "aggregate_sha256": agg.hexdigest(),
        "rows_total": sum(e["rows_total"] for e in per_file),
        "rows_dropped_all_blank": sum(e["rows_dropped_all_blank"] for e in per_file),
        "rows_dropped_partial_blank": sum(e["rows_dropped_partial_blank"] for e in per_file),
        "dropped_with_element": sum(e["dropped_with_element"] for e in per_file),
        "off_lattice_values": off, "lattice_ulp_histogram": dict(sorted(ulp_tot.items())),
        "kept_rows_headbandon_not_1": sum(v for e in per_file if not e["excluded"] for k, v in e["headbandon"].items() if k != "1.0"),
        "code_zero_values_kept": sum(e["code_zero"] for e in per_file if not e["excluded"]),
        "distinct_header_variants": len(headers),
        "files": per_file,
    }
    stats_path.write_text(json.dumps(summary, indent=1, sort_keys=True) + "\n")
    log(f"build_ok samples={len(index_rows)} values={total_values} bytes={8 * total_values}"
        f" median={summary['median_values']} excluded={len(excluded)} off_lattice={off}"
        f" ulp={summary['lattice_ulp_histogram']} headers={len(headers)} aggregate_sha256={agg.hexdigest()}")


# --------------------------------------------------------------------------
# verify
# --------------------------------------------------------------------------

def cmd_verify(args) -> None:
    cmd_selftest(args)
    table = load_table()
    data_root = Path(args.data_root)
    zf = open_zip(Path(args.zip), table)
    stats = json.loads(Path(args.stats).read_text())
    files = {e["path"]: e for e in stats["files"]}
    index = [json.loads(l) for l in Path(args.index).read_text().splitlines() if l.strip()]
    by_member = {r["source_member"]: r for r in index}
    seen: set[bytes] = set()
    seen_sha: set[str] = set()
    agg = hashlib.sha256()
    excluded = []
    total_values = 0
    counts = []
    for row in table:
        raw = zf.read(PREFIX + row["path"])
        if hashlib.sha256(raw).hexdigest() != row["sha256"]:
            fail(f"{row['path']}: SHA-256 mismatch")
        p = parse_member_verify(raw)
        e = files[row["path"]]
        checks = {
            "rows_total": (p["rows_total"], e["rows_total"]),
            "rows_kept": (p["rows_kept"], e["rows_kept"]),
            "all_blank": (p["all_blank"], e["rows_dropped_all_blank"]),
            "partial": (p["partial"], e["rows_dropped_partial_blank"]),
            "with_element": (p["with_el"], e["dropped_with_element"]),
            "off_lattice": (p["off"], e["off_lattice"]),
            "ulp": (p["ulp"], e["ulp"]),
            "headbandon": (p["hb"], e["headbandon"]),
            "back_steps": (p["back"], e["back_steps"]),
            "gaps": (p["gaps"], e["gaps"]),
            "distinct": (p["distinct"], e["distinct_codes"]),
            "header": (p["header_sha256"], e["header_sha256"]),
        }
        for key, (got, want) in checks.items():
            if got != want:
                fail(f"{row['path']}: {key} re-derived {got} != build stats {want}")
        if abs(p["maxback"] - e["max_back_s"]) > 1e-9:
            fail(f"{row['path']}: max backward step differs")
        fps = window_fingerprints_verify(p["vals"])
        hits = sum(1 for f in fps if f in seen)
        if (len(fps), hits) != (e["windows"], e["windows_seen_earlier"]):
            fail(f"{row['path']}: fingerprints {(len(fps), hits)} != build {(e['windows'], e['windows_seen_earlier'])}")
        overlap = hits / len(fps) if fps else 0.0
        if row["sha256"] in seen_sha:
            reason = "byte_identical_duplicate_member"
        elif p["maxback"] > SPLICE_BACK_S:
            reason = "spliced"
        elif overlap >= OVERLAP_EXCLUDE_FRACTION:
            reason = "overlap"
        elif p["rows_kept"] < MIN_ROWS or min(p["distinct"]) < MIN_DISTINCT_CODES:
            reason = "degenerate"
        else:
            reason = ""
        seen_sha.add(row["sha256"])
        if bool(reason) != bool(e["excluded"]):
            fail(f"{row['path']}: exclusion re-derived {reason!r} vs build {e['excluded']!r}")
        if reason:
            excluded.append(row["path"])
            if row["path"] in by_member:
                fail(f"{row['path']}: excluded but indexed")
            continue
        seen.update(fps)
        n = p["rows_kept"]
        flat = p["vals"][0] + p["vals"][1] + p["vals"][2] + p["vals"][3]
        expect = struct.pack(f"<{4 * n}d", *flat)
        ir = by_member.get(row["path"])
        if ir is None:
            fail(f"{row['path']}: kept but not indexed")
        sample = data_root / ir["sample_path"]
        got = sample.read_bytes()
        if got != expect:
            fail(f"{row['path']}: sample bytes differ from the independent re-parse")
        agg.update(got)
        want_meta = {"dataset_id": DATASET_ID, "series_id": SERIES_ID, "numeric_kind": "float",
                     "bit_width": 64, "float_format": "ieee754", "endianness": "little",
                     "element_size_bytes": 8, "sample_size_bytes": len(got), "value_count": 4 * n,
                     "shape": [4, n], "sha256": hashlib.sha256(got).hexdigest(),
                     "sample_path": f"samples/{DATASET_ID}/{SERIES_ID}/{sample_name(row['path'])}"}
        for k, v in want_meta.items():
            if ir.get(k) != v:
                fail(f"{row['path']}: index {k}={ir.get(k)!r} expected {v!r}")
        stored = struct.unpack(f"<{4 * n}d", got)
        mm = []
        for j in range(4):
            seg = stored[j * n:(j + 1) * n]
            if any(math.isnan(x) or math.isinf(x) for x in seg):
                fail(f"{row['path']}: non-finite stored value")
            lo, hi = min(seg), max(seg)
            if lo == hi or len(set(seg)) < MIN_DISTINCT_CODES:
                fail(f"{row['path']}: degenerate channel {CHANNELS[j]}")
            mm.append([lo, hi])
        if ir["channel_min_max"] != mm or ir["min"] != min(x[0] for x in mm) or ir["max"] != max(x[1] for x in mm):
            fail(f"{row['path']}: index min/max differ from stored values")
        total_values += 4 * n
        counts.append(4 * n)
    if len(index) != len(counts):
        fail(f"index has {len(index)} rows, verify kept {len(counts)}")
    if sorted(excluded) != sorted(x["path"] for x in stats["excluded"]):
        fail("excluded list differs from stats")
    if agg.hexdigest() != stats["aggregate_sha256"]:
        fail("aggregate sha256 differs from stats")
    if total_values < MIN_TOTAL_VALUES or statistics.median(counts) < MIN_MEDIAN_VALUES:
        fail("primary floor not met")
    on = sum(sum(files[r["path"]]["ulp"].values()) for r in table)
    off = sum(files[r["path"]]["off_lattice"] for r in table)
    if off > MAX_OFF_LATTICE_FRACTION * (on + off):
        fail("off-lattice fraction above limit")
    extra = sorted(p.name for p in (Path(args.samples_root) / SERIES_ID).glob("*")
                   if p.name not in {sample_name(m) for m in by_member})
    if extra:
        fail(f"stray files in samples dir: {extra[:5]}")
    manifest = tomllib.loads(Path(args.manifest).read_text(encoding="utf-8"))
    series = [s for s in manifest["series"] if s["id"] == SERIES_ID]
    if len(series) != 1:
        fail("manifest lacks the series")
    s = series[0]
    if s["sample_count"] != len(counts) or s["total_size_bytes"] != 8 * total_values:
        fail(f"manifest sample_count/total_size_bytes {s['sample_count']}/{s['total_size_bytes']}"
             f" != realized {len(counts)}/{8 * total_values}")
    log(f"verify_ok samples={len(counts)} values={total_values} bytes={8 * total_values}"
        f" median={statistics.median(counts)} excluded={len(excluded)} aggregate_sha256={agg.hexdigest()}")


def main() -> None:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("selftest")
    c = sub.add_parser("check-download")
    c.add_argument("--zip", required=True)
    c.add_argument("--marker", required=True)
    for name in ("build", "verify"):
        p = sub.add_parser(name)
        p.add_argument("--zip", required=True)
        p.add_argument("--samples-root", required=True)
        p.add_argument("--index", required=True)
        p.add_argument("--stats", required=True)
        p.add_argument("--data-root", required=True)
        if name == "verify":
            p.add_argument("--manifest", required=True)
    args = ap.parse_args()
    {"selftest": cmd_selftest, "check-download": cmd_check_download,
     "build": cmd_build, "verify": cmd_verify}[args.cmd](args)


if __name__ == "__main__":
    main()
