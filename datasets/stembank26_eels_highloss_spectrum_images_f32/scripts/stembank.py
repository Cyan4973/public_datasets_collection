#!/usr/bin/env python3
"""STEM-Bank-26 high-loss EELS spectrum images (Gatan DM4) -> raw float32 samples.

Subcommands
  selftest         synthetic-DM4 writer/reader/validator self-test (no I/O)
  select           apply the documented selection rule to the bucket inventory CSV
  candidates       discovery: inventory rows passing the metadata rule, with /resolve/ URLs
  probe-tails      discovery: HQ-dark-correction flag from saved 64 KB file tails -> tail_probe.tsv
  tree-urls       discovery: print the bucket tree API URL of every selected file's folder
  make-pins        discovery: join the selection with saved tree API pages -> pins.tsv
  check-license    validate the arXiv HTML availability / CC BY 4.0 sentence
  check-inventory  validate the inventory CSV (size, sha256) and that it re-derives pins.tsv
  pins             print key, resolve URL, size and xetHash rows for download.sh
  check-head       validate the HEAD response of a /resolve/ URL (302, xetHash, size)
  check-file       fully validate one downloaded DM4 against its pin
  inventory        validate all downloads and write source_inventory.json
  build / verify   emit and independently re-check samples, index and manifest

Pure standard library. Network I/O is done by the shell scripts with curl.
"""

from __future__ import annotations

import argparse
import array
import collections
import csv
import hashlib
import html
import io
import json
import math
import re
import shutil
import struct
import sys
import tomllib
import urllib.parse
from pathlib import Path

sys.dont_write_bytecode = True  # keep the recipe directory free of __pycache__
sys.path.insert(0, str(Path(__file__).resolve().parent))
import dm4  # noqa: E402

DATASET_ID = "stembank26_eels_highloss_spectrum_images_f32"
SERIES_ID = "eels_highloss_si_f32"
BUCKET = "ghollyer/STEM-Bank-26"
RESOLVE_BASE = f"https://huggingface.co/buckets/{BUCKET}/resolve/"
TREE_BASE = f"https://huggingface.co/api/buckets/{BUCKET}/tree/"
BUCKET_DATA_PREFIX = "data/"   # inventory paths are relative to the bucket's data/ folder
PINS_PATH = Path(__file__).resolve().parent / "pins.tsv"
PROBE_PATH = Path(__file__).resolve().parent / "tail_probe.tsv"
PROBE_FIELDS = ["source_file_id", "hq_dark_applied"]
PIN_FIELDS = ["key", "source_file_id", "session_id", "acquisition_timestamp", "shape",
              "bucket_path", "size", "xet_hash"]

# Inventory CSV _archive_inventory/metric_csvs/eels_dispersion_ev_per_channel.csv
# (tree API 2026-11-30: size 2128971, xetHash 2f6c8f57...); sha256 of the bytes.
INVENTORY_SIZE = 2128971
INVENTORY_SHA256 = "7d200892209e23a0879c45f9c963715e8297566f73da33beb78cfba90f34a3fe"
INVENTORY_XET = "2f6c8f57babf587a4b91bba133973e3ff2c99f40d602c09419db66c9566a5f29"
LICENSE_SENTENCE = re.compile(
    r"The full dataset and codebase is available at https://huggingface\.co/buckets/ghollyer/STEM-Bank-26"
    r" and at the Materials Data Facility \(https://www\.materialsdatafacility\.org/\) under a CC BY 4\.0 license")

# Selection rule (see README):
TITLE = "EELS Spectrum Image (high-loss)"
DISPERSION = "0.25"
CHANNELS = 2048
MIN_PIXELS = 400      # at least 20 x 20 scan positions
MAX_PIXELS = 2000     # bounds the total output (~0.62 GB); smallest qualifying cube per session
# Folder-name tokens that are (or look like) personal names; any selected path
# containing one of them as a word is excluded so no names reach the outputs.
NAME_TOKENS = {"john", "jun", "yikang", "troy", "yu", "chao", "detsi", "guillaume", "juergen",
               "yihui", "ohhun", "corsi", "kai"}
EXPECTED_SAMPLES = 70

MIN_DISTINCT = 1000
MAX_MODAL_FRACTION = 0.5
MIN_SESSIONS = 60


# ---------------------------------------------------------------- utilities

def die(msg):
    print(f"ERROR: {msg}", file=sys.stderr)
    sys.exit(1)


def sha256_bytes(b):
    return hashlib.sha256(b).hexdigest()


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def resolve_url(bucket_path):
    return RESOLVE_BASE + urllib.parse.quote(bucket_path, safe="/")


def f32(x):
    return struct.unpack("<f", struct.pack("<f", x))[0]


