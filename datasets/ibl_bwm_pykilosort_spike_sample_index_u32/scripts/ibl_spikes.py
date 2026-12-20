#!/usr/bin/env python3
"""Pure-stdlib NPY reader, validator, builder and verifier for the IBL
Brain-Wide Map spikes.samples vectors of IBL's 2024 full-dataset spike-sorting
re-run (pykilosort 1.7.0, revision folder alf/probeNN/pykilosort/#2024-05-06#/),
one per probe insertion.

Subcommands
  selftest        synthetic NPY (v1 and v2 headers) round-trip and negative tests
  check-download  structural validation of one downloaded spikes.samples NPY,
                  pykilosort log or SpikeGLX .ap.meta file
  build           validate every pinned insertion, narrow uint64 -> uint32
                  losslessly, write samples and samples.jsonl
  verify          independent re-derivation (regex header, struct decode)
                  and value-by-value comparison

Conversion: the NPY payload is little-endian uint64 ('<u8'); every value must
be < 2**32 (and below the recording's AP-band sample count), and the vector
must be non-decreasing. Values are written unchanged as little-endian uint32.
Nothing is clipped, sorted, deduplicated or reordered: a violation fails the
build.
"""
from __future__ import annotations

import argparse
import ast
import hashlib
import json
import os
import re
import struct
import sys
import tempfile
from array import array
from collections import Counter
from pathlib import Path

DATASET_ID = "ibl_bwm_pykilosort_spike_sample_index_u32"
SERIES_ID = "spike_sample_index_u32"
MIN_VALUES = 1000
U32_LIMIT = 1 << 32
NOMINAL_RATE = 30000.0
RATE_TOL_HZ = 1.0
MIN_KEPT_FRACTION = 0.75
MIN_LABS = 10
REVISION = "#2024-05-06#"
REVISION_SEGMENT = f"/pykilosort/{REVISION}/"
REVISION_LOCAL = "rev_2024-05-06"
SORTER_VERSION = "1.7.0"
SORTER_RE = re.compile(r"Starting Pykilosort version (\d+\.\d+\.\d+[\w.+-]*)")
BIG_ENDIAN_HOST = sys.byteorder != "little"


# ---------------------------------------------------------------- NPY parsing
def parse_npy_header(blob: bytes) -> tuple[int, int]:
    """Return (data_offset, n_values) for a 1-D C-order '<u8' NPY v1/v2/v3."""
    if len(blob) < 10 or blob[:6] != b"\x93NUMPY":
        raise ValueError("bad NPY magic")
    major, minor = blob[6], blob[7]
    if major == 1:
        (hlen,) = struct.unpack_from("<H", blob, 8)
        start = 10
    elif major in (2, 3):
        if len(blob) < 12:
            raise ValueError("truncated NPY header")
        (hlen,) = struct.unpack_from("<I", blob, 8)
        start = 12
    else:
        raise ValueError(f"unsupported NPY version {major}.{minor}")
    offset = start + hlen
    if len(blob) < offset:
        raise ValueError("truncated NPY header")
    header = blob[start:offset].decode("latin1" if major < 3 else "utf8")
    meta = ast.literal_eval(header.strip())
    if not isinstance(meta, dict) or set(meta) != {"descr", "fortran_order", "shape"}:
        raise ValueError(f"unexpected NPY header {header!r}")
    if meta["descr"] != "<u8":
        raise ValueError(f"dtype {meta['descr']!r} is not '<u8'")
    if meta["fortran_order"] is not False:
        raise ValueError("fortran_order must be False")
    shape = meta["shape"]
    if not (isinstance(shape, tuple) and len(shape) == 1 and isinstance(shape[0], int)):
        raise ValueError(f"shape {shape!r} is not 1-D")
    return offset, shape[0]


def parse_npy_header_regex(blob: bytes) -> tuple[int, int]:
    """Independent header parser used by verify (regex instead of literal_eval)."""
    m = re.match(rb"\x93NUMPY([\x01\x02])\x00", blob[:8])
    if not m:
        raise ValueError("verify: expected NPY v1.0 or v2.0")
    if m.group(1) == b"\x01":
        hlen = blob[8] | (blob[9] << 8)
        start = 10
    else:
        hlen = blob[8] | (blob[9] << 8) | (blob[10] << 16) | (blob[11] << 24)
        start = 12
    header = blob[start:start + hlen].decode("latin1")
    m2 = re.fullmatch(r"\{'descr': '<u8', 'fortran_order': False, 'shape': \((\d+),\), \}\s*\n", header)
    if not m2:
        raise ValueError(f"verify: unexpected header {header!r}")
    return start + hlen, int(m2.group(1))


