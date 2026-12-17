#!/usr/bin/env python3
"""PRIDE PXD077146 Orbitrap Exploris 240 MS1 profile m/z decoder (pure stdlib).

Subcommands
  validate FILE...   integrity + full semantic check of downloaded mzML runs
                     (used by download.sh on the .part file before renaming)
  extract            decode m/z arrays and write one float64 sample per MS1
                     profile spectrum (ElementTree iterparse decoder)
  verify             independently re-decode with a line-streaming regex decoder
                     and compare index rows, sample bytes and manifest totals
  selftest           exercise integrity check and both decoders on synthetic files

Spectrum policy (shared by validate, extract and verify):
  * every spectrum is ms level 1 or ms level 2;
  * ms level 2 spectra must be 'MSn spectrum' + 'centroid spectrum'; they are
    skipped (never decoded, never emitted);
  * ms level 1 spectra must be 'MS1 spectrum' + 'positive scan' + 'profile
    spectrum' (not centroid) with filter string exactly
    'FTMS + p NSI Full ms [350.0000-1800.0000]'; anything else is fatal;
  * an MS1 spectrum carries exactly one m/z array and one intensity array, each
    declared 64-bit float (MS:1000523) + zlib (MS:1000574) and nothing else
    (numpress, 32-bit, uncompressed or unknown accessions are fatal);
  * decoded byte length must equal 8 * defaultArrayLength;
  * m/z values must be finite, inside [100, 2500] and strictly increasing;
    intensities must be finite and >= 0 (decoded for validation, never written);
  * MS1 spectra with defaultArrayLength == 0 hold no values: they are counted
    and emit no sample.
"""
from __future__ import annotations

import argparse
import array
import base64
import hashlib
import itertools
import json
import math
import operator
import re
import shutil
import statistics
import sys
import xml.etree.ElementTree as ET
import zlib
from pathlib import Path

DATASET_ID = "pride_pxd077146_exploris_ms1_profile_mz_f64"
SERIES_ID = "exploris_ms1_profile_mz_f64"
SCRIPT_DIR = Path(__file__).resolve().parent
RUNS_TSV = SCRIPT_DIR / "runs.tsv"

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
MS1_FILTER = "FTMS + p NSI Full ms [350.0000-1800.0000]"
SST_UNIT = "UO:0000031"  # minute
MZ_MIN, MZ_MAX = 100.0, 2500.0


class DecodeError(ValueError):
    pass


def load_runs(path: Path = RUNS_TSV) -> list[dict]:
    runs = []
    for line in path.read_text().splitlines():
        if not line.strip() or line.startswith("#"):
            continue
        name, size, sha1, count, cond = line.split("\t")
        runs.append({"name": name, "size": int(size), "sha1": sha1, "spectra": int(count), "condition": cond})
    names = [r["name"] for r in runs]
    if names != sorted(names) or len(set(names)) != len(names):
        raise DecodeError("runs.tsv must be sorted and unique")
    return runs


def run_tag(run: dict) -> str:
    if not re.fullmatch(r"[A-Za-z0-9_]+", run["condition"]):
        raise DecodeError(f"bad condition label {run['condition']!r}")
    return run["condition"].lower()


# ---------------------------------------------------------------- integrity

def check_integrity(path: Path, run: dict) -> dict:
    """Size, indexedmzML footer, embedded SHA-1 (pinned), spectrum index offsets."""
    size = path.stat().st_size
    if size != run["size"]:
        raise DecodeError(f"{path.name}: size {size} != pinned {run['size']}")
    with path.open("rb") as fh:
        tail_len = min(size, 8 * 1024 * 1024)
        fh.seek(size - tail_len)
        tail = fh.read()
    m = re.search(rb"<indexListOffset>(\d+)</indexListOffset>\s*<fileChecksum>([0-9a-f]{40})</fileChecksum>\s*</indexedmzML>\s*$", tail)
    if not m:
        raise DecodeError(f"{path.name}: indexedmzML footer (indexListOffset/fileChecksum) not found")
    index_offset, declared = int(m.group(1)), m.group(2).decode()
    if declared != run["sha1"]:
        raise DecodeError(f"{path.name}: embedded fileChecksum {declared} != pinned {run['sha1']}")
    # indexedmzML: SHA-1 over the file from byte 0 through the '<fileChecksum>' opening tag.
    tag_pos = tail.rfind(b"<fileChecksum>")
    hashed_len = size - tail_len + tag_pos + len(b"<fileChecksum>")
    h = hashlib.sha1()
    with path.open("rb") as fh:
        left = hashed_len
        while left:
            chunk = fh.read(min(left, 8 * 1024 * 1024))
            if not chunk:
                raise DecodeError(f"{path.name}: short read while hashing")
            h.update(chunk)
            left -= len(chunk)
    if h.hexdigest() != declared:
        raise DecodeError(f"{path.name}: computed SHA-1 {h.hexdigest()} != embedded {declared}")
    with path.open("rb") as fh:
        fh.seek(index_offset)
        index_blob = fh.read(size - index_offset)
        if not index_blob.startswith(b"<indexList"):
            raise DecodeError(f"{path.name}: indexListOffset does not point at <indexList>")
        sm = re.search(rb'<index name="spectrum">(.*?)</index>', index_blob, re.S)
        if not sm:
            raise DecodeError(f"{path.name}: no spectrum index")
        entries = re.findall(rb'<offset idRef="([^"]+)">(\d+)</offset>', sm.group(1))
        if len(entries) != run["spectra"]:
            raise DecodeError(f"{path.name}: spectrum index has {len(entries)} entries, pinned {run['spectra']}")
        for i, (ref, off) in enumerate(entries):
            fh.seek(int(off))
            head = fh.read(256)
            expect = b'<spectrum index="%d" id="%s"' % (i, ref)
            if not head.startswith(expect):
                raise DecodeError(f"{path.name}: index entry {i} offset {int(off)} does not start {expect[:80]!r}")
    return {"sha1": declared, "spectra_in_index": len(entries)}