def read_pins():
    rows = []
    with open(PINS_PATH, newline="") as f:
        r = csv.DictReader(f, delimiter="\t")
        if r.fieldnames != PIN_FIELDS:
            die(f"pins.tsv header {r.fieldnames} != {PIN_FIELDS}")
        for row in r:
            row["size"] = int(row["size"])
            rows.append(row)
    if len(rows) != EXPECTED_SAMPLES:
        die(f"pins.tsv has {len(rows)} rows, expected {EXPECTED_SAMPLES}")
    if len({r["key"] for r in rows}) != len(rows) or len({r["bucket_path"] for r in rows}) != len(rows):
        die("duplicate keys or paths in pins.tsv")
    return rows


def pin_by_key(key):
    for p in read_pins():
        if p["key"] == key:
            return p
    die(f"no pin {key}")


def shape_yx(shape):
    m = re.fullmatch(r"(\d+)x(\d+)x(\d+)", shape)
    if not m or int(m.group(1)) != CHANNELS:
        raise ValueError(f"bad shape {shape!r}")
    return int(m.group(2)), int(m.group(3))


def local_name(pin):
    return f"{pin['key']}.dm4"


# ---------------------------------------------------------------- selection

def named(path):
    return any(t in NAME_TOKENS for t in re.split(r"[^a-z]+", path.lower()))


def candidate_rows(csv_bytes):
    """Inventory rows passing the metadata part of the selection rule."""
    text = csv_bytes.decode("utf-8")
    out = []
    for r in csv.DictReader(io.StringIO(text)):
        if r["title"] != TITLE or r["eels_dispersion_ev_per_channel"] != DISPERSION or r["data_dtype"] != "float32":
            continue
        try:
            y, x = shape_yx(r["data_shape"])
        except ValueError:
            continue
        if not (MIN_PIXELS <= y * x <= MAX_PIXELS):
            continue
        if named(r["path"]) or named(r["session_key"]):
            continue
        out.append(r)
    return out


def read_probe(path=None):
    """source_file_id -> True/False: HQ dark correction applied (from discovery tail probes)."""
    rows = {}
    with open(path or PROBE_PATH, newline="") as f:
        r = csv.DictReader(f, delimiter="\t")
        if r.fieldnames != PROBE_FIELDS:
            die(f"tail_probe.tsv header {r.fieldnames} != {PROBE_FIELDS}")
        for row in r:
            if row["hq_dark_applied"] not in ("true", "false"):
                die(f"bad tail_probe row {row}")
            rows[row["source_file_id"]] = row["hq_dark_applied"] == "true"
    return rows


def select_rows(csv_bytes, probe=None):
    probe = read_probe() if probe is None else probe
    by_session = collections.defaultdict(list)
    for r in candidate_rows(csv_bytes):
        if r["source_file_id"] not in probe:
            die(f"candidate {r['source_file_id']} missing from tail_probe.tsv; rerun discover.sh")
        if not probe[r["source_file_id"]]:
            continue
        y, x = shape_yx(r["data_shape"])
        by_session[r["session_key"]].append((y * x, r["path"], r))
    picked = [min(v)[2] for v in by_session.values()]
    picked.sort(key=lambda r: (r["acquisition_timestamp"], r["path"]))
    return picked


def cmd_candidates(a):
    for r in candidate_rows(Path(a.inventory).read_bytes()):
        print(f"{r['source_file_id']}\t{resolve_url(BUCKET_DATA_PREFIX + r['path'])}")


def _find_tag(buf, kind, name, start=0):
    nb = name.encode("latin-1")
    return buf.find(bytes([kind]) + struct.pack(">H", len(nb)) + nb, start)


def tail_hq_dark(buf):
    """Discovery heuristic on the last 64 KB of a DM4: is ImageTags/EELS/Acquisition/
    HQ Dark Correction/Applied present and true? (build re-checks with a full parse)"""
    g = _find_tag(buf, dm4.TAG_GROUP, "HQ Dark Correction")
    if g < 0:
        return False
    i = _find_tag(buf, dm4.TAG_DATA, "Applied", g)
    if i < 0:
        return False
    p = i + 3 + len("Applied") + 8
    if buf[p:p + 4] != b"%%%%" or struct.unpack(">QQ", buf[p + 4:p + 20]) != (1, 8):
        return False
    return buf[p + 20] == 1


def cmd_probe_tails(a):
    out = ["\t".join(PROBE_FIELDS)]
    n_true = 0
    for r in candidate_rows(Path(a.inventory).read_bytes()):
        f = Path(a.tails_dir) / f"{r['source_file_id']}.bin"
        buf = f.read_bytes()
        if len(buf) != 65536:
            die(f"tail probe {f} has {len(buf)} bytes, expected 65536")
        hq = tail_hq_dark(buf)
        n_true += hq
        out.append(f"{r['source_file_id']}\t{'true' if hq else 'false'}")
    PROBE_PATH.write_text("\n".join(out) + "\n")
    print(f"wrote {len(out) - 1} tail probes ({n_true} with HQ dark correction) to {PROBE_PATH}")


