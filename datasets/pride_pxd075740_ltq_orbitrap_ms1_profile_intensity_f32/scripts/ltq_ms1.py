#!/usr/bin/env python3
"""PRIDE PXD075740 LTQ Orbitrap XL MS1 profile intensity decoder (pure stdlib).

The recipe never downloads whole mzML runs. Per pinned run it fetches
  * the first 32 KiB (header: instrument, software, spectrumList count),
  * the indexedmzML <indexList> tail (indexListOffset .. EOF), and
  * one byte range holding the complete <spectrum> elements with spectrum
    index in [floor(0.40*N), floor(0.50*N)), N = spectra in the run.
The range boundaries are exact index offsets, so the range starts at
'<spectrum index=...' and stops right before the next spectrum.

Subcommands
  plan       print the deterministic spectrum window of an index tail
  check-head / check-index / check-range
             download-time validation of the three pieces of one run
  extract    build: ElementTree decoder -> one float32 sample per MS1 spectrum
  verify     independent line/regex decoder; compares every index row,
             sample SHA-256, floors and manifest totals
  selftest   exercises both decoders and the policy on synthetic spectra

Spectrum policy (shared):
  * every spectrum is ms level 1 or 2;
  * ms level 2 must be 'MSn spectrum' + 'centroid spectrum' (ITMS CID or FTMS
    HCD peak lists); skipped, arrays never decoded;
  * ms level 1 must be 'MS1 spectrum' + 'positive scan' + 'profile spectrum'
    with filter string exactly 'FTMS + p NSI Full ms [300.00-2000.00]';
    anything else is fatal (the run would be dropped, never mixed);
  * MS1 carries exactly one m/z and one intensity array, each declared exactly
    {64-bit float MS:1000523, zlib MS:1000574, array kind};
  * decoded length == 8 * defaultArrayLength for both arrays; m/z finite,
    strictly increasing, in [250, 2100]; intensity finite and >= 0;
  * EVERY intensity value must be float32-exact (round trip through binary32),
    otherwise fatal; the emitted float32 is therefore lossless;
  * MS1 with defaultArrayLength == 0 emit nothing and are counted.
"""
from __future__ import annotations

import argparse
import array
import base64
import hashlib
import json
import math
import re
import statistics
import struct
import sys
import xml.etree.ElementTree as ET
import zlib
from pathlib import Path

DATASET_ID = "pride_pxd075740_ltq_orbitrap_ms1_profile_intensity_f32"
SERIES_ID = "ltq_orbitrap_ms1_profile_intensity_f32"
SCRIPT_DIR = Path(__file__).resolve().parent
RUNS_TSV = SCRIPT_DIR / "runs.tsv"

WINDOW_LO, WINDOW_HI = 0.40, 0.50
HEAD_BYTES = 32768

ACC_MS_LEVEL = "MS:1000511"
ACC_MS1 = "MS:1000579"
ACC_MSN = "MS:1000580"
ACC_POS = "MS:1000130"
ACC_NEG = "MS:1000129"
ACC_CENTROID = "MS:1000127"
ACC_PROFILE = "MS:1000128"
ACC_FILTER = "MS:1000512"
ACC_SST = "MS:1000016"
ACC_F64 = "MS:1000523"
ACC_ZLIB = "MS:1000574"
ACC_MZ = "MS:1000514"
ACC_INT = "MS:1000515"
ALLOWED_ARRAY_ACCS = {ACC_F64, ACC_ZLIB, ACC_MZ, ACC_INT}
MS1_FILTER = "FTMS + p NSI Full ms [300.00-2000.00]"
MZ_MIN, MZ_MAX = 250.0, 2100.0
NATIVE_ID_RE = re.compile(r"controllerType=0 controllerNumber=1 scan=(\d+)")

RUN_FIELDS = ["name", "condition", "file_size", "index_list_offset", "file_sha1", "spectra",
              "head_sha256", "index_sha256", "first_spectrum", "last_spectrum",
              "range_start", "range_end", "range_sha256"]
INT_FIELDS = {"file_size", "index_list_offset", "spectra", "first_spectrum", "last_spectrum",
              "range_start", "range_end"}


class DecodeError(ValueError):
    pass


# ---------------------------------------------------------------- pins / paths

def load_runs(path: Path = RUNS_TSV) -> list[dict]:
    runs = []
    for line in path.read_text().splitlines():
        if not line.strip() or line.startswith("#"):
            continue
        parts = line.split("\t")
        if len(parts) != len(RUN_FIELDS):
            raise DecodeError(f"runs.tsv: bad column count in {line[:60]!r}")
        r = dict(zip(RUN_FIELDS, parts))
        for k in INT_FIELDS:
            r[k] = int(r[k])
        if not re.fullmatch(r"[A-Za-z0-9]+", r["condition"]):
            raise DecodeError(f"runs.tsv: bad condition {r['condition']!r}")
        for k in ("head_sha256", "index_sha256", "range_sha256"):
            if not re.fullmatch(r"[0-9a-f]{64}", r[k]):
                raise DecodeError(f"runs.tsv: {r['name']}: {k} must be a pinned SHA-256")
        runs.append(r)
    names = [r["name"] for r in runs]
    if names != sorted(names) or len(set(names)) != len(names):
        raise DecodeError("runs.tsv must be sorted by name and unique")
    return runs


def get_run(name: str) -> dict:
    for r in load_runs():
        if r["name"] == name:
            return r
    raise DecodeError(f"run {name!r} not pinned in runs.tsv")