# ---------------------------------------------------------------- shared policy

def check_spectrum(ctx: str, accs: set[str], ms_level: str | None, filt: str | None) -> bool:
    """Return True for an MS1 profile spectrum to emit, False for a skipped MS2."""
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


def decode_array(ctx: str, accs: set[str], text: str, n: int) -> tuple[str, bytes]:
    extra = accs - ALLOWED_ARRAY_ACCS
    if extra:
        raise DecodeError(f"{ctx}: unexpected binaryDataArray accessions {sorted(extra)}")
    kinds = [k for k, a in (("mz", ACC_MZ), ("intensity", ACC_INT)) if a in accs]
    if len(kinds) != 1:
        raise DecodeError(f"{ctx}: array kind not exactly one of m/z, intensity: {sorted(accs)}")
    if ACC_F64 not in accs:
        raise DecodeError(f"{ctx}: {kinds[0]} array not declared 64-bit float")
    if ACC_ZLIB not in accs:
        raise DecodeError(f"{ctx}: {kinds[0]} array not declared zlib")
    try:
        raw = zlib.decompress(base64.b64decode("".join(text.split()), validate=True)) if n else b""
    except Exception as exc:  # noqa: BLE001
        raise DecodeError(f"{ctx}: base64/zlib failure: {exc}") from exc
    if len(raw) != 8 * n:
        raise DecodeError(f"{ctx}: decoded {len(raw)} bytes, expected {8 * n} (defaultArrayLength={n})")
    return kinds[0], raw


def as_doubles(raw: bytes) -> array.array:
    a = array.array("d")
    a.frombytes(raw)
    if sys.byteorder != "little":
        a.byteswap()
    return a


def finish_spectrum(ctx: str, arrays: dict, n: int) -> bytes:
    if set(arrays) != {"mz", "intensity"}:
        raise DecodeError(f"{ctx}: expected one m/z and one intensity array, got {sorted(arrays)}")
    if n:
        iv = as_doubles(arrays["intensity"])
        if not all(math.isfinite(x) and x >= 0 for x in iv):
            raise DecodeError(f"{ctx}: invalid intensity values")
    return arrays["mz"]


def check_mz(ctx: str, raw: bytes) -> array.array:
    v = as_doubles(raw)
    if not all(math.isfinite(x) for x in v):
        raise DecodeError(f"{ctx}: non-finite m/z")
    if v[0] < MZ_MIN or v[-1] > MZ_MAX:
        raise DecodeError(f"{ctx}: m/z outside [{MZ_MIN}, {MZ_MAX}]: {v[0]!r}..{v[-1]!r}")
    if not all(map(operator.lt, v, itertools.islice(v, 1, None))):
        raise DecodeError(f"{ctx}: m/z array not strictly increasing")
    return v


# ---------------------------------------------------------------- ElementTree decoder (extract)