def cmd_select(a):
    sel = select_rows(Path(a.inventory).read_bytes())
    for r in sel:
        print("\t".join([r["source_file_id"], r["session_key"], r["acquisition_timestamp"], r["data_shape"], r["path"]]))
    print(f"selected {len(sel)} cubes from {len({r['session_key'] for r in sel})} sessions", file=sys.stderr)


def cmd_tree_urls(a):
    parents = sorted({(BUCKET_DATA_PREFIX + r["path"]).rsplit("/", 1)[0] for r in select_rows(Path(a.inventory).read_bytes())})
    for i, p in enumerate(parents):
        print(f"{i:04d}\t{TREE_BASE}{urllib.parse.quote(p, safe='/')}?limit=1000")


def cmd_make_pins(a):
    sel = select_rows(Path(a.inventory).read_bytes())
    entries = {}
    for f in sorted(Path(a.trees_dir).glob("tree_*.json")):
        for e in json.loads(f.read_text()):
            if e.get("type") == "file":
                entries[e["path"]] = e
    out = ["\t".join(PIN_FIELDS)]
    for r in sel:
        bp = BUCKET_DATA_PREFIX + r["path"]
        e = entries.get(bp)
        if e is None:
            die(f"tree pages do not list {bp}")
        y, x = shape_yx(r["data_shape"])
        if not re.fullmatch(r"[0-9a-f]{64}", e["xetHash"]) or e["size"] < CHANNELS * y * x * 4:
            die(f"implausible tree entry for {bp}: {e}")
        out.append("\t".join([f"sfid{int(r['source_file_id']):06d}", r["source_file_id"], r["session_id"],
                              r["acquisition_timestamp"], r["data_shape"], bp, str(e["size"]), e["xetHash"]]))
    PINS_PATH.write_text("\n".join(out) + "\n")
    print(f"wrote {len(out) - 1} pins to {PINS_PATH}")


# ---------------------------------------------------------------- source checks