def stem(run: dict) -> str:
    return run["name"][:-len(".mzML")]


def piece_paths(downloads: Path, run: dict) -> dict:
    s = stem(run)
    return {
        "head": downloads / "heads" / f"{s}.head.xml",
        "index": downloads / "index" / f"{s}.indexList.xml",
        "range": downloads / "ranges" / f"{s}.spectra_{run['first_spectrum']}_{run['last_spectrum']}.xml",
    }


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 22), b""):
            h.update(chunk)
    return h.hexdigest()


# ---------------------------------------------------------------- index tail

def parse_index(blob: bytes, ctx: str, index_list_offset: int | None = None,
                file_sha1: str | None = None) -> list[tuple[str, int]]:
    if not blob.startswith(b"<indexList"):
        raise DecodeError(f"{ctx}: index tail does not start with <indexList")
    m = re.search(rb"<indexListOffset>(\d+)</indexListOffset>\s*<fileChecksum>([0-9a-f]{40})</fileChecksum>\s*</indexedmzML>\s*$", blob)
    if not m:
        raise DecodeError(f"{ctx}: indexedmzML footer not found")
    if index_list_offset is not None and int(m.group(1)) != index_list_offset:
        raise DecodeError(f"{ctx}: indexListOffset {int(m.group(1))} != pinned {index_list_offset}")
    if file_sha1 is not None and m.group(2).decode() != file_sha1:
        raise DecodeError(f"{ctx}: fileChecksum {m.group(2).decode()} != pinned {file_sha1}")
    sm = re.search(rb'<index name="spectrum">(.*?)</index>', blob, re.S)
    if not sm:
        raise DecodeError(f"{ctx}: no spectrum index")
    entries = [(ref.decode(), int(off)) for ref, off in re.findall(rb'<offset idRef="([^"]+)">(\d+)</offset>', sm.group(1))]
    if not entries:
        raise DecodeError(f"{ctx}: empty spectrum index")
    offs = [o for _, o in entries]
    if any(b <= a for a, b in zip(offs, offs[1:])):
        raise DecodeError(f"{ctx}: spectrum offsets not strictly increasing")
    if index_list_offset is not None and offs[-1] >= index_list_offset:
        raise DecodeError(f"{ctx}: spectrum offset beyond indexList")
    for ref, _ in entries:
        if not NATIVE_ID_RE.fullmatch(ref):
            raise DecodeError(f"{ctx}: unexpected native id {ref!r}")
    return entries


def plan_window(entries: list[tuple[str, int]]) -> dict:
    n = len(entries)
    first = math.floor(WINDOW_LO * n)
    stop = math.floor(WINDOW_HI * n)  # exclusive; spectrum `stop` exists because stop < n
    if not 0 <= first < stop < n:
        raise DecodeError("window out of range")
    return {"spectra": n, "first_spectrum": first, "last_spectrum": stop - 1,
            "range_start": entries[first][1], "range_end": entries[stop][1] - 1}


def check_head(path: Path, run: dict) -> None:
    blob = path.read_bytes()
    ctx = path.name
    if len(blob) != HEAD_BYTES:
        raise DecodeError(f"{ctx}: head is {len(blob)} bytes, expected {HEAD_BYTES}")
    if hashlib.sha256(blob).hexdigest() != run["head_sha256"]:
        raise DecodeError(f"{ctx}: head SHA-256 mismatch")
    for need in (b"<indexedmzML", b'accession="MS:1000556" name="LTQ Orbitrap XL"',
                 b'name="instrument serial number" value="SN 01814 B"',
                 b'<software id="pwiz" version="3.0.23233">',
                 b'name="Thermo RAW format"'):
        if need not in blob:
            raise DecodeError(f"{ctx}: header lacks {need.decode()!r}")
    m = re.search(rb'<spectrumList count="(\d+)"', blob)
    if not m or int(m.group(1)) != run["spectra"]:
        raise DecodeError(f"{ctx}: spectrumList count {m and m.group(1)} != pinned {run['spectra']}")
    if (f'id="{stem(run)}"').encode() not in blob:
        raise DecodeError(f"{ctx}: mzML id does not match the run name")


def check_index(path: Path, run: dict) -> list[tuple[str, int]]:
    blob = path.read_bytes()
    ctx = path.name
    if len(blob) != run["file_size"] - run["index_list_offset"]:
        raise DecodeError(f"{ctx}: index tail size {len(blob)} != {run['file_size'] - run['index_list_offset']}")
    if hashlib.sha256(blob).hexdigest() != run["index_sha256"]:
        raise DecodeError(f"{ctx}: index tail SHA-256 mismatch")
    entries = parse_index(blob, ctx, run["index_list_offset"], run["file_sha1"])
    if len(entries) != run["spectra"]:
        raise DecodeError(f"{ctx}: {len(entries)} index entries != pinned {run['spectra']}")
    w = plan_window(entries)
    for k in ("first_spectrum", "last_spectrum", "range_start", "range_end"):
        if w[k] != run[k]:
            raise DecodeError(f"{ctx}: recomputed {k}={w[k]} != pinned {run[k]}")
    return entries


# ---------------------------------------------------------------- shared policy