def _loc(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def iter_spectra_et(path: Path):
    """Yield (index, native_id, scan_start_time_min, n, mz_bytes) for MS1 profile spectra.

    Also yields (index, native_id, None, -1, None) for skipped MS2 spectra so the
    caller can count them."""
    declared = None
    seen = 0
    speclist = None
    root_checked = False
    for ev, el in ET.iterparse(path, events=("start", "end")):
        tag = _loc(el.tag)
        if not root_checked:
            root_checked = True
            if tag != "indexedmzML":
                raise DecodeError(f"{path.name}: root {tag} is not indexedmzML")
        if ev == "start":
            if tag == "spectrumList":
                declared = int(el.attrib["count"])
                speclist = el
            continue
        if tag != "spectrum":
            if tag in ("chromatogram", "index"):
                el.clear()
            continue
        idx = int(el.attrib["index"])
        nid = el.attrib.get("id", "")
        ctx = f"{path.name}:spectrum[{idx}]"
        if idx != seen:
            raise DecodeError(f"{ctx}: index out of order (expected {seen})")
        n = int(el.attrib["defaultArrayLength"])
        accs, ms_level = set(), None
        for child in el:
            if _loc(child.tag) == "cvParam":
                acc = child.attrib.get("accession", "")
                accs.add(acc)
                if acc == ACC_MS_LEVEL:
                    ms_level = child.attrib.get("value")
        filt, sst = None, None
        for scan in (x for x in el.iter() if _loc(x.tag) == "scan"):
            for cv in scan:
                if _loc(cv.tag) != "cvParam":
                    continue
                acc = cv.attrib.get("accession")
                if acc == ACC_FILTER:
                    filt = cv.attrib.get("value")
                elif acc == ACC_SST:
                    if cv.attrib.get("unitAccession") != SST_UNIT:
                        raise DecodeError(f"{ctx}: scan start time unit is not minutes")
                    sst = float(cv.attrib["value"])
        if check_spectrum(ctx, accs, ms_level, filt):
            arrays = {}
            for bda in (x for x in el.iter() if _loc(x.tag) == "binaryDataArray"):
                baccs = {x.attrib.get("accession", "") for x in bda if _loc(x.tag) == "cvParam"}
                if any(_loc(x.tag) == "userParam" for x in bda):
                    raise DecodeError(f"{ctx}: unexpected userParam in binaryDataArray")
                binel = next((x for x in bda if _loc(x.tag) == "binary"), None)
                if binel is None:
                    raise DecodeError(f"{ctx}: binaryDataArray without <binary>")
                kind, raw = decode_array(ctx, baccs, binel.text or "", n)
                if kind in arrays:
                    raise DecodeError(f"{ctx}: duplicate {kind} array")
                arrays[kind] = raw
            if sst is None:
                raise DecodeError(f"{ctx}: missing scan start time")
            yield idx, nid, sst, n, finish_spectrum(ctx, arrays, n)
        else:
            yield idx, nid, None, -1, None
        seen += 1
        el.clear()
        if speclist is not None:
            for done in list(speclist):
                speclist.remove(done)
    if declared is None:
        raise DecodeError(f"{path.name}: no spectrumList")
    if seen != declared:
        raise DecodeError(f"{path.name}: spectrumList count {declared} but parsed {seen}")


# ---------------------------------------------------------------- regex line decoder (validate, verify)

RE_SPEC = re.compile(r'<spectrum\s[^>]*\bindex="(\d+)"[^>]*\bid="([^"]*)"[^>]*\bdefaultArrayLength="(\d+)"')
RE_CV = re.compile(r'<cvParam\s[^>]*\baccession="([^"]+)"(?:[^>]*\bvalue="([^"]*)")?')
RE_LIST = re.compile(r'<spectrumList\s[^>]*\bcount="(\d+)"')
RE_UNIT = re.compile(r'\bunitAccession="([^"]*)"')


def iter_spectra_re(path: Path):
    """Independent line-oriented decoder for ProteoWizard's one-element-per-line
    layout; fails loudly if the layout assumption breaks."""
    declared = None
    seen = 0
    state = None  # None | spectrum | bda
    first = True
    with path.open("r", encoding="utf-8") as fh:
        for line in fh:
            s = line.strip()
            if first and s.startswith("<indexedmzML"):
                first = False
            if state is None:
                if declared is None:
                    m = RE_LIST.search(s)
                    if m:
                        if first:
                            raise DecodeError(f"{path.name}: not an indexedmzML file")
                        declared = int(m.group(1))
                    continue
                if s.startswith("<spectrum "):
                    m = RE_SPEC.match(s)
                    if not m:
                        raise DecodeError(f"{path.name}: unparsable spectrum line {s[:120]}")
                    idx, nid, n = int(m.group(1)), m.group(2), int(m.group(3))
                    ctx = f"{path.name}:spectrum[{idx}]"
                    if idx != seen:
                        raise DecodeError(f"{ctx}: index out of order")
                    depth = 0
                    accs, ms_level, filt, sst, arrays = set(), None, None, None, {}
                    in_scan = False
                    state = "spectrum"
                elif s.startswith("</spectrumList>"):
                    break
                continue
            if state == "spectrum":
                if s.startswith("</spectrum>"):
                    if check_spectrum(ctx, accs, ms_level, filt):
                        if sst is None:
                            raise DecodeError(f"{ctx}: missing scan start time")
                        yield idx, nid, sst, n, finish_spectrum(ctx, arrays, n)
                    else:
                        yield idx, nid, None, -1, None
                    seen += 1
                    state = None
                    continue
                if s.startswith("<binaryDataArray ") or s == "<binaryDataArray>":
                    baccs, btext = set(), None
                    state = "bda"
                    continue
                if s.startswith("<cvParam"):
                    cm = RE_CV.search(s)
                    if cm is None:
                        raise DecodeError(f"{ctx}: unparsable cvParam {s[:120]}")
                    acc, val = cm.group(1), cm.group(2)
                    if depth == 0:
                        accs.add(acc)
                        if acc == ACC_MS_LEVEL:
                            ms_level = val
                    elif in_scan and acc == ACC_FILTER:
                        filt = val
                    elif in_scan and acc == ACC_SST:
                        um = RE_UNIT.search(s)
                        if not um or um.group(1) != SST_UNIT:
                            raise DecodeError(f"{ctx}: scan start time unit is not minutes")
                        sst = float(val)
                    continue
                if s == "<scan>" or s.startswith("<scan "):
                    in_scan = True
                elif s == "</scan>":
                    in_scan = False
                if s.startswith("</"):
                    depth -= 1
                elif s.startswith("<") and not s.endswith("/>"):
                    depth += 1
                continue
            if state == "bda":
                if s.startswith("<cvParam"):
                    baccs.add(RE_CV.search(s).group(1))
                elif s.startswith("<userParam"):
                    raise DecodeError(f"{ctx}: unexpected userParam in binaryDataArray")
                elif s.startswith("<binary>"):
                    if not s.endswith("</binary>"):
                        raise DecodeError(f"{ctx}: multi-line <binary> not supported")
                    btext = s[len("<binary>"):-len("</binary>")]
                elif s == "<binary/>":
                    btext = ""
                elif s.startswith("</binaryDataArray>"):
                    if btext is None:
                        raise DecodeError(f"{ctx}: binaryDataArray without <binary>")
                    if ms_level == "1":
                        kind, raw = decode_array(ctx, baccs, btext, n)
                        if kind in arrays:
                            raise DecodeError(f"{ctx}: duplicate {kind} array")
                        arrays[kind] = raw
                    state = "spectrum"
    if declared is None:
        raise DecodeError(f"{path.name}: no spectrumList")
    if state is not None:
        raise DecodeError(f"{path.name}: truncated inside spectrum")
    if seen != declared:
        raise DecodeError(f"{path.name}: spectrumList count {declared} but parsed {seen}")


# ---------------------------------------------------------------- planning

def sample_name(tag: str, idx: int) -> str:
    return f"{tag}_spectrum_{idx:06d}.bin"


def plan(downloads: Path, decoder, write_root: Path | None, data_root: Path, runs: list[dict] | None = None):
    runs = runs if runs is not None else load_runs()
    rows, per_run = [], {}
    stats = {"empty_ms1_spectra": 0, "ms2_skipped": 0, "f32_exact_values": 0}
    shared = []
    for run in runs:
        p = downloads / run["name"]
        if not p.is_file():
            raise DecodeError(f"missing pinned run {p}")
        if p.stat().st_size != run["size"]:
            raise DecodeError(f"size mismatch {p}")
        tag = run_tag(run)
        nspec = nms1 = nsamp = nvals = 0
        prev = None
        for idx, nid, sst, n, mz in decoder(p):
            nspec += 1
            if n < 0:
                stats["ms2_skipped"] += 1
                continue
            nms1 += 1
            ctx = f"{run['name']}:spectrum[{idx}]"
            if n == 0:
                stats["empty_ms1_spectra"] += 1
                continue
            v = check_mz(ctx, mz)
            stats["f32_exact_values"] += sum(map(operator.eq, v, array.array("f", v)))
            if prev is not None:
                shared.append(len(prev.intersection(v)) / n)
            prev = set(v)
            name = sample_name(tag, idx)
            rel = f"samples/{DATASET_ID}/{SERIES_ID}/{name}"
            if write_root is not None:
                (data_root / rel).write_bytes(mz)
            rows.append({
                "dataset_id": DATASET_ID,
                "series_id": SERIES_ID,
                "sample_path": rel,
                "numeric_kind": "float",
                "float_format": "ieee754",
                "bit_width": 64,
                "endianness": "little",
                "element_size_bytes": 8,
                "sample_size_bytes": len(mz),
                "value_count": n,
                "min": v[0],
                "max": v[-1],
                "sha256": hashlib.sha256(mz).hexdigest(),
                "source_file": run["name"],
                "source_condition": run["condition"],
                "native_id": nid,
                "spectrum_index": idx,
                "scan_start_time_min": sst,
            })
            nsamp += 1
            nvals += n
        if nspec != run["spectra"]:
            raise DecodeError(f"{run['name']}: parsed {nspec} spectra, pinned {run['spectra']}")
        per_run[run["name"]] = {"spectra": nspec, "ms1_spectra": nms1, "samples": nsamp, "values": nvals}
        print(f"run {run['name']} spectra={nspec} ms1={nms1} samples={nsamp} values={nvals}", flush=True)
    stats["consecutive_scan_shared_mz_fraction_median"] = statistics.median(shared) if shared else 0.0
    stats["consecutive_scan_shared_mz_fraction_max"] = max(shared) if shared else 0.0
    return rows, per_run, stats


def enforce(rows: list[dict], stats: dict, floors: bool = True) -> dict:
    if not rows:
        raise DecodeError("no samples")
    counts = [r["value_count"] for r in rows]
    total_bytes = sum(r["sample_size_bytes"] for r in rows)
    summary = {
        "samples": len(rows),
        "values": sum(counts),
        "bytes": total_bytes,
        "median_values": statistics.median(counts),
        "min_values": min(counts),
        "max_values": max(counts),
        "global_min": min(r["min"] for r in rows),
        "global_max": max(r["max"] for r in rows),
    }
    if floors and (summary["values"] < 10_000 or summary["median_values"] < 1000):
        raise DecodeError(f"acceptance floor failed: {summary}")
    if total_bytes > 1_000_000_000:
        raise DecodeError(f"primary output exceeds 1 GB: {total_bytes}")
    if summary["global_min"] == summary["global_max"]:
        raise DecodeError("degenerate constant series")
    if len({r["sha256"] for r in rows}) < len(rows) * 0.99:
        raise DecodeError("too many duplicate spectra")
    if stats["consecutive_scan_shared_mz_fraction_median"] > 0.5:
        raise DecodeError(f"m/z arrays are near-identical scan to scan (fixed axis?): {stats}")
    if stats["f32_exact_values"] > 0.01 * summary["values"]:
        raise DecodeError(f"m/z values are float32-exact (widened), not genuine float64: {stats}")
    return summary


# ---------------------------------------------------------------- commands

def cmd_validate(a) -> None:
    runs = {r["name"]: r for r in load_runs()}
    for f in a.files:
        p = Path(f)
        name = p.name[:-len(".part")] if p.name.endswith(".part") else p.name
        if name not in runs:
            raise DecodeError(f"{name} not in pinned runs")
        info = check_integrity(p, runs[name])
        print(f"integrity ok {name} sha1={info['sha1']} index_entries={info['spectra_in_index']}", flush=True)
        n = ms1 = vals = 0
        for idx, nid, sst, cnt, mz in iter_spectra_re(p):
            n += 1
            if cnt > 0:
                check_mz(f"{name}:spectrum[{idx}]", mz)
                vals += cnt
            if cnt >= 0:
                ms1 += 1
        if n != runs[name]["spectra"]:
            raise DecodeError(f"{name}: parsed {n} spectra, pinned {runs[name]['spectra']}")
        if ms1 < 100:
            raise DecodeError(f"{name}: only {ms1} MS1 profile spectra")
        print(f"validated {name} spectra={n} ms1_profile={ms1} mz_values={vals}", flush=True)


def cmd_extract(a) -> None:
    data_root = Path(a.data_root)
    out = data_root / "samples" / DATASET_ID / SERIES_ID
    if out.parent.exists():
        shutil.rmtree(out.parent)
    out.mkdir(parents=True)
    rows, per_run, stats = plan(Path(a.downloads), iter_spectra_et, out, data_root)
    summary = enforce(rows, stats)
    idx = data_root / "index" / DATASET_ID / "samples.jsonl"
    idx.parent.mkdir(parents=True, exist_ok=True)
    idx.write_text("".join(json.dumps(r, sort_keys=True) + "\n" for r in rows))
    st = data_root / "filtered" / DATASET_ID / "spectrum_stats.json"
    st.parent.mkdir(parents=True, exist_ok=True)
    st.write_text(json.dumps({"runs": per_run, **stats, **summary}, indent=2, sort_keys=True) + "\n")
    print("built " + json.dumps({**stats, **summary}, sort_keys=True))


def load_manifest_series(path: Path) -> dict:
    import tomllib
    m = tomllib.loads(path.read_text())
    for s in m.get("series", []):
        if s.get("id") == SERIES_ID:
            return s
    raise DecodeError("series missing from manifest")


def compare(data_root: Path, rows: list[dict], summary: dict, manifest: Path | None) -> None:
    got = [json.loads(x) for x in (data_root / "index" / DATASET_ID / "samples.jsonl").read_text().splitlines() if x.strip()]
    if len(got) != len(rows):
        raise DecodeError(f"index has {len(got)} rows, re-derived {len(rows)}")
    for g, e in zip(got, rows):
        if g != e:
            diff = {k: (g.get(k), e.get(k)) for k in set(g) | set(e) if g.get(k) != e.get(k)}
            raise DecodeError(f"index row mismatch {e['sample_path']}: {diff}")
    sample_dir = data_root / "samples" / DATASET_ID / SERIES_ID
    on_disk = sorted(p.name for p in sample_dir.iterdir())
    if on_disk != sorted(Path(r["sample_path"]).name for r in rows):
        raise DecodeError("sample directory contents differ from index")
    if sorted(p.name for p in sample_dir.parent.iterdir()) != [SERIES_ID]:
        raise DecodeError("unexpected series directories")
    for r in rows:
        b = (data_root / r["sample_path"]).read_bytes()
        if len(b) != r["sample_size_bytes"] or hashlib.sha256(b).hexdigest() != r["sha256"]:
            raise DecodeError(f"sample bytes mismatch {r['sample_path']}")
    if manifest is not None:
        ms = load_manifest_series(manifest)
        if ms.get("sample_count") != summary["samples"] or ms.get("total_size_bytes") != summary["bytes"]:
            raise DecodeError(
                f"manifest sample_count/total_size_bytes {ms.get('sample_count')}/{ms.get('total_size_bytes')} "
                f"!= realized {summary['samples']}/{summary['bytes']}")


def cmd_verify(a) -> None:
    data_root = Path(a.data_root)
    rows, per_run, stats = plan(Path(a.downloads), iter_spectra_re, None, data_root)
    summary = enforce(rows, stats)
    compare(data_root, rows, summary, Path(a.manifest))
    print("verified " + json.dumps({**stats, **summary}, sort_keys=True))


# ---------------------------------------------------------------- self-test

def _arr(vals, acc, name, extra=""):
    raw = array.array("d", vals)
    if sys.byteorder != "little":
        raw.byteswap()
    enc = base64.b64encode(zlib.compress(raw.tobytes())).decode()
    return (f'            <binaryDataArray encodedLength="{len(enc)}">\n'
            f'              <cvParam cvRef="MS" accession="MS:1000523" name="64-bit float" value=""/>\n'
            f'              <cvParam cvRef="MS" accession="MS:1000574" name="zlib compression" value=""/>\n'
            f'{extra}'
            f'              <cvParam cvRef="MS" accession="{acc}" name="{name}" value="" unitCvRef="MS" unitAccession="MS:1000040" unitName="m/z"/>\n'
            f'              <binary>{enc}</binary>\n'
            f'            </binaryDataArray>\n')


def _synthetic(path: Path, spectra: list, ms1_extra: str = "", filt: str = MS1_FILTER, bda_extra: str = "") -> list:
    """spectra: list of ('ms1', mz, it) or ('ms2', mz, it). Writes a full indexedmzML."""
    head = ('<?xml version="1.0" encoding="utf-8"?>\n<indexedmzML xmlns="http://psi.hupo.org/ms/mzml">\n'
            '  <mzML xmlns="http://psi.hupo.org/ms/mzml" version="1.1.0">\n    <run id="x">\n'
            f'      <spectrumList count="{len(spectra)}" defaultDataProcessingRef="pwiz">\n')
    parts, ids = [head], []
    for i, (kind, mz, it) in enumerate(spectra):
        nid = f"controllerType=0 controllerNumber=1 scan={i + 1}"
        ids.append(nid)
        if kind == "ms1":
            cvs = ('          <cvParam cvRef="MS" accession="MS:1000579" name="MS1 spectrum" value=""/>\n'
                   '          <cvParam cvRef="MS" accession="MS:1000511" name="ms level" value="1"/>\n'
                   '          <cvParam cvRef="MS" accession="MS:1000130" name="positive scan" value=""/>\n'
                   '          <cvParam cvRef="MS" accession="MS:1000128" name="profile spectrum" value=""/>\n' + ms1_extra)
            f = filt
        else:
            cvs = ('          <cvParam cvRef="MS" accession="MS:1000580" name="MSn spectrum" value=""/>\n'
                   '          <cvParam cvRef="MS" accession="MS:1000511" name="ms level" value="2"/>\n'
                   '          <cvParam cvRef="MS" accession="MS:1000130" name="positive scan" value=""/>\n'
                   '          <cvParam cvRef="MS" accession="MS:1000127" name="centroid spectrum" value=""/>\n')
            f = "FTMS + c NSI d Full ms2 500.0000@hcd30.00 [100.0000-1000.0000]"
        body = (f'        <spectrum index="{i}" id="{nid}" defaultArrayLength="{len(mz)}">\n' + cvs +
                '          <scanList count="1">\n'
                '            <cvParam cvRef="MS" accession="MS:1000795" name="no combination" value=""/>\n'
                '            <scan>\n'
                f'              <cvParam cvRef="MS" accession="MS:1000016" name="scan start time" value="{0.01 * i}" unitCvRef="UO" unitAccession="UO:0000031" unitName="minute"/>\n'
                f'              <cvParam cvRef="MS" accession="MS:1000512" name="filter string" value="{f}"/>\n'
                '              <scanWindowList count="1">\n                <scanWindow>\n'
                '                  <cvParam cvRef="MS" accession="MS:1000501" name="scan window lower limit" value="350.0"/>\n'
                '                </scanWindow>\n              </scanWindowList>\n'
                '            </scan>\n          </scanList>\n'
                + ('          <precursorList count="1">\n            <precursor>\n'
                   '              <selectedIonList count="1">\n                <selectedIon>\n'
                   '                  <cvParam cvRef="MS" accession="MS:1000744" name="selected ion m/z" value="500.0"/>\n'
                   '                </selectedIon>\n              </selectedIonList>\n'
                   '            </precursor>\n          </precursorList>\n' if kind == "ms2" else "")
                + '          <binaryDataArrayList count="2">\n'
                + _arr(mz, ACC_MZ, "m/z array", bda_extra) + _arr(it, ACC_INT, "intensity array") +
                '          </binaryDataArrayList>\n        </spectrum>\n')
        parts.append(body)
    parts.append('      </spectrumList>\n    </run>\n  </mzML>\n  ')
    blob = "".join(parts).encode()
    offsets = [m.start() for m in re.finditer(rb"<spectrum ", blob)]
    index = ('<indexList count="1">\n    <index name="spectrum">\n'
             + "".join(f'      <offset idRef="{nid}">{off}</offset>\n' for nid, off in zip(ids, offsets))
             + '    </index>\n  </indexList>\n').encode()
    ilo = len(blob)
    blob += index + f"  <indexListOffset>{ilo}</indexListOffset>\n  <fileChecksum>".encode()
    sha = hashlib.sha1(blob).hexdigest()
    blob += f"{sha}</fileChecksum>\n</indexedmzML>\n".encode()
    path.write_bytes(blob)
    return [sha, len(blob)]


def _expect_fail(fn, label):
    try:
        fn()
    except DecodeError:
        return
    raise AssertionError(f"accepted {label}")


def cmd_selftest(a) -> None:
    import random
    tmp = Path(a.workdir)
    tmp.mkdir(parents=True, exist_ok=True)
    rnd = random.Random(11)

    def profile(n):
        out, x = [], 346.5 + rnd.random()
        while len(out) < n:
            for _ in range(rnd.randint(5, 15)):
                out.append(x)
                x += 1.9e-3 * (x / 346.5) * (1 + 1e-6 * rnd.random())
            x += rnd.uniform(0.5, 8.0)
        return out[:n]

    spectra = []
    for k in range(7):
        if k in (2, 5):
            n = rnd.randint(1, 40)
            spectra.append(("ms2", sorted(100 + 900 * rnd.random() for _ in range(n)), [float(rnd.randint(1, 9999)) for _ in range(n)]))
        else:
            n = 0 if k == 4 else rnd.randint(1500, 4000)
            spectra.append(("ms1", profile(n), [float(rnd.choice([0, rnd.randint(1, 10**6)])) for _ in range(n)]))
    good = tmp / "good.mzML"
    sha, size = _synthetic(good, spectra)
    run = {"name": "good.mzML", "size": size, "sha1": sha, "spectra": len(spectra), "condition": "SYN_rep1"}
    check_integrity(good, run)
    _expect_fail(lambda: check_integrity(good, {**run, "sha1": "0" * 40}), "wrong pinned sha1")
    _expect_fail(lambda: check_integrity(good, {**run, "spectra": 8}), "wrong spectrum count")
    corrupt = tmp / "corrupt.mzML"
    b = bytearray(good.read_bytes())
    pos = b.find(b"<binary>") + 20
    b[pos] = ord("A") if b[pos] != ord("A") else ord("B")
    corrupt.write_bytes(bytes(b))
    _expect_fail(lambda: check_integrity(corrupt, {**run, "name": "corrupt.mzML"}), "corrupted payload")

    ms1 = [(i, s) for i, s in enumerate(spectra) if s[0] == "ms1"]
    for dec in (iter_spectra_et, iter_spectra_re):
        res = list(dec(good))
        assert len(res) == 7, dec
        emitted = [r for r in res if r[3] >= 0]
        assert [r[0] for r in emitted] == [i for i, _ in ms1], dec
        for (idx, nid, sst, n, mz), (_, (_, emz, _)) in zip(emitted, ms1):
            assert n == len(emz) and mz == array.array("d", emz).tobytes(), (dec, idx)
            assert abs(sst - 0.01 * idx) < 1e-12 and nid.endswith(f"scan={idx + 1}"), (dec, idx)
    # end-to-end plan with both decoders gives identical rows
    root = tmp / "data"
    if root.exists():
        shutil.rmtree(root)
    (root / "samples" / DATASET_ID / SERIES_ID).mkdir(parents=True)
    r1, _, s1 = plan(tmp, iter_spectra_et, root / "samples" / DATASET_ID / SERIES_ID, root, [run])
    r2, _, s2 = plan(tmp, iter_spectra_re, None, root, [run])
    assert r1 == r2 and s1 == s2 and len(r1) == 4 and s1["empty_ms1_spectra"] == 1 and s1["ms2_skipped"] == 2
    summ = enforce(r1, s1, floors=False)
    (root / "index" / DATASET_ID).mkdir(parents=True)
    (root / "index" / DATASET_ID / "samples.jsonl").write_text("".join(json.dumps(r, sort_keys=True) + "\n" for r in r1))
    compare(root, r2, summ, None)

    bad = {
        "centroid MS1": dict(ms1_extra='          <cvParam cvRef="MS" accession="MS:1000127" name="centroid spectrum" value=""/>\n'),
        "negative MS1": dict(ms1_extra='          <cvParam cvRef="MS" accession="MS:1000129" name="negative scan" value=""/>\n'),
        "other filter": dict(filt="FTMS + p NSI SIM ms [400.0000-500.0000]"),
        "numpress": dict(bda_extra='              <cvParam cvRef="MS" accession="MS:1002312" name="MS-Numpress linear prediction compression" value=""/>\n'),
    }
    for label, kw in bad.items():
        p = tmp / "bad.mzML"
        _synthetic(p, spectra[:3], **kw)
        for dec in (iter_spectra_et, iter_spectra_re):
            _expect_fail(lambda: list(dec(p)), f"{dec.__name__} {label}")
    p = tmp / "bad_len.mzML"
    _synthetic(p, spectra[:2])
    n0 = len(spectra[0][1])
    p.write_text(p.read_text().replace(f'defaultArrayLength="{n0}"', f'defaultArrayLength="{n0 + 1}"', 1))
    for dec in (iter_spectra_et, iter_spectra_re):
        _expect_fail(lambda: list(dec(p)), f"{dec.__name__} length mismatch")
    p = tmp / "bad_count.mzML"
    _synthetic(p, spectra[:2])
    p.write_text(p.read_text().replace('<spectrumList count="2"', '<spectrumList count="3"', 1))
    for dec in (iter_spectra_et, iter_spectra_re):
        _expect_fail(lambda: list(dec(p)), f"{dec.__name__} count mismatch")
    _expect_fail(lambda: check_mz("x", array.array("d", [400.0, 400.0, 401.0]).tobytes()), "tie")
    _expect_fail(lambda: check_mz("x", array.array("d", [400.0, 399.0, 401.0]).tobytes()), "descending")
    _expect_fail(lambda: check_mz("x", array.array("d", [400.0, math.nan]).tobytes()), "nan")
    widened = [{"value_count": 2000, "sample_size_bytes": 16000, "min": 1.0, "max": 2.0, "sha256": str(i)} for i in range(6)]
    _expect_fail(lambda: enforce(widened, {"consecutive_scan_shared_mz_fraction_median": 0.0, "f32_exact_values": 12000}), "float32-exact")
    _expect_fail(lambda: enforce(widened, {"consecutive_scan_shared_mz_fraction_median": 0.9, "f32_exact_values": 0}), "fixed axis")
    print("selftest ok", json.dumps(summ, sort_keys=True))


def main() -> None:
    p = argparse.ArgumentParser()
    sub = p.add_subparsers(dest="cmd", required=True)
    v = sub.add_parser("validate")
    v.add_argument("files", nargs="+")
    v.set_defaults(func=cmd_validate)
    for name, fn in (("extract", cmd_extract), ("verify", cmd_verify)):
        q = sub.add_parser(name)
        q.add_argument("--downloads", required=True)
        q.add_argument("--data-root", required=True)
        if name == "verify":
            q.add_argument("--manifest", required=True)
        q.set_defaults(func=fn)
    s = sub.add_parser("selftest")
    s.add_argument("--workdir", required=True)
    s.set_defaults(func=cmd_selftest)
    a = p.parse_args()
    try:
        a.func(a)
    except DecodeError as exc:
        print(f"FATAL: {exc}", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