def read_npy_u64(path: Path, size: int | None = None) -> array:
    blob = path.read_bytes()
    if size is not None and len(blob) != size:
        raise ValueError(f"{path.name}: size {len(blob)} != pinned {size}")
    offset, n = parse_npy_header(blob)
    payload = memoryview(blob)[offset:]
    if len(payload) != 8 * n:
        raise ValueError(f"{path.name}: payload {len(payload)} bytes != 8 x {n}")
    vals = array("Q")
    if vals.itemsize != 8:
        raise RuntimeError("array('Q') is not 8 bytes on this platform")
    vals.frombytes(payload)
    if BIG_ENDIAN_HOST:
        vals.byteswap()
    return vals


# ---------------------------------------------------------------- SpikeGLX meta
def parse_meta(text: str) -> dict:
    meta = {}
    for line in text.splitlines():
        if "=" in line:
            k, v = line.split("=", 1)
            meta[k.strip().lstrip("~")] = v.strip()
    return meta


def meta_gate(meta: dict) -> tuple[list[str], dict]:
    """Return (reasons, facts). Empty reasons = Neuropixels 1.0 AP band at ~30 kHz."""
    reasons, facts = [], {}
    if meta.get("typeThis") != "imec":
        reasons.append(f"typeThis={meta.get('typeThis')!r}")
    try:
        rate = float(meta["imSampRate"])
    except (KeyError, ValueError):
        rate = float("nan")
    facts["im_samp_rate"] = rate
    if not abs(rate - NOMINAL_RATE) <= RATE_TOL_HZ:
        reasons.append(f"imSampRate={rate}")
    if meta.get("nSavedChans") != "385":
        reasons.append(f"nSavedChans={meta.get('nSavedChans')!r}")
    if meta.get("snsApLfSy") != "384,0,1":
        reasons.append(f"snsApLfSy={meta.get('snsApLfSy')!r}")
    ptype = meta.get("imDatPrb_type")
    imro = meta.get("imroTbl", "")
    m = re.match(r"\((\d+),(\d+)", imro)
    imro_type = m.group(1) if m else None
    facts["imDatPrb_type"] = ptype
    facts["imro_type"] = imro_type
    # Neuropixels 1.0 (incl. phase 3B / 3A metas that predate imDatPrb_type): type 0
    if ptype not in (None, "0") or imro_type != "0":
        reasons.append(f"not Neuropixels 1.0 (imDatPrb_type={ptype!r}, imroTbl type={imro_type!r})")
    try:
        fsize = int(meta["fileSizeBytes"])
        n_samp = fsize // (2 * 385)
        if fsize % (2 * 385):
            reasons.append("fileSizeBytes not a multiple of 770")
    except (KeyError, ValueError):
        n_samp = 0
        reasons.append("no fileSizeBytes")
    facts["recording_samples"] = n_samp
    return reasons, facts


# ---------------------------------------------------------------- analysis
def analyse(vals: array, recording_samples: int) -> dict:
    """Structural checks shared by check-download and build; raises on violation."""
    n = len(vals)
    if n < MIN_VALUES:
        raise ValueError(f"only {n} values")
    lo, hi = vals[0], vals[-1]
    ties = 0
    prev = lo
    for v in vals:
        d = v - prev
        if d < 0:
            raise ValueError("spikes.samples is not non-decreasing")
        if d == 0:
            ties += 1
        prev = v
    ties -= 1  # the first comparison is vals[0] with itself
    if hi >= U32_LIMIT:
        raise ValueError(f"max {hi} >= 2**32; refusing to clip")
    if recording_samples and hi >= recording_samples:
        raise ValueError(f"max sample {hi} >= recording length {recording_samples}")
    if lo == hi:
        raise ValueError("constant series")
    return {"values": n, "min": lo, "max": hi, "ties": ties,
            "mean_gap": (hi - lo) / (n - 1), "bits_used": hi.bit_length()}


def sample_name(row: dict) -> str:
    return f"{row['lab']}_{row['subject']}_{row['date']}_{row['number']}_{row['probe']}.bin"


def load_sources(path: Path) -> list[dict]:
    lines = path.read_text(encoding="utf-8").splitlines()
    head = lines[0].split("\t")
    rows = [dict(zip(head, ln.split("\t"))) for ln in lines[1:] if ln.strip()]
    for r in rows:
        r["size_bytes"] = int(r["size_bytes"])
        r["meta_size"] = int(r["meta_size"])
        r["log_size"] = int(r["log_size"])
    return rows