def cmd_check_license(a):
    raw = Path(a.file).read_text(encoding="utf-8", errors="replace")
    text = html.unescape(re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", raw)))
    if "STEM-Bank-26" not in text or not LICENSE_SENTENCE.search(text):
        die("arXiv 2610.36086 HTML does not contain the CC BY 4.0 availability sentence")
    print("license ok: arXiv 2610.36086 Availability states CC BY 4.0 for the bucket")


def check_inventory_bytes(b):
    if len(b) != INVENTORY_SIZE or sha256_bytes(b) != INVENTORY_SHA256:
        die(f"inventory CSV size/sha256 mismatch ({len(b)} {sha256_bytes(b)})")
    sel = select_rows(b)
    pins = read_pins()
    got = [(f"sfid{int(r['source_file_id']):06d}", BUCKET_DATA_PREFIX + r["path"], r["data_shape"]) for r in sel]
    want = [(p["key"], p["bucket_path"], p["shape"]) for p in pins]
    if got != want:
        die("selection rule applied to the inventory does not reproduce pins.tsv")
    return sel


def cmd_check_inventory(a):
    sel = check_inventory_bytes(Path(a.file).read_bytes())
    print(f"inventory ok: {len(sel)} selected cubes reproduce pins.tsv")


def cmd_pins(a):
    for p in read_pins():
        print("\t".join([p["key"], local_name(p), resolve_url(p["bucket_path"]), str(p["size"]), p["xet_hash"]]))


def cmd_check_head(a):
    pin = pin_by_key(a.key)
    text = Path(a.file).read_text(encoding="latin-1")
    # keep only the last HTTP response block (a proxy may prepend a CONNECT block)
    blocks = [b for b in re.split(r"\r?\n\r?\n", text) if re.match(r"HTTP/\S+ \d{3}", b.strip())]
    if not blocks:
        die(f"{a.key}: no HTTP response in HEAD output")
    blk = blocks[-1].strip()
    status = int(blk.split()[1])
    hdr = {}
    for line in blk.splitlines()[1:]:
        if ":" in line:
            k, v = line.split(":", 1)
            hdr[k.strip().lower()] = v.strip().strip('"')
    if status not in (302, 307):
        die(f"{a.key}: /resolve/ returned HTTP {status}, expected a 302 redirect")
    if hdr.get("x-xet-hash") != pin["xet_hash"]:
        die(f"{a.key}: x-xet-hash {hdr.get('x-xet-hash')} != pinned {pin['xet_hash']}")
    if hdr.get("x-linked-size") != str(pin["size"]):
        die(f"{a.key}: x-linked-size {hdr.get('x-linked-size')} != pinned {pin['size']}")
    print(f"head ok {a.key}")


# ---------------------------------------------------------------- DM4 validation

def payload_stats(payload):
    """Value checks on raw little-endian float32 bytes (shared policy of build and verify)."""
    if len(payload) % 4:
        raise ValueError("payload length not a multiple of 4")
    bits = array.array("I")
    bits.frombytes(payload)
    vals = array.array("f")
    vals.frombytes(payload)
    if sys.byteorder != "little":
        bits.byteswap()
        vals.byteswap()
    nonfinite = sum(1 for b in bits if (b & 0x7F800000) == 0x7F800000)
    if nonfinite:
        raise ValueError(f"{nonfinite} non-finite values (NaN/Inf are not accepted)")
    counts = collections.Counter(bits)
    modal = counts.most_common(1)[0][1] / len(bits)
    if len(counts) < MIN_DISTINCT:
        raise ValueError(f"only {len(counts)} distinct values")
    if modal > MAX_MODAL_FRACTION:
        raise ValueError(f"modal value fraction {modal:.3f} > {MAX_MODAL_FRACTION}")
    lo, hi = min(vals), max(vals)
    if not lo < hi:
        raise ValueError("constant payload")
    return {"min": lo, "max": hi, "mean": math.fsum(vals) / len(vals), "distinct_values": len(counts),
            "modal_fraction": round(modal, 6)}


def text_or_none(entry, path):
    node = dm4.optional(entry, path)
    return None if node is None else dm4.u16_text(node)


def validate_dm4(buf, shape):
    """Return (payload bytes, info dict) for the single high-loss EELS cube, or raise."""
    order, root = dm4.parse(dm4.BytesReader(buf))
    if order != 1:
        raise dm4.DM4Error("tag values are not little-endian")
    imgs = dm4.images(root)
    cubes = [im for im in imgs if len(im.dims) == 3]
    if len(cubes) != 1:
        raise dm4.DM4Error(f"expected exactly one 3-D image, found {len(cubes)} (dims {[im.dims for im in imgs]})")
    for im in imgs:
        if im is not cubes[0] and len(im.dims) != 2:
            raise dm4.DM4Error(f"unexpected non-thumbnail image dims {im.dims}")
    c = cubes[0]
    y, x = shape_yx(shape)
    if c.dims != [x, y, CHANNELS]:
        raise dm4.DM4Error(f"Dimensions {c.dims} != pinned [X={x}, Y={y}, E={CHANNELS}]")
    if (c.data_type, c.pixel_depth, c.elem_type) != (2, 4, 6):
        raise dm4.DM4Error(f"cube is not float32 (DataType {c.data_type}, PixelDepth {c.pixel_depth}, elem {c.elem_type})")
    if c.count != x * y * CHANNELS or c.data_length != 4 * c.count:
        raise dm4.DM4Error("Data array length does not match Dimensions")
    e = c.entry
    name = text_or_none(e, "Name")
    if name != TITLE:
        raise dm4.DM4Error(f"image Name {name!r} != {TITLE!r}")
    cal = dm4.lookup(e, "ImageData/Calibrations/Dimension")
    if not isinstance(cal, dm4.Group) or len(cal.entries) != 3:
        raise dm4.DM4Error("expected three dimension calibrations")
    ecal = cal.entries[2][1]
    scale = dm4.lookup(ecal, "Scale").value
    units = dm4.u16_text(dm4.lookup(ecal, "Units"))
    origin = dm4.lookup(ecal, "Origin").value
    if scale != f32(0.25) or units != "eV":
        raise dm4.DM4Error(f"energy axis calibration {scale} {units!r} is not 0.25 eV/channel")
    disp = dm4.optional(e, ("ImageTags", "EELS Spectrometer", "Dispersion (eV/ch)"))
    if disp is not None and abs(disp.value - 0.25) > 1e-6:
        raise dm4.DM4Error(f"spectrometer dispersion {disp.value} != 0.25")
    hq = dm4.optional(e, "ImageTags/EELS/Acquisition/HQ Dark Correction/Applied")
    if hq is None or hq.value is not True:
        raise dm4.DM4Error("HQ dark correction is not recorded as applied (raw integer-count regime excluded)")
    lowloss = dm4.optional(e, "ImageTags/EELS/Acquisition/Is dual acquire low-loss")
    if lowloss is not None and lowloss.value is not False:
        raise dm4.DM4Error("cube is flagged as the dual-EELS low-loss partner")
    signal = text_or_none(e, "ImageTags/Meta Data/Signal")
    if signal is not None and signal != "EELS":
        raise dm4.DM4Error(f"Meta Data Signal {signal!r} != 'EELS'")
    bcal = dm4.optional(e, "ImageData/Calibrations/Brightness/Units")
    eloss = dm4.optional(e, ("ImageTags", "EELS Spectrometer", "Energy loss (eV)"))
    model = dm4.optional(e, "ImageTags/Acquisition/Device/Source Model")
    payload = bytes(memoryview(buf)[c.data_offset:c.data_offset + c.data_length])
    stats = payload_stats(payload)
    info = {
        "shape": [CHANNELS, y, x],
        "dims_fastest_first": c.dims,
        "energy_origin_channels": origin,
        "energy_start_ev": round(-origin * scale, 6),
        "brightness_units": None if bcal is None else dm4.u16_text(bcal),
        "dual_acquire_low_loss": None if lowloss is None else lowloss.value,
        "spectrometer_energy_loss_ev": None if eloss is None else eloss.value,
        "detector_model": None if model is None else dm4.u16_text(model),
        "payload_sha256": sha256_bytes(payload),
        **stats,
    }
    return payload, info


def cmd_check_file(a):
    pin = pin_by_key(a.key)
    buf = Path(a.file).read_bytes()
    if len(buf) != pin["size"]:
        die(f"{a.key}: size {len(buf)} != pinned {pin['size']}")
    try:
        _, info = validate_dm4(buf, pin["shape"])
    except (dm4.DM4Error, ValueError) as exc:
        die(f"{a.key}: {exc}")
    print(f"file ok {a.key} shape={info['shape']} E0={info['energy_start_ev']} eV "
          f"min={info['min']:.4g} max={info['max']:.4g} distinct={info['distinct_values']}")


def cmd_inventory(a):
    dl = Path(a.download_dir)
    out = []
    for p in read_pins():
        f = dl / "dm4" / local_name(p)
        buf = f.read_bytes()
        if len(buf) != p["size"]:
            die(f"{p['key']}: size mismatch")
        _, info = validate_dm4(buf, p["shape"])
        out.append({"key": p["key"], "bucket_path": p["bucket_path"], "size": p["size"], "xet_hash": p["xet_hash"],
                    "sha256": sha256_bytes(buf), "payload_sha256": info["payload_sha256"]})
    (dl / "source_inventory.json").write_text(json.dumps(out, indent=1) + "\n")
    print(f"inventory ok: {len(out)} DM4 files, {sum(o['size'] for o in out)} bytes")


# ---------------------------------------------------------------- build / verify

def sample_rel(pin):
    return f"samples/{DATASET_ID}/{SERIES_ID}/{pin['key']}.f32"


def cmd_build(a):
    root = Path(a.data_root)
    dl = Path(a.download_dir)
    check_inventory_bytes((dl / "eels_dispersion_ev_per_channel.csv").read_bytes())
    out_dir = root / "samples" / DATASET_ID / SERIES_ID
    if out_dir.exists():
        shutil.rmtree(out_dir)
    out_dir.mkdir(parents=True)
    idx_dir = root / "index" / DATASET_ID
    idx_dir.mkdir(parents=True, exist_ok=True)
    rows = []
    for p in read_pins():
        buf = (dl / "dm4" / local_name(p)).read_bytes()
        if len(buf) != p["size"]:
            die(f"{p['key']}: local DM4 size {len(buf)} != pinned {p['size']}")
        payload, info = validate_dm4(buf, p["shape"])
        rel = sample_rel(p)
        (root / rel).write_bytes(payload)
        rows.append({
            "dataset_id": DATASET_ID, "series_id": SERIES_ID, "sample_path": rel,
            "numeric_kind": "float", "bit_width": 32, "float_format": "ieee754", "endianness": "little",
            "element_size_bytes": 4, "sample_size_bytes": len(payload), "value_count": len(payload) // 4,
            "shape": info["shape"], "axis_order": "energy_channel, scan_y, scan_x (scan_x fastest; DM4 native order)",
            "energy_dispersion_ev_per_channel": 0.25, "energy_start_ev": info["energy_start_ev"],
            "brightness_units": info["brightness_units"], "hq_dark_correction_applied": True,
            "spectrometer_energy_loss_ev": info["spectrometer_energy_loss_ev"], "detector_model": info["detector_model"],
            "min": info["min"], "max": info["max"], "mean": round(info["mean"], 6),
            "distinct_values": info["distinct_values"], "modal_fraction": info["modal_fraction"],
            "sha256": info["payload_sha256"],
            "source_key": p["key"], "source_file_id": int(p["source_file_id"]), "session_id": int(p["session_id"]),
            "acquisition_timestamp": p["acquisition_timestamp"], "source_bucket_path": p["bucket_path"],
            "source_size_bytes": p["size"], "source_xet_hash": p["xet_hash"],
        })
        print(f"built {rel} shape={info['shape']} bytes={len(payload)}")
    tmp = idx_dir / "samples.jsonl.tmp"
    tmp.write_text("".join(json.dumps(r, sort_keys=True) + "\n" for r in rows))
    tmp.replace(idx_dir / "samples.jsonl")
    total = sum(r["sample_size_bytes"] for r in rows)
    print(f"build ok: {len(rows)} samples, {total} bytes, {sum(r['value_count'] for r in rows)} values")


def cmd_verify(a):
    root = Path(a.data_root)
    dl = Path(a.download_dir)
    errors = []
    check_inventory_bytes((dl / "eels_dispersion_ev_per_channel.csv").read_bytes())
    pins = read_pins()
    idx_path = root / "index" / DATASET_ID / "samples.jsonl"
    rows = [json.loads(l) for l in idx_path.read_text().splitlines() if l.strip()]
    if len(rows) != len(pins):
        die(f"index has {len(rows)} rows, expected {len(pins)}")
    on_disk = sorted(p.name for p in (root / "samples" / DATASET_ID / SERIES_ID).iterdir())
    if on_disk != sorted(Path(sample_rel(p)).name for p in pins):
        die("sample directory content does not match the pins")
    sessions = set()
    for p, r in zip(pins, rows):
        rel = sample_rel(p)
        want = {"dataset_id": DATASET_ID, "series_id": SERIES_ID, "sample_path": rel, "numeric_kind": "float",
                "bit_width": 32, "float_format": "ieee754", "endianness": "little", "element_size_bytes": 4,
                "source_key": p["key"]}
        for k, v in want.items():
            if r.get(k) != v:
                errors.append(f"{p['key']}: index {k}={r.get(k)!r} != {v!r}")
        y, x = shape_yx(p["shape"])
        n = CHANNELS * y * x
        data = (root / rel).read_bytes()
        if len(data) != 4 * n or r["sample_size_bytes"] != len(data) or r["value_count"] != n:
            errors.append(f"{p['key']}: size {len(data)} / index {r['sample_size_bytes']},{r['value_count']} != {4 * n}")
            continue
        # independent re-derivation: locate the Data array again from the source DM4
        src = (dl / "dm4" / local_name(p)).read_bytes()
        _, root_tree = dm4.parse(dm4.BytesReader(src))
        cube = [im for im in dm4.images(root_tree) if len(im.dims) == 3]
        if len(cube) != 1 or cube[0].dims != [x, y, CHANNELS]:
            errors.append(f"{p['key']}: source cube not found")
            continue
        ref = src[cube[0].data_offset:cube[0].data_offset + cube[0].data_length]
        if ref != data:
            errors.append(f"{p['key']}: sample bytes differ from the source Data array")
        if sha256_bytes(data) != r["sha256"]:
            errors.append(f"{p['key']}: sha256 mismatch")
        try:
            st = payload_stats(data)
        except ValueError as exc:
            errors.append(f"{p['key']}: {exc}")
            continue
        if st["min"] != r["min"] or st["max"] != r["max"] or st["distinct_values"] != r["distinct_values"]:
            errors.append(f"{p['key']}: stats differ from index")
        # spectral sanity: the energy-averaged spectrum must vary along the energy axis
        plane = y * x
        vals = array.array("f")
        vals.frombytes(data)
        means = [math.fsum(vals[k * plane:(k + 1) * plane]) / plane for k in range(0, CHANNELS, 64)]
        if max(means) - min(means) <= 0:
            errors.append(f"{p['key']}: flat mean spectrum")
        sessions.add(p["session_id"])
    if len(sessions) < MIN_SESSIONS:
        errors.append(f"only {len(sessions)} sessions")
    shas = [r["sha256"] for r in rows]
    if len(set(shas)) != len(shas):
        errors.append("duplicate sample payloads")
    total = sum(r["sample_size_bytes"] for r in rows)
    values = sorted(r["value_count"] for r in rows)
    median = (values[(len(values) - 1) // 2] + values[len(values) // 2]) / 2
    if total > 1_000_000_000 or median < 1000:
        errors.append(f"size bounds violated: total={total} median={median}")
    man = tomllib.loads(Path(a.manifest).read_text())
    ser = [s for s in man["series"] if s["id"] == SERIES_ID]
    if len(ser) != 1:
        errors.append("manifest series missing")
    else:
        s = ser[0]
        if s["sample_count"] != len(rows) or s["total_size_bytes"] != total:
            errors.append(f"manifest sample_count/total_size_bytes {s['sample_count']}/{s['total_size_bytes']} "
                          f"!= realized {len(rows)}/{total}")
    if errors:
        for e in errors:
            print("ERROR:", e, file=sys.stderr)
        sys.exit(1)
    print(f"verify ok: {len(rows)} samples from {len(sessions)} sessions, {total} bytes, "
          f"{sum(values)} values, median {median:.0f} values/sample")


# ---------------------------------------------------------------- self-test

def _tag_data(name, info, value):
    nb = name.encode("latin-1")
    body = b"%%%%" + struct.pack(">Q", len(info)) + struct.pack(f">{len(info)}Q", *info) + value
    return b"\x15" + struct.pack(">H", len(nb)) + nb + struct.pack(">Q", len(body)) + body


def _group_body(tags):
    return b"\x00\x00" + struct.pack(">Q", len(tags)) + b"".join(tags)


def _tag_group(name, tags):
    nb = name.encode("latin-1")
    body = _group_body(tags)
    return b"\x14" + struct.pack(">H", len(nb)) + nb + struct.pack(">Q", len(body)) + body


def _text(name, s):
    return _tag_data(name, [20, 4, len(s)], struct.pack(f"<{len(s)}H", *map(ord, s)))


def _f32(name, v):
    return _tag_data(name, [6], struct.pack("<f", v))


def _u32(name, v):
    return _tag_data(name, [5], struct.pack("<I", v))


def _image(dims, data_type, depth, elem, payload, name=None, cal=None, tags=()):
    ent = []
    if cal is not None:
        ent.append(_tag_group("Calibrations", [_tag_group("Dimension", cal)]))
    ent.append(_tag_data("Data", [20, elem, len(payload) // depth], payload))
    ent.append(_u32("DataType", data_type))
    ent.append(_tag_group("Dimensions", [_u32("", d) for d in dims]))
    ent.append(_u32("PixelDepth", depth))
    parts = [_tag_group("ImageData", ent), _tag_group("ImageTags", list(tags))]
    if name is not None:
        parts.append(_text("Name", name))
    return _tag_group("", parts)


def _dm4(images):
    body = _group_body([_tag_group("ImageList", images), _u32("Zzz", 1)])
    return struct.pack(">IQI", 4, len(body), 1) + body + b"\0" * 8


def _synthetic(x=3, y=2, hq=True, lowloss=False, disp=0.25, name=TITLE, nan=False, constant=False, escale=0.25):
    vals = []
    for k in range(CHANNELS):
        for j in range(y):
            for i in range(x):
                vals.append(0.0 if constant else 1000.0 * math.exp(-k / 700) + (i + 3 * j + k % 7) - 0.2355)
    if nan:
        vals[17] = float("nan")
    payload = struct.pack(f"<{len(vals)}f", *vals)
    thumb = _image([4, 3], 23, 4, 5, bytes(range(48)))
    cal = [_tag_group("", [_f32("Origin", 0.0), _f32("Scale", 0.067), _text("Units", "µm")]),
           _tag_group("", [_f32("Origin", 0.0), _f32("Scale", 0.067), _text("Units", "µm")]),
           _tag_group("", [_f32("Origin", -40.0), _f32("Scale", escale), _text("Units", "eV")])]
    acq = [_tag_data("Is dual acquire low-loss", [8], bytes([lowloss]))]
    if hq is not None:
        acq.insert(0, _tag_group("HQ Dark Correction", [_tag_data("Applied", [8], bytes([hq])),
                                                        _tag_data("HQ dark correction", [20, 6, 4], b"\0" * 16)]))
    tags = [_tag_group("EELS", [_tag_group("Acquisition", acq)]),
            _tag_group("EELS Spectrometer", [_tag_data("Dispersion (eV/ch)", [7], struct.pack("<d", disp))]),
            _tag_group("Meta Data", [_text("Signal", "EELS")])]
    cube = _image([x, y, CHANNELS], 2, 4, 6, payload, name=name, cal=cal, tags=tags)
    return _dm4([thumb, cube]), payload


def cmd_selftest(a):
    buf, payload = _synthetic()
    got, info = validate_dm4(buf, f"{CHANNELS}x2x3")
    assert got == payload, "payload mismatch"
    assert info["shape"] == [CHANNELS, 2, 3] and info["energy_start_ev"] == 10.0, info
    assert info["min"] == f32(min(struct.unpack(f"<{len(payload) // 4}f", payload)))
    # energy is the slowest axis: element (k, j, i) sits at k*X*Y + j*X + i
    k, j, i = 5, 1, 2
    v = struct.unpack_from("<f", got, 4 * (k * 6 + j * 3 + i))[0]
    assert v == f32(1000.0 * math.exp(-k / 700) + (i + 3 * j + k % 7) - 0.2355)
    bad = [
        ("low-loss partner", dict(lowloss=True), f"{CHANNELS}x2x3"),
        ("no HQ dark", dict(hq=None), f"{CHANNELS}x2x3"),
        ("HQ dark not applied", dict(hq=False), f"{CHANNELS}x2x3"),
        ("dispersion", dict(disp=0.1), f"{CHANNELS}x2x3"),
        ("axis scale", dict(escale=0.1), f"{CHANNELS}x2x3"),
        ("title", dict(name="EELS Spectrum Image (low-loss)"), f"{CHANNELS}x2x3"),
        ("nan", dict(nan=True), f"{CHANNELS}x2x3"),
        ("constant", dict(constant=True), f"{CHANNELS}x2x3"),
        ("shape", dict(), f"{CHANNELS}x3x2"),
    ]
    for label, kw, shape in bad:
        b, _ = _synthetic(**kw)
        try:
            validate_dm4(b, shape)
        except (dm4.DM4Error, ValueError):
            continue
        raise AssertionError(f"selftest: {label} case was not rejected")
    for cut in (len(buf) - 3, len(buf) // 2):
        try:
            validate_dm4(buf[:cut], f"{CHANNELS}x2x3")
        except (dm4.DM4Error, ValueError, struct.error):
            continue
        raise AssertionError("truncated file accepted")
    # selection rule on a synthetic inventory
    hdr = ("si_event_asset_id,si_event_id,session_id,session_key,refined_session_id,refined_session_key,"
           "acquisition_date,refined_sample,source_file_id,signal_id,acquisition_timestamp,"
           "eels_dispersion_ev_per_channel,title,path,data_shape,data_dtype\n")
    lines = [
        "1,1,1,S1,,,,,10,1,2022-01-01T00:00:00,0.25,EELS Spectrum Image (high-loss),A/SI data (1)/x.dm4,2048x30x30,float32",
        "2,1,1,S1,,,,,11,1,2022-01-01T00:01:00,0.25,EELS Spectrum Image (high-loss),A/SI data (2)/x.dm4,2048x20x25,float32",
        "3,1,1,S1,,,,,12,1,2022-01-01T00:02:00,0.25,EELS Spectrum Image (low-loss),A/SI data (2)/y.dm4,2048x20x20,float32",
        "4,1,2,S2,,,,,13,1,2022-01-02T00:00:00,0.25,EELS Spectrum Image (high-loss),B/SI data (1)/x.dm4,2048x10x10,float32",
        "5,1,3,S3,,,,,14,1,2022-01-03T00:00:00,0.1,EELS Spectrum Image (high-loss),C/SI data (1)/x.dm4,2048x30x30,float32",
        "6,1,4,S4,,,,,15,1,2022-01-04T00:00:00,0.25,EELS Spectrum Image (high-loss),Jun data/SI/x.dm4,2048x30x30,float32",
        "7,1,5,S5,,,,,16,1,2022-01-05T00:00:00,0.25,EELS Spectrum Image (high-loss),E/SI/x.dm4,2048x50x50,float32",
    ]
    inv = (hdr + "\n".join(lines) + "\n").encode()
    assert [r["source_file_id"] for r in candidate_rows(inv)] == ["10", "11"]
    sel = select_rows(inv, {"10": True, "11": True})
    assert [r["source_file_id"] for r in sel] == ["11"], [r["source_file_id"] for r in sel]
    sel = select_rows(inv, {"10": True, "11": False})
    assert [r["source_file_id"] for r in sel] == ["10"], [r["source_file_id"] for r in sel]
    # tail heuristic agrees with the full parse on synthetic files
    for hq in (True, False, None):
        b, _ = _synthetic(hq=hq)
        assert tail_hq_dark(b[-65536:]) is (hq is True), hq
    print("selftest ok")


def main():
    ap = argparse.ArgumentParser()
    sp = ap.add_subparsers(dest="cmd", required=True)
    sp.add_parser("selftest")
    for name in ("select", "tree-urls", "candidates"):
        p = sp.add_parser(name)
        p.add_argument("inventory")
    p = sp.add_parser("probe-tails")
    p.add_argument("inventory")
    p.add_argument("tails_dir")
    p = sp.add_parser("make-pins")
    p.add_argument("inventory")
    p.add_argument("trees_dir")
    for name in ("check-license", "check-inventory"):
        p = sp.add_parser(name)
        p.add_argument("file")
    sp.add_parser("pins")
    for name in ("check-head", "check-file"):
        p = sp.add_parser(name)
        p.add_argument("file")
        p.add_argument("key")
    p = sp.add_parser("inventory")
    p.add_argument("--download-dir", required=True)
    for name in ("build", "verify"):
        p = sp.add_parser(name)
        p.add_argument("--download-dir", required=True)
        p.add_argument("--data-root", required=True)
        if name == "verify":
            p.add_argument("--manifest", required=True)
    a = ap.parse_args()
    {"selftest": cmd_selftest, "select": cmd_select, "tree-urls": cmd_tree_urls,
     "candidates": cmd_candidates, "probe-tails": cmd_probe_tails, "make-pins": cmd_make_pins,
     "check-license": cmd_check_license, "check-inventory": cmd_check_inventory, "pins": cmd_pins,
     "check-head": cmd_check_head, "check-file": cmd_check_file, "inventory": cmd_inventory,
     "build": cmd_build, "verify": cmd_verify}[a.cmd](a)


if __name__ == "__main__":
    main()