def classify(ctx: str, accs: set[str], ms_level: str | None, filt: str | None) -> bool:
    """True for an MS1 profile spectrum to emit, False for a skipped MS2."""
    if ms_level == "2":
        if ACC_MSN not in accs or ACC_CENTROID not in accs or ACC_PROFILE in accs:
            raise DecodeError(f"{ctx}: ms level 2 spectrum is not an MSn centroid spectrum")
        return False
    if ms_level != "1":
        raise DecodeError(f"{ctx}: unexpected ms level {ms_level!r}")
    for need, label in ((ACC_MS1, "MS1 spectrum"), (ACC_POS, "positive scan"), (ACC_PROFILE, "profile spectrum")):
        if need not in accs:
            raise DecodeError(f"{ctx}: missing {label} cvParam")
    for bad, label in ((ACC_CENTROID, "centroid spectrum"), (ACC_NEG, "negative scan"), (ACC_MSN, "MSn spectrum")):
        if bad in accs:
            raise DecodeError(f"{ctx}: unexpected {label} cvParam")
    if filt != MS1_FILTER:
        raise DecodeError(f"{ctx}: MS1 filter string {filt!r} != {MS1_FILTER!r}")
    return True


def decode_array(ctx: str, accs: set[str], text: str, n: int) -> tuple[str, array.array]:
    extra = accs - ALLOWED_ARRAY_ACCS
    if extra:
        raise DecodeError(f"{ctx}: unexpected binaryDataArray accessions {sorted(extra)}")
    kinds = [k for k, a in (("mz", ACC_MZ), ("intensity", ACC_INT)) if a in accs]
    if len(kinds) != 1:
        raise DecodeError(f"{ctx}: array kind not exactly one of m/z, intensity")
    if ACC_F64 not in accs or ACC_ZLIB not in accs:
        raise DecodeError(f"{ctx}: {kinds[0]} array not declared 64-bit float + zlib")
    try:
        raw = zlib.decompress(base64.b64decode("".join(text.split()), validate=True)) if n else b""
    except Exception as exc:  # noqa: BLE001
        raise DecodeError(f"{ctx}: base64/zlib failure: {exc}") from exc
    if len(raw) != 8 * n:
        raise DecodeError(f"{ctx}: decoded {len(raw)} bytes, expected {8 * n}")
    a = array.array("d")
    a.frombytes(raw)
    if sys.byteorder != "little":
        a.byteswap()
    return kinds[0], a


def finish_ms1(ctx: str, arrays: dict) -> bytes:
    """Validate decoded arrays; return little-endian float32 intensity bytes."""
    if set(arrays) != {"mz", "intensity"}:
        raise DecodeError(f"{ctx}: expected one m/z and one intensity array")
    mz, iv = arrays["mz"], arrays["intensity"]
    if len(mz) != len(iv):
        raise DecodeError(f"{ctx}: m/z / intensity length mismatch")
    if len(mz):
        if not (math.isfinite(mz[0]) and MZ_MIN <= mz[0] and mz[-1] <= MZ_MAX and math.isfinite(mz[-1])):
            raise DecodeError(f"{ctx}: m/z outside [{MZ_MIN}, {MZ_MAX}]")
        if any(b <= a for a, b in zip(mz, mz[1:])):
            raise DecodeError(f"{ctx}: m/z not strictly increasing")
    if not all(x >= 0.0 and x != math.inf for x in iv):  # NaN fails x >= 0
        raise DecodeError(f"{ctx}: negative or non-finite intensity")
    f = array.array("f", iv)
    if array.array("d", f) != iv:
        bad = sum(1 for a, b in zip(f, iv) if a != b)
        raise DecodeError(f"{ctx}: {bad} intensity values are not float32-exact")
    if sys.byteorder != "little":
        f.byteswap()
    return f.tobytes()


# ---------------------------------------------------------------- decoder A (ElementTree, build)

def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def _cv(elem) -> dict:
    return {c.get("accession"): (c.get("value"), c.get("unitAccession")) for c in elem if _local(c.tag) == "cvParam"}


def decode_range_et(range_blob: bytes, run: dict, entries: list[tuple[str, int]]) -> list[dict]:
    """Split the range at the pinned index offsets and parse each <spectrum> with ElementTree."""
    rs, re_ = run["range_start"], run["range_end"]
    if len(range_blob) != re_ - rs + 1:
        raise DecodeError(f"{run['name']}: range length {len(range_blob)} != {re_ - rs + 1}")
    first, last = run["first_spectrum"], run["last_spectrum"]
    bounds = [entries[i][1] - rs for i in range(first, last + 1)] + [re_ - rs + 1]
    out = []
    for k, i in enumerate(range(first, last + 1)):
        chunk = range_blob[bounds[k]:bounds[k + 1]]
        ctx = f"{run['name']}#{i}"
        if not chunk.rstrip().endswith(b"</spectrum>"):
            raise DecodeError(f"{ctx}: chunk does not end with </spectrum>")
        try:
            sp = ET.fromstring(chunk)
        except ET.ParseError as exc:
            raise DecodeError(f"{ctx}: XML parse error {exc}") from exc
        if _local(sp.tag) != "spectrum" or sp.get("index") != str(i) or sp.get("id") != entries[i][0]:
            raise DecodeError(f"{ctx}: spectrum element/index/id mismatch")
        n = int(sp.get("defaultArrayLength"))
        cv = _cv(sp)
        accs = set(cv)
        ms_level = cv.get(ACC_MS_LEVEL, (None,))[0]
        filt, sst = None, None
        for scan in sp.iter():
            if _local(scan.tag) == "scan":
                scv = _cv(scan)
                filt = scv.get(ACC_FILTER, (None,))[0]
                if ACC_SST in scv:
                    if scv[ACC_SST][1] != "UO:0000031":
                        raise DecodeError(f"{ctx}: scan start time not in minutes")
                    sst = float(scv[ACC_SST][0])
        if not classify(ctx, accs, ms_level, filt):
            continue
        rec = {"spectrum_index": i, "native_id": entries[i][0], "default_array_length": n,
               "scan_start_time_min": sst}
        if n == 0:
            rec["payload"] = None
            out.append(rec)
            continue
        arrays = {}
        bdal = [e for e in sp if _local(e.tag) == "binaryDataArrayList"]
        if len(bdal) != 1:
            raise DecodeError(f"{ctx}: expected one binaryDataArrayList")
        for bda in bdal[0]:
            if _local(bda.tag) != "binaryDataArray":
                continue
            if bda.get("arrayLength") not in (None, str(n)):
                raise DecodeError(f"{ctx}: arrayLength override")
            b = [e for e in bda if _local(e.tag) == "binary"]
            if len(b) != 1:
                raise DecodeError(f"{ctx}: binary element missing")
            kind, vals = decode_array(ctx, set(_cv(bda)), b[0].text or "", n)
            if kind in arrays:
                raise DecodeError(f"{ctx}: duplicate {kind} array")
            arrays[kind] = vals
        rec["payload"] = finish_ms1(ctx, arrays)
        out.append(rec)
    return out