def local_rel(key: str) -> str:
    """Bucket key -> local relative path: strip 'data/', map the revision folder
    '#2024-05-06#' to 'rev_2024-05-06'; any other '#' is refused."""
    if not key.startswith("data/"):
        raise ValueError(f"unexpected key {key!r}")
    rel = key[len("data/"):].replace(REVISION, REVISION_LOCAL)
    if "#" in rel or ".." in rel.split("/"):
        raise ValueError(f"unexpected revision or path segment in {key!r}")
    return rel


def local_file(downloads: Path, key: str) -> Path:
    return downloads / "files" / local_rel(key)


def check_revision_keys(row: dict) -> None:
    """samples and log must sit in alf/probeNN/pykilosort/#2024-05-06#/; meta has no '#'."""
    for k in ("key", "log_key"):
        if row[k].count("#") != 2 or REVISION_SEGMENT not in row[k]:
            raise SystemExit(f"{k} not in the {REVISION} revision folder: {row[k]}")
    if "#" in row["meta_key"]:
        raise SystemExit(f"meta key with '#': {row['meta_key']}")


def sorter_version(log_text: str) -> str | None:
    """Version from the first 'Starting Pykilosort version X' line of a pykilosort log."""
    m = SORTER_RE.search(log_text)
    return m.group(1) if m else None


# ---------------------------------------------------------------- S3 ETag
MIB = 1024 * 1024
MULTIPART_CHUNK = 8 * MIB  # boto3 / aws-cli default multipart_chunksize


def s3_etag(path: Path, part_size: int) -> str:
    """S3 ETag of a file: plain MD5 (part_size 0), or MD5-of-part-MD5s + '-N'."""
    if part_size == 0:
        h = hashlib.md5()
        with open(path, "rb") as fh:
            for chunk in iter(lambda: fh.read(1 << 20), b""):
                h.update(chunk)
        return h.hexdigest()
    digests = b""
    with open(path, "rb") as fh:
        while True:
            part = fh.read(part_size)
            if not part:
                break
            digests += hashlib.md5(part).digest()
    return f"{hashlib.md5(digests).hexdigest()}-{len(digests) // 16}"


def candidate_part_sizes(size: int, n_parts: int) -> list[int]:
    """Part sizes consistent with an N-part upload of `size` bytes: power-of-two
    MiB first (8, 16, 32, 64, ... the aws-cli/boto3 defaults and their doublings),
    then 5 MiB and every other whole MiB, then whole MB."""
    def fits(p: int) -> bool:
        return p > 0 and -(-size // p) == n_parts
    cands = [p * MIB for p in (8, 16, 32, 64, 128, 256, 512, 1024, 5)]
    lo, hi = size // n_parts, size // max(1, n_parts - 1) + 1
    cands += [m * MIB for m in range(max(1, lo // MIB), hi // MIB + 2)]
    cands += [m * 1_000_000 for m in range(max(1, lo // 1_000_000), hi // 1_000_000 + 2)]
    out = []
    for p in cands:
        if fits(p) and p not in out:
            out.append(p)
    return out


def check_etag(path: Path, etag: str) -> int:
    """Recompute the content ETag; return the matching part size (0 = single part)."""
    m = re.fullmatch(r"([0-9a-f]{32})(?:-(\d+))?", etag)
    if not m:
        raise SystemExit(f"{path}: unrecognised ETag {etag!r}")
    if not m.group(2):
        got = s3_etag(path, 0)
        if got != etag:
            raise SystemExit(f"{path}: content MD5 {got} != pinned {etag}")
        return 0
    n_parts = int(m.group(2))
    cands = candidate_part_sizes(path.stat().st_size, n_parts)
    for p in cands:
        if s3_etag(path, p) == etag:
            return p
    raise SystemExit(f"{path}: no part size among {len(cands)} candidates reproduces pinned ETag {etag}")


# ---------------------------------------------------------------- commands
def cmd_check_download(args) -> int:
    p = Path(args.file)
    part = check_etag(p, args.etag)
    if part:
        print(f"content ETag ok (part size {part} bytes)")
    if args.kind == "log":
        blob = p.read_bytes()
        if len(blob) != args.size:
            raise SystemExit(f"{p}: size {len(blob)} != {args.size}")
        ver = sorter_version(blob.decode("utf-8", "replace"))
        if ver != SORTER_VERSION:
            raise SystemExit(f"{p}: pykilosort log reports version {ver!r}, need {SORTER_VERSION}")
        print(f"ok log pykilosort {ver}")
        return 0
    if args.kind == "meta":
        blob = p.read_bytes()
        if len(blob) != args.size:
            raise SystemExit(f"{p}: size {len(blob)} != {args.size}")
        meta = parse_meta(blob.decode("latin1"))
        if "imSampRate" not in meta or "fileSizeBytes" not in meta:
            raise SystemExit(f"{p}: not a SpikeGLX imec meta file")
        reasons, facts = meta_gate(meta)
        print(f"ok meta rate={facts['im_samp_rate']} samples={facts['recording_samples']} "
              f"gate={'pass' if not reasons else 'FAIL: ' + '; '.join(reasons)}")
        return 0
    vals = read_npy_u64(p, args.size)
    st = analyse(vals, 0)
    print(f"ok values={st['values']} max={st['max']} ties={st['ties']} mean_gap={st['mean_gap']:.2f}")
    return 0


def cmd_prune(args) -> int:
    """Delete files under <downloads>/files/ that sources.tsv no longer pins
    (e.g. outputs of an earlier selection) so they do not count against the cap."""
    rows = load_sources(Path(args.sources))
    root = Path(args.downloads) / "files"
    keep = set()
    for row in rows:
        for k in ("key", "log_key", "meta_key"):
            rel = local_rel(row[k])
            keep.update({rel, rel + ".ok", rel + ".part", rel + ".headers"})
    n = freed = 0
    if root.is_dir():
        for f in sorted(root.rglob("*")):
            if f.is_file() and str(f.relative_to(root)) not in keep:
                freed += f.stat().st_size
                f.unlink()
                n += 1
        for d in sorted((d for d in root.rglob("*") if d.is_dir()), key=lambda d: -len(d.parts)):
            if not any(d.iterdir()):
                d.rmdir()
    print(f"prune: removed {n} unpinned files ({freed} bytes)")
    return 0


def cmd_build(args) -> int:
    rows = load_sources(Path(args.sources))
    downloads = Path(args.downloads)
    data_root = Path(args.data_root)
    out_dir = Path(args.samples_dir) / SERIES_ID
    out_dir.mkdir(parents=True, exist_ok=True)
    for old in out_dir.glob("*"):
        old.unlink()
    index_rows, kept, dropped = [], [], []
    for row in rows:
        check_revision_keys(row)
        mblob = local_file(downloads, row["meta_key"]).read_bytes()
        if len(mblob) != row["meta_size"]:
            raise SystemExit(f"meta size mismatch {row['meta_key']}")
        reasons, facts = meta_gate(parse_meta(mblob.decode("latin1")))
        lblob = local_file(downloads, row["log_key"]).read_bytes()
        if len(lblob) != row["log_size"]:
            raise SystemExit(f"log size mismatch {row['log_key']}")
        ver = sorter_version(lblob.decode("utf-8", "replace"))
        facts["sorter_version"] = ver
        if ver != SORTER_VERSION:
            reasons.append(f"pykilosort log version {ver!r} != {SORTER_VERSION}")
        rec = {k: row[k] for k in ("order", "lab", "subject", "date", "number", "probe", "key", "etag")}
        rec.update(facts)
        if reasons:
            rec["reason"] = "; ".join(reasons)
            dropped.append(rec)
            print(f"DROP {row['key']}: {rec['reason']}")
            continue
        vals = read_npy_u64(local_file(downloads, row["key"]), row["size_bytes"])
        st = analyse(vals, facts["recording_samples"])  # raises: fail the build, never clip
        out32 = array("I", vals)  # every value < 2**32 checked above: lossless
        if out32.itemsize != 4:
            raise RuntimeError("array('I') is not 4 bytes on this platform")
        if BIG_ENDIAN_HOST:
            out32.byteswap()
        data = out32.tobytes()
        name = sample_name(row)
        out = out_dir / name
        tmp = out.with_suffix(".part")
        tmp.write_bytes(data)
        os.replace(tmp, out)
        sha = hashlib.sha256(data).hexdigest()
        index_rows.append({
            "dataset_id": DATASET_ID,
            "series_id": SERIES_ID,
            "sample_path": str(out.relative_to(data_root)),
            "numeric_kind": "uint",
            "bit_width": 32,
            "endianness": "little",
            "element_size_bytes": 4,
            "sample_size_bytes": len(data),
            "value_count": st["values"],
            "sha256": sha,
            "min": st["min"],
            "max": st["max"],
            "equal_sample_ties": st["ties"],
            "mean_gap_samples": round(st["mean_gap"], 6),
            "recording_samples": facts["recording_samples"],
            "im_samp_rate": facts["im_samp_rate"],
            "lab": row["lab"],
            "subject": row["subject"],
            "session_date": row["date"],
            "session_number": row["number"],
            "probe": row["probe"],
            "source_key": row["key"],
            "source_etag": row["etag"],
            "sorter": "pykilosort",
            "sorter_version": ver,
            "revision": REVISION,
            "sorter_log_key": row["log_key"],
        })
        rec.update(st)
        kept.append(rec)
        print(f"KEEP {name} values={st['values']} max={st['max']} bits={st['bits_used']} "
              f"ties={st['ties']} mean_gap={st['mean_gap']:.2f}")
    if len(kept) < MIN_KEPT_FRACTION * len(rows):
        raise SystemExit(f"only {len(kept)}/{len(rows)} insertions passed the meta gate")
    labs = Counter(r["lab"] for r in kept)
    if len(labs) < MIN_LABS:
        raise SystemExit(f"only {len(labs)} labs realized")
    index = Path(args.index)
    index.parent.mkdir(parents=True, exist_ok=True)
    with open(index.with_suffix(".part"), "w", encoding="utf-8") as fh:
        for r in index_rows:
            fh.write(json.dumps(r, sort_keys=True) + "\n")
    os.replace(index.with_suffix(".part"), index)
    total_values = sum(r["value_count"] for r in index_rows)
    summary = {
        "dataset_id": DATASET_ID,
        "selected_insertions": len(rows),
        "kept_insertions": len(kept),
        "dropped_insertions": len(dropped),
        "labs": dict(sorted(labs.items())),
        "total_values": total_values,
        "total_bytes": 4 * total_values,
        "global_max": max(r["max"] for r in index_rows),
        "total_ties": sum(r["equal_sample_ties"] for r in index_rows),
        "kept": kept,
        "dropped": dropped,
    }
    stats = Path(args.stats)
    stats.parent.mkdir(parents=True, exist_ok=True)
    stats.write_text(json.dumps(summary, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    print(f"kept={len(kept)} dropped={len(dropped)} labs={len(labs)} values={total_values} "
          f"bytes={4 * total_values} global_max={summary['global_max']}")
    return 0


def toml_series_totals(manifest: Path) -> tuple[int, int]:
    text = manifest.read_text(encoding="utf-8")
    block = text.split("[[series]]", 1)[1]
    sc = int(re.search(r"^sample_count\s*=\s*(\d+)", block, re.M).group(1))
    tb = int(re.search(r"^total_size_bytes\s*=\s*(\d+)", block, re.M).group(1))
    return sc, tb


def verify_meta_ok(text: str) -> tuple[bool, int]:
    """Independent re-derivation of the meta gate (regex on raw text)."""
    def get(k):
        m = re.search(rf"^~?{re.escape(k)}=(.*)$", text, re.M)
        return m.group(1).strip() if m else None
    rate = get("imSampRate")
    fsize = get("fileSizeBytes")
    ptype = get("imDatPrb_type")
    imro = get("imroTbl") or ""
    ok = (get("typeThis") == "imec" and rate is not None and abs(float(rate) - 30000.0) <= 1.0
          and get("nSavedChans") == "385" and get("snsApLfSy") == "384,0,1"
          and ptype in (None, "0") and imro.startswith("(0,")
          and fsize is not None and int(fsize) % 770 == 0)
    return ok, (int(fsize) // 770 if fsize else 0)


def cmd_verify(args) -> int:
    rows = load_sources(Path(args.sources))
    downloads = Path(args.downloads)
    data_root = Path(args.data_root)
    index_rows = [json.loads(ln) for ln in Path(args.index).read_text(encoding="utf-8").splitlines() if ln]
    by_path = {r["sample_path"]: r for r in index_rows}
    if len(by_path) != len(index_rows):
        raise SystemExit("duplicate sample_path in index")
    stats = json.loads(Path(args.stats).read_text(encoding="utf-8"))
    out_dir = Path(args.samples_dir) / SERIES_ID
    expected_paths, seen_sha, errors, dropped_keys = set(), set(), [], []
    for row in rows:
        # independent revision-folder check on the raw keys
        for k in ("key", "log_key"):
            if "/pykilosort/#2024-05-06#/" not in row[k] or row[k].count("#") != 2:
                errors.append(f"{k} outside the #2024-05-06# revision folder: {row[k]}")
        if "#" in row["meta_key"] or "/pykilosort/" in row["meta_key"]:
            errors.append(f"unexpected meta key {row['meta_key']}")
        mtext = local_file(downloads, row["meta_key"]).read_bytes().decode("latin1")
        ok, rec_samples = verify_meta_ok(mtext)
        # independent sorter-version check: ANSI-stripped first matching line, exact token
        lraw = local_file(downloads, row["log_key"]).read_bytes()
        if len(lraw) != row["log_size"]:
            raise SystemExit(f"log size mismatch {row['log_key']}")
        ltext = re.sub(rb"\x1b\[[0-9;]*m", b"", lraw).decode("latin1")
        vline = next((ln for ln in ltext.splitlines() if "Starting Pykilosort version" in ln), "")
        log_ok = vline.split("Starting Pykilosort version", 1)[-1].strip() == "1.7.0"
        ok = ok and log_ok
        rel = str((out_dir / sample_name(row)).relative_to(data_root))
        if not ok:
            dropped_keys.append(row["key"])
            if rel in by_path or (data_root / rel).exists():
                errors.append(f"meta-gated insertion was emitted: {row['key']}")
            continue
        blob = local_file(downloads, row["key"]).read_bytes()
        if len(blob) != row["size_bytes"]:
            raise SystemExit(f"size mismatch {row['key']}")
        offset, n = parse_npy_header_regex(blob)
        if len(blob) - offset != 8 * n:
            raise SystemExit(f"payload mismatch {row['key']}")
        src = struct.unpack(f"<{n}Q", blob[offset:])
        del blob
        expected_paths.add(rel)
        r = by_path.get(rel)
        if r is None:
            errors.append(f"missing index row for {rel}")
            continue
        sample = (data_root / rel).read_bytes()
        if len(sample) != 4 * n:
            errors.append(f"{rel}: {len(sample)} bytes != 4 x {n}")
            continue
        out = struct.unpack(f"<{n}I", sample)
        if out != src:
            errors.append(f"{rel}: stored uint32 values differ from source uint64 values")
        if any(b < a for a, b in zip(out, out[1:])):
            errors.append(f"{rel}: not non-decreasing")
        lo, hi = min(out), max(out)
        if lo == hi:
            errors.append(f"constant sample {rel}")
        if hi >= rec_samples:
            errors.append(f"{rel}: max {hi} beyond recording length {rec_samples}")
        if n < MIN_VALUES:
            errors.append(f"{rel}: only {n} values")
        ties = sum(1 for a, b in zip(out, out[1:]) if a == b)
        sha = hashlib.sha256(sample).hexdigest()
        if sha in seen_sha:
            errors.append(f"duplicate sample content: {rel}")
        seen_sha.add(sha)
        checks = {
            "dataset_id": DATASET_ID, "series_id": SERIES_ID, "numeric_kind": "uint",
            "bit_width": 32, "endianness": "little", "element_size_bytes": 4,
            "sample_size_bytes": len(sample), "value_count": n, "sha256": sha,
            "min": lo, "max": hi, "equal_sample_ties": ties, "recording_samples": rec_samples,
            "source_key": row["key"], "source_etag": row["etag"],
            "sorter": "pykilosort", "sorter_version": "1.7.0", "revision": "#2024-05-06#",
            "sorter_log_key": row["log_key"],
        }
        for key, want in checks.items():
            if r.get(key) != want:
                errors.append(f"{rel}: index {key}={r.get(key)!r} expected {want!r}")
    if set(by_path) != expected_paths:
        errors.append(f"index paths differ: extra={sorted(set(by_path) - expected_paths)[:3]} "
                      f"missing={sorted(expected_paths - set(by_path))[:3]}")
    on_disk = {str(p.relative_to(data_root)) for p in out_dir.glob("*")}
    if on_disk != expected_paths:
        errors.append(f"sample dir differs from expected: extra={sorted(on_disk - expected_paths)[:3]}")
    if sorted(dropped_keys) != sorted(d["key"] for d in stats["dropped"]):
        errors.append("dropped-insertion set differs from build stats")
    subjects = [r["subject"] for r in index_rows]
    if len(set(subjects)) != len(subjects):
        errors.append("two insertions share a subject")
    sc, tb = toml_series_totals(Path(args.manifest))
    total = sum(r["sample_size_bytes"] for r in index_rows)
    if sc != len(index_rows) or tb != total:
        errors.append(f"manifest sample_count/total_size_bytes {sc}/{tb} != realized {len(index_rows)}/{total}")
    if len({r["lab"] for r in index_rows}) < MIN_LABS:
        errors.append(f"fewer than {MIN_LABS} labs realized")
    if errors:
        for e in errors[:50]:
            print("ERROR", e)
        raise SystemExit(f"verify failed with {len(errors)} errors")
    print(f"verify ok samples={len(index_rows)} bytes={total} dropped={len(dropped_keys)}")
    return 0


# ---------------------------------------------------------------- selftest
def make_npy(values, descr="<u8", shape=None, fortran=False, version=1) -> bytes:
    shape = (len(values),) if shape is None else shape
    header = "{'descr': '%s', 'fortran_order': %s, 'shape': %r, }" % (descr, fortran, shape)
    pre = 10 if version == 1 else 12
    pad = 64 - (pre + len(header) + 1) % 64
    header = (header + " " * pad + "\n").encode()
    fmt = {"<u8": "Q", "<u4": "I", "<f8": "d"}[descr]
    hl = struct.pack("<H", len(header)) if version == 1 else struct.pack("<I", len(header))
    return b"\x93NUMPY" + bytes([version, 0]) + hl + header + struct.pack(f"<{len(values)}{fmt}", *values)


SYN_META = """typeThis=imec
imSampRate=30000.12
nSavedChans=385
snsApLfSy=384,0,1
fileSizeBytes={fsize}
imDatPrb_type=0
~imroTbl=(0,384)(0 0 0 500 250 1)
"""


def cmd_selftest(_args) -> int:
    import random
    rnd = random.Random(11)
    t, vals = 150, []
    for _ in range(20000):
        t += rnd.choice((0, 0, 1, 3, 17, 45, 90, 400))
        vals.append(t)
    vals[-1] = 156_741_190 + 2_000_000_000  # use upper bits too
    with tempfile.TemporaryDirectory() as td:
        for version in (1, 2):
            blob = make_npy(vals, version=version)
            p = Path(td) / f"x{version}.npy"
            p.write_bytes(blob)
            got = read_npy_u64(p, len(blob))
            assert list(got) == vals
            assert parse_npy_header_regex(blob) == parse_npy_header(blob)
            st = analyse(got, 0)
            assert st["ties"] == sum(1 for a, b in zip(vals, vals[1:]) if a == b)
            out = array("I", got).tobytes()
            assert struct.unpack(f"<{len(vals)}I", out) == tuple(vals)
        # meta gate
        reasons, facts = meta_gate(parse_meta(SYN_META.format(fsize=770 * 3_000_000_000)))
        assert not reasons and facts["recording_samples"] == 3_000_000_000, reasons
        assert verify_meta_ok(SYN_META.format(fsize=770 * 5))[0]
        np2 = SYN_META.format(fsize=770).replace("imDatPrb_type=0", "imDatPrb_type=21").replace("(0,384)", "(21,384)")
        assert meta_gate(parse_meta(np2))[0] and not verify_meta_ok(np2)[0]
        old3b = SYN_META.format(fsize=770).replace("imDatPrb_type=0\n", "")
        assert not meta_gate(parse_meta(old3b))[0] and verify_meta_ok(old3b)[0]
        # S3 ETag (single-part and multipart with 8 MiB parts)
        big = Path(td) / "big.bin"
        payload = bytes(range(256)) * (MULTIPART_CHUNK // 256 * 2 + 3)
        big.write_bytes(payload)
        want = hashlib.md5(hashlib.md5(payload[:MULTIPART_CHUNK]).digest()
                           + hashlib.md5(payload[MULTIPART_CHUNK:2 * MULTIPART_CHUNK]).digest()
                           + hashlib.md5(payload[2 * MULTIPART_CHUNK:]).digest()).hexdigest() + "-3"
        assert s3_etag(big, MULTIPART_CHUNK) == want
        assert s3_etag(big, 0) == hashlib.md5(payload).hexdigest()
        assert check_etag(big, want) == MULTIPART_CHUNK
        assert check_etag(big, hashlib.md5(payload).hexdigest()) == 0
        # non-default part size (16 MiB, 2 parts) must be found, not assumed
        want16 = hashlib.md5(hashlib.md5(payload[:2 * MULTIPART_CHUNK]).digest()
                             + hashlib.md5(payload[2 * MULTIPART_CHUNK:]).digest()).hexdigest() + "-2"
        assert check_etag(big, want16) == 2 * MULTIPART_CHUNK
        # revision-folder path mapping and key checks
        k = "data/lab/Subjects/S/2020-01-01/001/alf/probe00/pykilosort/#2024-05-06#/spikes.samples.x.npy"
        assert local_rel(k) == "lab/Subjects/S/2020-01-01/001/alf/probe00/pykilosort/rev_2024-05-06/spikes.samples.x.npy"
        for badk in (k.replace("2024-05-06", "2024-03-22"), "data/a/../b"):
            try:
                local_rel(badk)
            except ValueError:
                pass
            else:
                raise AssertionError(f"bad key mapped: {badk}")
        good_row = {"key": k, "log_key": k.replace("spikes.samples.x.npy", "_ibl_log.info_pykilosort.x.log"),
                    "meta_key": "data/lab/Subjects/S/2020-01-01/001/raw_ephys_data/probe00/x.ap.meta"}
        check_revision_keys(good_row)
        for bad_row in ({**good_row, "key": k.replace("#2024-05-06#/", "")},
                        {**good_row, "log_key": good_row["log_key"].replace("05-06", "03-22")}):
            try:
                check_revision_keys(bad_row)
            except SystemExit:
                pass
            else:
                raise AssertionError("non-revision key accepted")
        # sorter-version parsing on an ANSI-coloured pykilosort log head
        log = "\x1b[0m13:09:50.140 [I] ibl:93               Starting Pykilosort version 1.7.0\x1b[0m\n"
        assert sorter_version(log) == "1.7.0"
        assert sorter_version(log.replace("1.7.0", "1.7.1")) == "1.7.1"
        assert sorter_version(log.replace("1.7.0", "1.7.0.dev2")) == "1.7.0.dev2"
        assert sorter_version("no version here") is None
        try:
            check_etag(big, want[:-1] + "2")
        except SystemExit:
            pass
        else:
            raise AssertionError("wrong ETag accepted")
        lf = SYN_META.format(fsize=770).replace("30000.12", "2500.0")
        assert meta_gate(parse_meta(lf))[0] and not verify_meta_ok(lf)[0]
        # recording-length check
        try:
            analyse(array("Q", vals), vals[-1])
        except ValueError:
            pass
        else:
            raise AssertionError("beyond-recording sample accepted")
        # semantic rejections
        bad_cases = [
            vals[:5000] + [vals[4999] - 1] + vals[5000:6000],   # decreasing
            vals[:5000] + [U32_LIMIT],                          # needs > 32 bits
            [7] * 2000,                                         # constant
            vals[:10],                                          # too short
        ]
        for case in bad_cases:
            try:
                analyse(array("Q", case), 0)
            except ValueError:
                pass
            else:
                raise AssertionError("invalid series accepted")
        blob = make_npy(vals)
        for wrong in (make_npy(vals[:100], "<u4"), make_npy(vals[:100], fortran=True),
                      make_npy(vals[:100], shape=(10, 10)), blob[:-8], b"NOTNPY" + blob[6:],
                      make_npy([1.0] * 100, "<f8")):
            q = Path(td) / "bad.npy"
            q.write_bytes(wrong)
            try:
                read_npy_u64(q)
            except (ValueError, SyntaxError):
                pass
            else:
                raise AssertionError("invalid NPY accepted")
            try:
                off, n = parse_npy_header_regex(wrong)
            except ValueError:
                continue
            assert len(wrong) - off != 8 * n, "verify parser accepted invalid NPY"
    print("selftest ok")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("selftest")
    pr = sub.add_parser("prune")
    pr.add_argument("--sources", required=True)
    pr.add_argument("--downloads", required=True)
    c = sub.add_parser("check-download")
    c.add_argument("--kind", choices=("samples", "log", "meta"), required=True)
    c.add_argument("--file", required=True)
    c.add_argument("--size", type=int, required=True)
    c.add_argument("--etag", required=True)
    for name in ("build", "verify"):
        b = sub.add_parser(name)
        for opt in ("--sources", "--downloads", "--data-root", "--samples-dir", "--index", "--stats"):
            b.add_argument(opt, required=True)
        if name == "verify":
            b.add_argument("--manifest", required=True)
    args = ap.parse_args()
    return {"selftest": cmd_selftest, "check-download": cmd_check_download, "prune": cmd_prune,
            "build": cmd_build, "verify": cmd_verify}[args.cmd](args)


if __name__ == "__main__":
    sys.exit(main())