# ---------------------------------------------------------------- decoder B (line/regex, validate + verify)

RE_SPEC_OPEN = re.compile(r'<spectrum index="(\d+)" id="([^"]+)" defaultArrayLength="(\d+)"')
RE_CV = re.compile(r'<cvParam cvRef="[^"]*" accession="(MS:\d+|UO:\d+)" name="[^"]*" value="([^"]*)"(?: unitCvRef="[^"]*" unitAccession="([^"]*)")?')
RE_BIN = re.compile(r"<binary>([^<]*)</binary>")


def decode_range_lines(path: Path, run: dict) -> tuple[list[dict], int]:
    """Stream the range file line by line, independent of the index offsets."""
    out = []
    expected = run["first_spectrum"]
    cur = None
    n_ms2 = 0
    state = "outside"
    pos = 0
    with path.open("rb") as fh:
        for raw_line in fh:
            line = raw_line.decode("ascii")
            s = line.strip()
            if state == "outside":
                if not s:
                    pos += len(raw_line)
                    continue
                m = RE_SPEC_OPEN.match(s)
                if not m:
                    raise DecodeError(f"{path.name}: unexpected text outside spectrum at byte {pos}: {s[:60]!r}")
                i = int(m.group(1))
                if i != expected:
                    raise DecodeError(f"{path.name}: spectrum index {i}, expected {expected}")
                cur = {"spectrum_index": i, "native_id": m.group(2), "default_array_length": int(m.group(3)),
                       "accs": set(), "ms_level": None, "filter": None, "sst": None, "arrays": [],
                       "start": pos + len(line) - len(line.lstrip())}
                state = "spectrum"
            elif state == "spectrum":
                if s.startswith("<binaryDataArray ") or s == "<binaryDataArray>":
                    cur["arrays"].append({"accs": set(), "text": None})
                    state = "array"
                elif s == "</spectrum>":
                    out.append(cur)
                    expected += 1
                    cur = None
                    state = "outside"
                elif s.startswith("<cvParam"):
                    m = RE_CV.match(s)
                    if not m:
                        raise DecodeError(f"{path.name}: unparsed cvParam {s[:80]!r}")
                    acc, val, unit = m.groups()
                    cur["accs"].add(acc)
                    if acc == ACC_MS_LEVEL:
                        cur["ms_level"] = val
                    elif acc == ACC_FILTER:
                        cur["filter"] = val
                    elif acc == ACC_SST:
                        if unit != "UO:0000031":
                            raise DecodeError(f"{path.name}: scan start time unit {unit!r}")
                        cur["sst"] = float(val)
                elif s.startswith("<spectrum "):
                    raise DecodeError(f"{path.name}: nested spectrum")
            elif state == "array":
                if s == "</binaryDataArray>":
                    state = "spectrum"
                elif s.startswith("<cvParam"):
                    m = RE_CV.match(s)
                    if not m:
                        raise DecodeError(f"{path.name}: unparsed array cvParam {s[:80]!r}")
                    cur["arrays"][-1]["accs"].add(m.group(1))
                elif s.startswith("<binary>"):
                    m = RE_BIN.fullmatch(s)
                    if not m:
                        raise DecodeError(f"{path.name}: binary element not on one line")
                    cur["arrays"][-1]["text"] = m.group(1)
            pos += len(raw_line)
    if state != "outside":
        raise DecodeError(f"{path.name}: range ends inside a spectrum")
    if expected != run["last_spectrum"] + 1:
        raise DecodeError(f"{path.name}: last spectrum {expected - 1} != pinned {run['last_spectrum']}")
    if pos != run["range_end"] - run["range_start"] + 1:
        raise DecodeError(f"{path.name}: range length {pos} != pinned")
    recs = []
    for sp in out:
        ctx = f"{run['name']}#{sp['spectrum_index']}"
        if not NATIVE_ID_RE.fullmatch(sp["native_id"]):
            raise DecodeError(f"{ctx}: unexpected native id")
        if not classify(ctx, sp["accs"], sp["ms_level"], sp["filter"]):
            n_ms2 += 1
            continue
        n = sp["default_array_length"]
        rec = {"spectrum_index": sp["spectrum_index"], "native_id": sp["native_id"],
               "default_array_length": n, "scan_start_time_min": sp["sst"], "offset_in_range": sp["start"]}
        if n == 0:
            rec["payload"] = None
            recs.append(rec)
            continue
        arrays = {}
        for a in sp["arrays"]:
            if a["text"] is None:
                raise DecodeError(f"{ctx}: array without binary")
            kind, vals = decode_array(ctx, a["accs"], a["text"], n)
            if kind in arrays:
                raise DecodeError(f"{ctx}: duplicate {kind} array")
            arrays[kind] = vals
        rec["payload"] = finish_ms1(ctx, arrays)
        recs.append(rec)
    return recs, n_ms2


def check_range(path: Path, run: dict, entries: list[tuple[str, int]]) -> tuple[dict, list[dict]]:
    size = path.stat().st_size
    if size != run["range_end"] - run["range_start"] + 1:
        raise DecodeError(f"{path.name}: size {size} != pinned range length")
    digest = sha256_file(path)
    if run["range_sha256"] not in ("-", digest):
        raise DecodeError(f"{path.name}: SHA-256 {digest} != pinned {run['range_sha256']}")
    recs, n_ms2 = decode_range_lines(path, run)
    # every index offset of the window must point at the matching <spectrum> start
    with path.open("rb") as fh:
        for i in range(run["first_spectrum"], run["last_spectrum"] + 1):
            fh.seek(entries[i][1] - run["range_start"])
            head = fh.read(200)
            if not head.startswith(b'<spectrum index="%d" id="%s"' % (i, entries[i][0].encode())):
                raise DecodeError(f"{path.name}: index offset of spectrum {i} does not point at it")
    ms1 = [r for r in recs if r["payload"] is not None]
    if not ms1:
        raise DecodeError(f"{path.name}: no MS1 profile spectra in range")
    vals = sum(len(r["payload"]) // 4 for r in ms1)
    return {"sha256": digest, "ms1": len(recs), "ms1_nonempty": len(ms1), "ms2": n_ms2, "values": vals}, recs


# ---------------------------------------------------------------- build

def sample_rel(run: dict, native_id: str) -> str:
    scan = NATIVE_ID_RE.fullmatch(native_id).group(1)
    return f"samples/{DATASET_ID}/{SERIES_ID}/{run['condition'].lower()}_scan{int(scan):05d}.bin"


def stats_of(payload: bytes) -> dict:
    f = array.array("f")
    f.frombytes(payload)
    if sys.byteorder != "little":
        f.byteswap()
    return {"value_count": len(f), "min": min(f), "max": max(f), "zero_count": f.count(0.0)}


def index_row(run: dict, rec: dict, payload: bytes) -> dict:
    st = stats_of(payload)
    return {
        "dataset_id": DATASET_ID, "series_id": SERIES_ID, "sample_path": sample_rel(run, rec["native_id"]),
        "numeric_kind": "float", "float_format": "ieee754", "bit_width": 32, "endianness": "little",
        "element_size_bytes": 4, "sample_size_bytes": len(payload), "value_count": st["value_count"],
        "min": st["min"], "max": st["max"], "zero_count": st["zero_count"],
        "sha256": hashlib.sha256(payload).hexdigest(),
        "source_file": run["name"], "condition": run["condition"], "native_id": rec["native_id"],
        "spectrum_index": rec["spectrum_index"], "scan_start_time_min": rec["scan_start_time_min"],
    }


def check_floors(rows: list[dict], ctx: str) -> dict:
    if not rows:
        raise DecodeError(f"{ctx}: no samples")
    counts = [r["value_count"] for r in rows]
    total_vals = sum(counts)
    total_bytes = sum(r["sample_size_bytes"] for r in rows)
    med = statistics.median(counts)
    if total_vals < 10000 and total_bytes < 100000:
        raise DecodeError(f"{ctx}: below volume floor")
    if med < 1000:
        raise DecodeError(f"{ctx}: median sample {med} values < 1000")
    if total_bytes > 1_000_000_000:
        raise DecodeError(f"{ctx}: primary output {total_bytes} exceeds 1 GB")
    sha = [r["sha256"] for r in rows]
    dup = len(sha) - len(set(sha))
    if dup > 0.01 * len(sha):
        raise DecodeError(f"{ctx}: {dup} byte-duplicate samples")
    const = [r["sample_path"] for r in rows if r["min"] == r["max"]]
    if const:
        raise DecodeError(f"{ctx}: {len(const)} constant samples, e.g. {const[0]}")
    zeros = sum(r["zero_count"] for r in rows)
    if zeros / total_vals >= 0.80:
        raise DecodeError(f"{ctx}: zero fraction {zeros / total_vals:.3f} >= 0.80 (degenerate)")
    return {"samples": len(rows), "values": total_vals, "bytes": total_bytes, "median_values": med,
            "min_values": min(counts), "max_values": max(counts), "duplicates": dup,
            "zero_fraction": zeros / total_vals,
            "min": min(r["min"] for r in rows), "max": max(r["max"] for r in rows)}


def cmd_extract(args) -> None:
    downloads = Path(args.downloads)
    root = Path(args.data_root)
    out_dir = root / "samples" / DATASET_ID / SERIES_ID
    idx_dir = root / "index" / DATASET_ID
    filt_dir = root / "filtered" / DATASET_ID
    if out_dir.exists():
        for p in out_dir.glob("*.bin"):
            p.unlink()
    out_dir.mkdir(parents=True, exist_ok=True)
    idx_dir.mkdir(parents=True, exist_ok=True)
    filt_dir.mkdir(parents=True, exist_ok=True)
    rows, per_run = [], []
    for run in load_runs():
        p = piece_paths(downloads, run)
        check_head(p["head"], run)
        entries = check_index(p["index"], run)
        if sha256_file(p["range"]) != run["range_sha256"]:
            raise DecodeError(f"{p['range'].name}: SHA-256 mismatch")
        recs = decode_range_et(p["range"].read_bytes(), run, entries)
        empty = 0
        run_rows = []
        for rec in recs:
            if rec["payload"] is None:
                empty += 1
                continue
            row = index_row(run, rec, rec["payload"])
            (root / row["sample_path"]).write_bytes(rec["payload"])
            run_rows.append(row)
        if not run_rows:
            raise DecodeError(f"{run['name']}: no MS1 samples")
        sst = [r["scan_start_time_min"] for r in run_rows]
        per_run.append({"run": run["name"], "condition": run["condition"],
                        "spectra_in_window": run["last_spectrum"] - run["first_spectrum"] + 1,
                        "ms1_samples": len(run_rows), "ms1_empty": empty,
                        "values": sum(r["value_count"] for r in run_rows),
                        "scan_start_time_min_range": [min(sst), max(sst)]})
        rows.extend(run_rows)
        print(f"{run['name']}: {len(run_rows)} MS1 samples, {per_run[-1]['values']} values, "
              f"t={min(sst):.2f}-{max(sst):.2f} min, empty={empty}", flush=True)
    paths = [r["sample_path"] for r in rows]
    if len(set(paths)) != len(paths):
        raise DecodeError("sample path collision")
    summary = check_floors(rows, "build")
    with (idx_dir / "samples.jsonl").open("w") as fh:
        for r in rows:
            fh.write(json.dumps(r, sort_keys=True) + "\n")
    (filt_dir / "spectrum_stats.json").write_text(json.dumps({"summary": summary, "runs": per_run}, indent=1) + "\n")
    print("build summary: " + json.dumps(summary))


# ---------------------------------------------------------------- verify

def cmd_verify(args) -> None:
    import tomllib
    downloads = Path(args.downloads)
    root = Path(args.data_root)
    idx_path = root / "index" / DATASET_ID / "samples.jsonl"
    got = [json.loads(l) for l in idx_path.read_text().splitlines() if l.strip()]
    got_by_path = {r["sample_path"]: r for r in got}
    if len(got_by_path) != len(got):
        raise DecodeError("duplicate sample_path in index")
    expect = []
    for run in load_runs():
        p = piece_paths(downloads, run)
        check_head(p["head"], run)
        entries = check_index(p["index"], run)
        info, recs = check_range(p["range"], run, entries)
        for rec in recs:
            if rec["payload"] is None:
                continue
            if entries[rec["spectrum_index"]][1] - run["range_start"] != rec["offset_in_range"]:
                raise DecodeError(f"{run['name']}#{rec['spectrum_index']}: offset disagrees with index")
            expect.append(index_row(run, rec, rec["payload"]))
        print(f"{run['name']}: re-decoded {info['ms1_nonempty']} MS1 / {info['ms2']} MS2, sha256 {info['sha256'][:16]}", flush=True)
    if [r["sample_path"] for r in expect] != [r["sample_path"] for r in got]:
        raise DecodeError("index rows / order differ from the independent re-decode")
    for e in expect:
        g = got_by_path[e["sample_path"]]
        for k, v in e.items():
            if g.get(k) != v:
                raise DecodeError(f"{e['sample_path']}: index field {k} = {g.get(k)!r}, re-decode {v!r}")
        f = root / e["sample_path"]
        data = f.read_bytes()
        if len(data) != e["sample_size_bytes"] or hashlib.sha256(data).hexdigest() != e["sha256"]:
            raise DecodeError(f"{e['sample_path']}: sample bytes differ from re-decode")
    on_disk = sorted(p.name for p in (root / "samples" / DATASET_ID / SERIES_ID).iterdir())
    if on_disk != sorted(Path(r["sample_path"]).name for r in expect):
        raise DecodeError("sample directory has extra or missing files")
    summary = check_floors(expect, "verify")
    man = tomllib.loads(Path(args.manifest).read_text())
    ser = [s for s in man["series"] if s["id"] == SERIES_ID]
    if len(ser) != 1:
        raise DecodeError("manifest series missing")
    if ser[0]["sample_count"] != summary["samples"] or ser[0]["total_size_bytes"] != summary["bytes"]:
        raise DecodeError(f"manifest totals {ser[0]['sample_count']}/{ser[0]['total_size_bytes']} != realized "
                          f"{summary['samples']}/{summary['bytes']}")
    print("verify summary: " + json.dumps(summary))


# ---------------------------------------------------------------- self-test

def _b64z(vals, fmt="d") -> str:
    return base64.b64encode(zlib.compress(struct.pack("<%d%s" % (len(vals), fmt), *vals))).decode()


def _spectrum_xml(i: int, scan: int, level: int, mz, iv, filt=MS1_FILTER, profile=True, f64=True) -> str:
    n = len(mz)
    sp = [f'        <spectrum index="{i}" id="controllerType=0 controllerNumber=1 scan={scan}" defaultArrayLength="{n}">']
    if level == 1:
        sp.append('          <cvParam cvRef="MS" accession="MS:1000579" name="MS1 spectrum" value=""/>')
    else:
        sp.append('          <cvParam cvRef="MS" accession="MS:1000580" name="MSn spectrum" value=""/>')
    sp.append(f'          <cvParam cvRef="MS" accession="MS:1000511" name="ms level" value="{level}"/>')
    sp.append('          <cvParam cvRef="MS" accession="MS:1000130" name="positive scan" value=""/>')
    if profile:
        sp.append('          <cvParam cvRef="MS" accession="MS:1000128" name="profile spectrum" value=""/>')
    else:
        sp.append('          <cvParam cvRef="MS" accession="MS:1000127" name="centroid spectrum" value=""/>')
    sp.append('          <cvParam cvRef="MS" accession="MS:1000796" name="spectrum title" value="x &quot;y&quot;"/>')
    sp.append('          <scanList count="1">')
    sp.append('            <cvParam cvRef="MS" accession="MS:1000795" name="no combination" value=""/>')
    sp.append('            <scan>')
    sp.append(f'              <cvParam cvRef="MS" accession="MS:1000016" name="scan start time" value="{50 + i / 100}" unitCvRef="UO" unitAccession="UO:0000031" unitName="minute"/>')
    sp.append(f'              <cvParam cvRef="MS" accession="MS:1000512" name="filter string" value="{filt}"/>')
    sp.append('            </scan>')
    sp.append('          </scanList>')
    sp.append('          <binaryDataArrayList count="2">')
    for acc, name, vals in (("MS:1000514", "m/z array", mz), ("MS:1000515", "intensity array", iv)):
        enc = _b64z(vals) if f64 else _b64z(vals, "f")
        sp.append(f'            <binaryDataArray encodedLength="{len(enc)}">')
        if f64:
            sp.append('              <cvParam cvRef="MS" accession="MS:1000523" name="64-bit float" value=""/>')
        else:
            sp.append('              <cvParam cvRef="MS" accession="MS:1000521" name="32-bit float" value=""/>')
        sp.append('              <cvParam cvRef="MS" accession="MS:1000574" name="zlib compression" value=""/>')
        sp.append(f'              <cvParam cvRef="MS" accession="{acc}" name="{name}" value="" unitCvRef="MS" unitAccession="MS:1000040" unitName="m/z"/>')
        sp.append(f'              <binary>{enc}</binary>')
        sp.append('            </binaryDataArray>')
    sp.append('          </binaryDataArrayList>')
    sp.append('        </spectrum>')
    # like pwiz output: the index offset points at '<spectrum', the indentation of
    # the next element belongs to the end of the previous chunk
    return "\n".join(sp).lstrip() + "\n        "


def _synthetic(tmp: Path, specs) -> tuple[dict, list]:
    """Write a synthetic range + entries; returns (run, entries). Window = all given spectra."""
    base = 1000
    blob = b""
    offs = []
    for sp in specs:
        offs.append(base + len(blob))
        blob += sp[1].encode()
    first = specs[0][0]
    entries = [("controllerType=0 controllerNumber=1 scan=%d" % (k + 1), k) for k in range(first)]
    for k, o in enumerate(offs):
        entries.append(("controllerType=0 controllerNumber=1 scan=%d" % (first + k + 1), o))
    entries.append(("controllerType=0 controllerNumber=1 scan=%d" % (first + len(specs) + 1), base + len(blob)))
    path = tmp / "range.xml"
    path.write_bytes(blob)
    run = {"name": "synthetic_run.mzML", "condition": "SYN", "first_spectrum": first,
           "last_spectrum": first + len(specs) - 1, "range_start": base, "range_end": base + len(blob) - 1,
           "range_sha256": "-"}
    return run, entries


def cmd_selftest(args) -> None:
    tmp = Path(args.workdir)
    tmp.mkdir(parents=True, exist_ok=True)
    mz = [300.0 + 0.004 * k for k in range(1500)]
    iv = [0.0] * 1500
    for k in range(1500):
        if k % 50 in range(20, 27):
            iv[k] = struct.unpack("<f", struct.pack("<f", 1234.567 * (k % 50 - 19) ** 1.5 + k / 7))[0]
    iv[100] = 3.3e8 + 16.0  # f32-exact large value
    iv = [struct.unpack("<f", struct.pack("<f", x))[0] for x in iv]
    ms2_mz = [150.0 + k for k in range(40)]
    ms2_iv = [float(k * 3) for k in range(40)]
    first = 7
    good = [(first, _spectrum_xml(first, 8, 2, ms2_mz, ms2_iv, "ITMS + c NSI d Full ms2 500.00@cid35.00 [125.00-1525.00]", profile=False)),
            (first + 1, _spectrum_xml(first + 1, 9, 1, mz, iv)),
            (first + 2, _spectrum_xml(first + 2, 10, 2, ms2_mz, ms2_iv, "FTMS + c NSI d Full ms2 500.00@hcd35.00 [100.00-1525.00]", profile=False)),
            (first + 3, _spectrum_xml(first + 3, 11, 1, mz[:900], list(reversed(iv[:900])))),
            (first + 4, _spectrum_xml(first + 4, 12, 1, [], []))]
    run, entries = _synthetic(tmp, good)
    blob = (tmp / "range.xml").read_bytes()
    a = decode_range_et(blob, run, entries)
    b, n_ms2 = decode_range_lines(tmp / "range.xml", run)
    expect1 = struct.pack("<%df" % len(iv), *iv)
    expect2 = struct.pack("<900f", *reversed(iv[:900]))
    for recs in (a, b):
        assert [r["spectrum_index"] for r in recs] == [first + 1, first + 3, first + 4], recs
        assert recs[0]["payload"] == expect1 and recs[1]["payload"] == expect2 and recs[2]["payload"] is None
        assert abs(recs[0]["scan_start_time_min"] - (50 + (first + 1) / 100)) < 1e-12
    assert n_ms2 == 2
    info, _ = check_range(tmp / "range.xml", run, entries)
    assert info["ms1_nonempty"] == 2 and info["values"] == 2400, info
    st = stats_of(expect1)
    assert st["max"] == iv[100] and st["min"] == 0.0 and st["zero_count"] == iv.count(0.0)
    # window planning
    ents = [("controllerType=0 controllerNumber=1 scan=%d" % (k + 1), 10 * k) for k in range(1000)]
    w = plan_window(ents)
    assert w == {"spectra": 1000, "first_spectrum": 400, "last_spectrum": 499, "range_start": 4000, "range_end": 4999}, w
    # policy failures
    nonexact = list(iv)
    nonexact[30] = 0.1  # not representable in binary32
    bad_cases = {
        "non-f32-exact": _spectrum_xml(first, 8, 1, mz, nonexact),
        "other MS1 filter": _spectrum_xml(first, 8, 1, mz, iv, "FTMS + p NSI SIM ms [400.00-410.00]"),
        "centroid MS1": _spectrum_xml(first, 8, 1, mz, iv, profile=False),
        "profile MS2": _spectrum_xml(first, 8, 2, ms2_mz, ms2_iv, "x", profile=True),
        "32-bit array": _spectrum_xml(first, 8, 1, mz, iv, f64=False),
        "non-increasing m/z": _spectrum_xml(first, 8, 1, list(reversed(mz)), iv),
        "negative intensity": _spectrum_xml(first, 8, 1, mz, [-1.0] + iv[1:]),
    }
    for label, xml in bad_cases.items():
        run_b, ent_b = _synthetic(tmp, [(first, xml)])
        for dec in ("et", "lines"):
            try:
                if dec == "et":
                    decode_range_et((tmp / "range.xml").read_bytes(), run_b, ent_b)
                else:
                    decode_range_lines(tmp / "range.xml", run_b)
            except DecodeError:
                continue
            raise AssertionError(f"selftest: {label} not rejected by {dec} decoder")
    # length mismatch: defaultArrayLength larger than the arrays
    xml = _spectrum_xml(first, 8, 1, mz, iv).replace('defaultArrayLength="1500"', 'defaultArrayLength="1501"')
    run_b, ent_b = _synthetic(tmp, [(first, xml)])
    for fn in (lambda: decode_range_et((tmp / "range.xml").read_bytes(), run_b, ent_b),
               lambda: decode_range_lines(tmp / "range.xml", run_b)):
        try:
            fn()
        except DecodeError:
            continue
        raise AssertionError("selftest: length mismatch not rejected")
    # truncated range (cut inside the last spectrum)
    run_t, ent_t = _synthetic(tmp, good)
    data = (tmp / "range.xml").read_bytes()
    (tmp / "range.xml").write_bytes(data[:-500])
    run_t["range_end"] -= 500
    try:
        decode_range_lines(tmp / "range.xml", run_t)
    except DecodeError:
        pass
    else:
        raise AssertionError("selftest: truncated range not rejected")
    print("selftest ok")


# ---------------------------------------------------------------- CLI

def main() -> None:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("plan")
    p.add_argument("index")
    p = sub.add_parser("check-head")
    p.add_argument("path")
    p.add_argument("run")
    p = sub.add_parser("check-index")
    p.add_argument("path")
    p.add_argument("run")
    p = sub.add_parser("check-range")
    p.add_argument("path")
    p.add_argument("index")
    p.add_argument("run")
    for name in ("extract", "verify"):
        p = sub.add_parser(name)
        p.add_argument("--downloads", required=True)
        p.add_argument("--data-root", required=True)
        if name == "verify":
            p.add_argument("--manifest", required=True)
    p = sub.add_parser("selftest")
    p.add_argument("--workdir", required=True)
    args = ap.parse_args()
    try:
        if args.cmd == "plan":
            blob = Path(args.index).read_bytes()
            entries = parse_index(blob, args.index)
            print(json.dumps(plan_window(entries)))
        elif args.cmd == "check-head":
            check_head(Path(args.path), get_run(args.run))
            print(f"head ok: {args.run}")
        elif args.cmd == "check-index":
            check_index(Path(args.path), get_run(args.run))
            print(f"index ok: {args.run}")
        elif args.cmd == "check-range":
            run = get_run(args.run)
            entries = check_index(Path(args.index), run)
            info, _ = check_range(Path(args.path), run, entries)
            print(f"range ok: {args.run} " + json.dumps(info))
        elif args.cmd == "extract":
            cmd_extract(args)
        elif args.cmd == "verify":
            cmd_verify(args)
        elif args.cmd == "selftest":
            cmd_selftest(args)
    except DecodeError as exc:
        print(f"FATAL: {exc}", file=sys.stderr)
        sys.exit(2)


if __name__ == "__main__":
    main()
