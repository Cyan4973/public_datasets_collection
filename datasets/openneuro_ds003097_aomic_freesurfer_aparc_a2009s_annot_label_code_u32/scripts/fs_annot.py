#!/usr/bin/env python3
"""FreeSurfer ?h.aparc.a2009s.annot per-vertex label words -> little-endian uint32 samples.

Pure standard library. Subcommands:

  selftest         synthetic round-trip and rejection tests for both decoders
  check-downloads  semantic validation of downloaded objects (used by download.sh)
  build            emit one sample per hemisphere annotation file plus the index
  verify           independently re-derive every sample and the index

FreeSurfer .annot layout (all big-endian int32 unless noted):
  int32           vtxct (number of white-surface vertices)
  int32[2*vtxct]  (vno, label) pairs; vno must run 0..vtxct-1 in order
  colortable tail (new format):
    int32  tag = 1 (colortable present)
    int32  version = -2 (negative = new format)
    int32  max structure index
    int32  name length L, then L bytes of original table name (NUL-terminated)
    int32  number of entries
    per entry: int32 structure id, int32 name length, name bytes,
               int32 r, int32 g, int32 b, int32 t
The label word of a vertex is the packed colour r + g*256 + b*65536 of its
colortable entry (0 = 'Unknown', rgb 0,0,0). The emitted series is exactly
this stored label word, re-encoded as little-endian uint32. No remapping.

Two independent decoders: build uses array('i') + byteswap and a cursor-based
colortable reader; verify uses struct.unpack per field with explicit offsets
and re-encodes with struct.pack('<…I'). Every emitted label must be >= 0 and
be one of the packed codes of the file's own colortable; the colortable tail
must be byte-identical to the pinned Destrieux table (sha256 below).
"""

from __future__ import annotations

import argparse
from array import array
from collections import Counter
from dataclasses import dataclass
import hashlib
import json
from pathlib import Path
import shutil
import statistics
import struct
import sys

DATASET_ID = "openneuro_ds003097_aomic_freesurfer_aparc_a2009s_annot_label_code_u32"
SERIES_ID = "aomic_aparc_a2009s_annot_label_code_u32"
KEY_PREFIX = "ds003097/derivatives/freesurfer/"
BUILD_STAMP = b"freesurfer-Linux-centos6_x86_64-stable-pub-v6.0.1-f53a55a\n"
FREESURFER_BUILD = BUILD_STAMP.decode("ascii").strip()
CTAB_TAIL_BYTES = 3200
CTAB_TAIL_SHA256 = "d3082c86407ae74712ee466c5b7d9256320cc03b8ca80c0f920fe80e01f69e30"
CTAB_NAME = "Simple_surface_labels2008.txt"
CTAB_ENTRIES = 76
CTAB_MAX_STRUCT = 76
MIN_VERTICES = 50_000
MAX_VERTICES = 400_000
MIN_DISTINCT = 50          # table: Unknown + Medial_wall + 74 parcels; probes use 75 (Medial_wall unused)
MAX_MODAL_FRACTION = 0.25
MAX_ZERO_FRACTION = 0.20
EXPECTED_PARTICIPANTS = 200
EXPECTED_SAMPLES = 400
EXPECTED_VALUES = 56_920_347
EXPECTED_BYTES = 227_681_388
MIN_TOTAL_VALUES = 10_000
MIN_MEDIAN_VALUES = 1_000
MAX_PRIMARY_BYTES = 1_000_000_000
NATURAL_RECORD_KIND = "per-hemisphere FreeSurfer surface annotation file (one label word per white-surface vertex)"
SOURCE_FORMAT = "FreeSurfer .annot (big-endian int32 vertex/label pairs + embedded colortable)"
SOURCE_FIELD = "label/{lh,rh}.aparc.a2009s.annot per-vertex annotation label (packed colortable RGB r+g*256+b*65536)"
SAMPLE_FORMAT = "raw homogeneous little-endian uint32 per-vertex Destrieux annotation label word"
SAMPLE_GEOMETRY = "surface_mesh_vertex_label_field"


@dataclass(frozen=True)
class Selection:
    kind: str
    subject: str
    key: str
    size: int
    md5: str

    @property
    def local_rel(self) -> str:
        if not self.key.startswith(KEY_PREFIX):
            raise ValueError(f"unexpected key prefix: {self.key}")
        return self.key[len(KEY_PREFIX):]

    @property
    def hemisphere(self) -> str:
        return {"annot_lh": "lh", "annot_rh": "rh"}[self.kind]


@dataclass(frozen=True)
class Annot:
    nvertices: int
    payload_le: bytes
    minimum: int
    maximum: int
    distinct_count: int
    zero_count: int
    modal_count: int
    above_u16_count: int
    run_count: int
    ctab_name: str
    ctab_entries: int
    tail_sha256: str


def load_selection(path: Path) -> list[Selection]:
    rows = []
    lines = path.read_text(encoding="utf-8").splitlines()
    if not lines or lines[0] != "kind\tsubject\tkey\tbytes\tmd5":
        raise ValueError(f"{path}: unexpected header")
    for line in lines[1:]:
        if not line.strip():
            continue
        kind, subject, key, size, md5 = line.split("\t")
        if kind not in {"annot_lh", "annot_rh", "build_stamp"}:
            raise ValueError(f"{path}: unknown kind {kind}")
        rows.append(Selection(kind, subject, key, int(size), md5))
    return rows


def annot_rows(selection: list[Selection]) -> list[Selection]:
    rows = [row for row in selection if row.kind != "build_stamp"]
    rows.sort(key=lambda row: (row.subject, row.hemisphere))
    return rows


def check_stats(name: str, n: int, minimum: int, maximum: int, distinct: int,
                zero_count: int, modal_count: int) -> None:
    if minimum == maximum:
        raise ValueError(f"{name}: constant annotation")
    if distinct < MIN_DISTINCT:
        raise ValueError(f"{name}: only {distinct} distinct label codes (< {MIN_DISTINCT})")
    if modal_count > MAX_MODAL_FRACTION * n:
        raise ValueError(f"{name}: modal label share {modal_count / n:.4f} > {MAX_MODAL_FRACTION}")
    if zero_count > MAX_ZERO_FRACTION * n:
        raise ValueError(f"{name}: unknown(0) share {zero_count / n:.4f} > {MAX_ZERO_FRACTION}")


# --------------------------------------------------------------------------- build decoder

class _Cursor:
    def __init__(self, data: bytes, pos: int, name: str):
        self.data, self.pos, self.name = data, pos, name

    def i32(self) -> int:
        if self.pos + 4 > len(self.data):
            raise ValueError(f"{self.name}: truncated colortable")
        (v,) = struct.unpack_from(">i", self.data, self.pos)
        self.pos += 4
        return v

    def text(self) -> str:
        length = self.i32()
        if not 1 <= length <= 1024 or self.pos + length > len(self.data):
            raise ValueError(f"{self.name}: bad colortable string length {length}")
        raw = self.data[self.pos:self.pos + length]
        self.pos += length
        if raw[-1:] != b"\x00" or b"\x00" in raw[:-1]:
            raise ValueError(f"{self.name}: colortable string not NUL-terminated")
        return raw[:-1].decode("ascii")


def parse_ctab_build(data: bytes, pos: int, name: str) -> tuple[str, int, set[int]]:
    cur = _Cursor(data, pos, name)
    if cur.i32() != 1:
        raise ValueError(f"{name}: colortable tag != 1")
    version = cur.i32()
    if version != -2:
        raise ValueError(f"{name}: colortable version {version} != -2 (new format)")
    max_struct = cur.i32()
    table_name = cur.text()
    entries = cur.i32()
    if not 1 <= entries <= max_struct:
        raise ValueError(f"{name}: colortable entries {entries} vs max {max_struct}")
    codes: set[int] = set()
    ids: set[int] = set()
    for _ in range(entries):
        sid = cur.i32()
        cur.text()
        r, g, b, t = cur.i32(), cur.i32(), cur.i32(), cur.i32()
        if not (0 <= sid < max_struct) or sid in ids:
            raise ValueError(f"{name}: bad/duplicate structure id {sid}")
        if not all(0 <= c <= 255 for c in (r, g, b)) or t != 0:
            raise ValueError(f"{name}: bad colour entry {sid}: {(r, g, b, t)}")
        code = r + g * 256 + b * 65536
        if code in codes:
            raise ValueError(f"{name}: duplicate packed colour {code}")
        ids.add(sid)
        codes.add(code)
    if cur.pos != len(data):
        raise ValueError(f"{name}: {len(data) - cur.pos} trailing bytes after colortable")
    return table_name, entries, codes


def decode_build(data: bytes, name: str, tail_sha256: str = CTAB_TAIL_SHA256,
                 table_name: str = CTAB_NAME, table_entries: int = CTAB_ENTRIES) -> Annot:
    if len(data) < 4:
        raise ValueError(f"{name}: shorter than the vtxct header")
    (n,) = struct.unpack_from(">i", data, 0)
    if not MIN_VERTICES <= n <= MAX_VERTICES:
        raise ValueError(f"{name}: implausible vtxct {n}")
    body_end = 4 + 8 * n
    if body_end >= len(data):
        raise ValueError(f"{name}: vtxct*8+4 = {body_end} exceeds file size {len(data)}")
    got_name, got_entries, codes = parse_ctab_build(data, body_end, name)
    if got_name != table_name or got_entries != table_entries:
        raise ValueError(f"{name}: colortable {got_name!r}/{got_entries} != {table_name!r}/{table_entries}")
    tail_digest = hashlib.sha256(data[body_end:]).hexdigest()
    if tail_digest != tail_sha256:
        raise ValueError(f"{name}: colortable tail sha256 {tail_digest} != pinned {tail_sha256}")
    pairs = array("i")
    if pairs.itemsize != 4:
        raise RuntimeError("platform int is not 4 bytes")
    pairs.frombytes(data[4:body_end])
    if sys.byteorder == "little":
        pairs.byteswap()
    if pairs[0::2] != array("i", range(n)):
        raise ValueError(f"{name}: vertex indices are not 0..{n - 1} in order")
    labels = pairs[1::2]
    minimum = min(labels)
    if minimum < 0:
        raise ValueError(f"{name}: negative label word {minimum}")
    counts = Counter(labels)
    unknown = set(counts) - codes
    if unknown:
        raise ValueError(f"{name}: {len(unknown)} label words not in own colortable, e.g. {sorted(unknown)[:5]}")
    maximum = max(labels)
    runs = 1 + sum(1 for i in range(1, n) if labels[i] != labels[i - 1])
    modal = counts.most_common(1)[0][1]
    check_stats(name, n, minimum, maximum, len(counts), counts.get(0, 0), modal)
    above = sum(c for code, c in counts.items() if code > 0xFFFF)
    out = array("I", labels.tobytes())
    if sys.byteorder != "little":
        out.byteswap()
    return Annot(n, out.tobytes(), minimum, maximum, len(counts), counts.get(0, 0), modal,
                 above, runs, got_name, got_entries, tail_digest)


# --------------------------------------------------------------------------- verify decoder

def decode_verify(data: bytes, name: str, tail_sha256: str = CTAB_TAIL_SHA256,
                  table_name: str = CTAB_NAME, table_entries: int = CTAB_ENTRIES) -> Annot:
    n = struct.unpack(">i", data[0:4])[0]
    if n < MIN_VERTICES or n > MAX_VERTICES or 4 + 8 * n >= len(data):
        raise ValueError(f"{name}: bad vtxct {n} for size {len(data)}")
    flat = struct.unpack(f">{2 * n}i", data[4:4 + 8 * n])
    for i in range(n):
        if flat[2 * i] != i:
            raise ValueError(f"{name}: vno[{i}] = {flat[2 * i]}")
    labels = flat[1::2]
    off = 4 + 8 * n
    tail = data[off:]
    if hashlib.sha256(tail).hexdigest() != tail_sha256:
        raise ValueError(f"{name}: colortable tail differs from pinned table")
    tag, version, max_struct, name_len = struct.unpack(">4i", data[off:off + 16])
    off += 16
    if tag != 1 or version != -2:
        raise ValueError(f"{name}: colortable tag/version {tag}/{version}")
    raw_name = data[off:off + name_len]
    off += name_len
    entries = struct.unpack(">i", data[off:off + 4])[0]
    off += 4
    if raw_name.rstrip(b"\x00").decode("ascii") != table_name or entries != table_entries:
        raise ValueError(f"{name}: colortable identity mismatch")
    codes = []
    for _ in range(entries):
        _sid, elen = struct.unpack(">2i", data[off:off + 8])
        off += 8 + elen
        r, g, b, t = struct.unpack(">4i", data[off:off + 16])
        off += 16
        codes.append((b << 16) | (g << 8) | r)
    if off != len(data):
        raise ValueError(f"{name}: colortable length mismatch")
    code_set = frozenset(codes)
    if len(code_set) != entries:
        raise ValueError(f"{name}: duplicate colortable colours")
    if any(v < 0 for v in labels):
        raise ValueError(f"{name}: negative label word")
    distinct = set(labels)
    if not distinct <= code_set:
        raise ValueError(f"{name}: label word outside own colortable")
    zero = labels.count(0)
    modal = max(labels.count(c) for c in distinct)
    minimum, maximum = min(labels), max(labels)
    check_stats(name, n, minimum, maximum, len(distinct), zero, modal)
    above = sum(1 for v in labels if v >= 65536)
    runs = 1 + sum(1 for a, b in zip(labels, labels[1:]) if a != b)
    return Annot(n, struct.pack(f"<{n}I", *labels), minimum, maximum, len(distinct), zero, modal,
                 above, runs, table_name, entries, hashlib.sha256(tail).hexdigest())


def check_stamp(path: Path) -> None:
    if path.read_bytes() != BUILD_STAMP:
        raise ValueError(f"{path}: build stamp is not {FREESURFER_BUILD}")


def check_object(path: Path, row: Selection) -> bytes:
    data = path.read_bytes()
    if len(data) != row.size:
        raise ValueError(f"{path}: size {len(data)} != pinned {row.size}")
    digest = hashlib.md5(data).hexdigest()
    if digest != row.md5:
        raise ValueError(f"{path}: md5 {digest} != pinned {row.md5}")
    return data


# --------------------------------------------------------------------------- selftest

def synth_ctab(entries: list[tuple[int, str, int, int, int]], tag: int = 1, version: int = -2,
               table: str = "synthetic_table.txt") -> bytes:
    def s(text: str) -> bytes:
        raw = text.encode("ascii") + b"\x00"
        return struct.pack(">i", len(raw)) + raw
    out = struct.pack(">3i", tag, version, len(entries)) + s(table) + struct.pack(">i", len(entries))
    for sid, nm, r, g, b in entries:
        out += struct.pack(">i", sid) + s(nm) + struct.pack(">4i", r, g, b, 0)
    return out


def synth_annot(labels: list[int], ctab: bytes, vnos: list[int] | None = None) -> bytes:
    n = len(labels)
    vnos = list(range(n)) if vnos is None else vnos
    flat = [x for pair in zip(vnos, labels) for x in pair]
    return struct.pack(">i", n) + struct.pack(f">{2 * n}i", *flat) + ctab


def selftest() -> None:
    entries = [(0, "Unknown", 0, 0, 0)]
    for i in range(1, 61):
        entries.append((i, f"parcel_{i}", (i * 37) % 256, (i * 91) % 256, (i * 53 + 7) % 256))
    ctab = synth_ctab(entries)
    codes = [r + g * 256 + b * 65536 for _, _, r, g, b in entries]
    n = MIN_VERTICES + 123
    labels = [codes[(i // 4 * 7919) % len(codes)] for i in range(n)]
    sha = hashlib.sha256(ctab).hexdigest()
    kw = {"tail_sha256": sha, "table_name": "synthetic_table.txt", "table_entries": len(entries)}
    good = synth_annot(labels, ctab)
    expected = struct.pack(f"<{n}I", *labels)
    for decoder in (decode_build, decode_verify):
        got = decoder(good, "synthetic", **kw)
        assert got.payload_le == expected, decoder.__name__
        assert got.nvertices == n
        assert got.minimum == min(labels) and got.maximum == max(labels)
        assert got.distinct_count == len(set(labels))
        assert got.zero_count == labels.count(0)
        assert got.above_u16_count == sum(1 for v in labels if v > 0xFFFF)
        assert got.run_count == 1 + sum(1 for a, b in zip(labels, labels[1:]) if a != b)
    # byte-level check: rgb (0x12,0x34,0x56) -> word 0x563412 -> LE bytes 12 34 56 00
    e2 = entries[:-1] + [(60, "probe", 0x12, 0x34, 0x56)]
    c2 = synth_ctab(e2)
    l2 = list(labels)
    l2 = [0x563412 if v == codes[60] else v for v in l2]
    l2[5] = 0x563412
    kw2 = dict(kw, tail_sha256=hashlib.sha256(c2).hexdigest())
    got = decode_build(synth_annot(l2, c2), "synthetic", **kw2)
    assert got.payload_le[20:24] == b"\x12\x34\x56\x00"
    assert decode_verify(synth_annot(l2, c2), "synthetic", **kw2).payload_le == got.payload_le

    bad_vno = list(range(n))
    bad_vno[100], bad_vno[101] = 101, 100
    neg = list(labels)
    neg[7] = -1
    foreign = list(labels)
    foreign[9] = 0x00ABCDEF
    bad_cases = {
        "vno_order": (synth_annot(labels, ctab, bad_vno), kw),
        "negative_label": (synth_annot(neg, ctab), kw),
        "label_not_in_ctab": (synth_annot(foreign, ctab), kw),
        "truncated": (good[:-4], kw),
        "trailing": (good + b"\x00\x00\x00\x00", kw),
        "vtxct_overflow": (struct.pack(">i", n + 1000) + good[4:], kw),
        "no_ctab": (good[:4 + 8 * n], kw),
        "tag0": (synth_annot(labels, synth_ctab(entries, tag=0)), kw),
        "old_version": (synth_annot(labels, synth_ctab(entries, version=3)), kw),
        "wrong_tail_hash": (good, dict(kw, tail_sha256=CTAB_TAIL_SHA256)),
        "wrong_table_name": (good, dict(kw, table_name=CTAB_NAME)),
        "constant": (synth_annot([codes[5]] * n, ctab), kw),
        "few_codes": (synth_annot([codes[i % 10] for i in range(n)], ctab), kw),
        "mostly_unknown": (synth_annot([0] * (n // 2) + labels[n // 2:], ctab), kw),
        "too_small": (synth_annot(labels[:1000], ctab), kw),
    }
    for label, (blob, kwargs) in bad_cases.items():
        for decoder in (decode_build, decode_verify):
            try:
                decoder(blob, label, **kwargs)
            except (ValueError, struct.error, UnicodeDecodeError):
                continue
            raise AssertionError(f"{decoder.__name__} accepted bad case {label}")
    print(f"selftest ok: synthetic n={n}, {len(bad_cases)} rejection cases x 2 decoders")


# --------------------------------------------------------------------------- commands

def check_downloads(selection_path: Path, download_dir: Path) -> None:
    selection = load_selection(selection_path)
    stamps = 0
    annots = 0
    for row in selection:
        path = download_dir / "freesurfer" / row.local_rel
        data = check_object(path, row)
        if row.kind == "build_stamp":
            check_stamp(path)
            stamps += 1
        else:
            decode_build(data, str(path))
            annots += 1
    print(f"download_semantic_check=ok annot_files={annots} build_stamps={stamps}")


def sample_name(row: Selection, nvertices: int) -> str:
    return f"{row.subject}_{row.hemisphere}_aparc_a2009s_n{nvertices}.bin"


def index_row(row: Selection, ann: Annot, sample_rel: str) -> dict:
    return {
        "dataset_id": DATASET_ID,
        "series_id": SERIES_ID,
        "role": "primary",
        "sample_path": sample_rel,
        "numeric_kind": "uint",
        "bit_width": 32,
        "endianness": "little",
        "element_size_bytes": 4,
        "sample_size_bytes": len(ann.payload_le),
        "value_count": ann.nvertices,
        "sample_format": SAMPLE_FORMAT,
        "sample_geometry": SAMPLE_GEOMETRY,
        "sample_rank": 1,
        "sample_shape": [ann.nvertices],
        "sample_axes": ["surface_vertex"],
        "natural_record_kind": NATURAL_RECORD_KIND,
        "source_sample": row.key,
        "source_md5": row.md5,
        "source_bytes": row.size,
        "source_format": SOURCE_FORMAT,
        "source_field": SOURCE_FIELD,
        "source_endianness": "big",
        "colortable_name": ann.ctab_name,
        "colortable_entries": ann.ctab_entries,
        "colortable_tail_sha256": ann.tail_sha256,
        "participant": row.subject,
        "hemisphere": row.hemisphere,
        "freesurfer_build": FREESURFER_BUILD,
        "min": ann.minimum,
        "max": ann.maximum,
        "distinct_count": ann.distinct_count,
        "zero_count": ann.zero_count,
        "modal_count": ann.modal_count,
        "above_u16_count": ann.above_u16_count,
        "run_count": ann.run_count,
    }


def check_floors(counts: list[int], total_bytes: int) -> float:
    median_values = statistics.median(counts)
    if sum(counts) < MIN_TOTAL_VALUES or median_values < MIN_MEDIAN_VALUES:
        raise ValueError("acceptance floor failed")
    if total_bytes > MAX_PRIMARY_BYTES:
        raise ValueError(f"primary output exceeds cap: {total_bytes}")
    if len(counts) != EXPECTED_SAMPLES or sum(counts) != EXPECTED_VALUES or total_bytes != EXPECTED_BYTES:
        raise ValueError(
            f"realized scope mismatch samples={len(counts)} values={sum(counts)} bytes={total_bytes} "
            f"expected {EXPECTED_SAMPLES}/{EXPECTED_VALUES}/{EXPECTED_BYTES}"
        )
    return median_values


def build(selection_path: Path, download_dir: Path, data_root: Path, samples_dir: Path,
          index_path: Path, stats_path: Path) -> None:
    selection = load_selection(selection_path)
    subjects = sorted({row.subject for row in selection})
    if len(subjects) != EXPECTED_PARTICIPANTS:
        raise ValueError(f"expected {EXPECTED_PARTICIPANTS} participants, found {len(subjects)}")
    stamps = {row.subject for row in selection if row.kind == "build_stamp"}
    if stamps != set(subjects):
        raise ValueError("every selected participant needs a pinned build stamp")
    for subject in subjects:
        kinds = sorted(row.kind for row in selection if row.subject == subject)
        if kinds != ["annot_lh", "annot_rh", "build_stamp"]:
            raise ValueError(f"{subject}: selection rows {kinds} (need both hemispheres + stamp)")
    for row in selection:
        if row.kind == "build_stamp":
            path = download_dir / "freesurfer" / row.local_rel
            check_object(path, row)
            check_stamp(path)

    if samples_dir.exists():
        shutil.rmtree(samples_dir)
    output_dir = samples_dir / SERIES_ID
    output_dir.mkdir(parents=True)
    index_path.parent.mkdir(parents=True, exist_ok=True)
    stats_path.parent.mkdir(parents=True, exist_ok=True)

    rows = []
    global_codes: Counter = Counter()
    for row in annot_rows(selection):
        path = download_dir / "freesurfer" / row.local_rel
        data = check_object(path, row)
        ann = decode_build(data, str(path))
        output = output_dir / sample_name(row, ann.nvertices)
        output.write_bytes(ann.payload_le)
        rows.append(index_row(row, ann, output.relative_to(data_root).as_posix()))
        stored = array("I", ann.payload_le)
        if sys.byteorder != "little":
            stored.byteswap()
        global_codes.update(stored)

    counts = [r["value_count"] for r in rows]
    total_bytes = sum(r["sample_size_bytes"] for r in rows)
    median_values = check_floors(counts, total_bytes)
    with index_path.open("w", encoding="utf-8") as handle:
        for r in rows:
            handle.write(json.dumps(r, sort_keys=True) + "\n")
    total = sum(counts)
    stats = {
        "dataset_id": DATASET_ID,
        "participants": len(subjects),
        "sample_count": len(rows),
        "primary_values": total,
        "primary_bytes": total_bytes,
        "median_value_count": median_values,
        "min_value_count": min(counts),
        "max_value_count": max(counts),
        "global_min": min(r["min"] for r in rows),
        "global_max": max(r["max"] for r in rows),
        "global_distinct_codes": len(global_codes),
        "per_file_distinct_min": min(r["distinct_count"] for r in rows),
        "per_file_distinct_max": max(r["distinct_count"] for r in rows),
        "zero_fraction": sum(r["zero_count"] for r in rows) / total,
        "above_u16_fraction": sum(r["above_u16_count"] for r in rows) / total,
        "max_modal_fraction": max(r["modal_count"] / r["value_count"] for r in rows),
        "mean_run_length": total / sum(r["run_count"] for r in rows),
        "colortable_name": CTAB_NAME,
        "colortable_tail_sha256": CTAB_TAIL_SHA256,
        "freesurfer_build": FREESURFER_BUILD,
    }
    stats_path.write_text(json.dumps(stats, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(json.dumps(stats, indent=2, sort_keys=True))


def verify(selection_path: Path, download_dir: Path, data_root: Path, index_path: Path) -> None:
    selection = load_selection(selection_path)
    expected = annot_rows(selection)
    index = [json.loads(line) for line in index_path.read_text(encoding="utf-8").splitlines() if line.strip()]
    if [r.get("source_sample") for r in index] != [row.key for row in expected]:
        raise ValueError("index source set/order differs from pinned selection")
    for row in selection:
        if row.kind == "build_stamp":
            path = download_dir / "freesurfer" / row.local_rel
            if path.read_bytes() != BUILD_STAMP or hashlib.md5(path.read_bytes()).hexdigest() != row.md5:
                raise ValueError(f"{path}: build stamp mismatch")
    counts = []
    total_bytes = 0
    seen_hashes = set()
    sample_files = set()
    for r, row in zip(index, expected, strict=True):
        if r.get("dataset_id") != DATASET_ID or r.get("series_id") != SERIES_ID or r.get("role") != "primary":
            raise ValueError("index identity mismatch")
        if (r.get("numeric_kind"), r.get("bit_width"), r.get("endianness"), r.get("element_size_bytes")) != ("uint", 32, "little", 4):
            raise ValueError("index dtype mismatch")
        if r.get("participant") != row.subject or r.get("hemisphere") != row.hemisphere:
            raise ValueError(f"{row.key}: participant/hemisphere mismatch")
        source = (download_dir / "freesurfer" / row.local_rel).read_bytes()
        if len(source) != row.size or hashlib.md5(source).hexdigest() != row.md5:
            raise ValueError(f"{row.key}: source size/md5 mismatch")
        ann = decode_verify(source, row.key)
        sample_path = data_root / r["sample_path"]
        actual = sample_path.read_bytes()
        if actual != ann.payload_le:
            raise ValueError(f"{sample_path}: sample bytes differ from independently decoded source")
        # statistics recomputed from the STORED little-endian uint32 sample
        stored = struct.unpack(f"<{len(actual) // 4}I", actual)
        if len(stored) != ann.nvertices or r["value_count"] != ann.nvertices:
            raise ValueError(f"{sample_path}: value-count mismatch")
        if r["sample_size_bytes"] != len(actual) or r["sample_shape"] != [ann.nvertices]:
            raise ValueError(f"{sample_path}: size/shape mismatch")
        if r["min"] != min(stored) or r["max"] != max(stored):
            raise ValueError(f"{sample_path}: min/max mismatch")
        hist = Counter(stored)
        if r["distinct_count"] != len(hist) or r["zero_count"] != hist.get(0, 0):
            raise ValueError(f"{sample_path}: distinct/zero count mismatch")
        if r["modal_count"] != max(hist.values()):
            raise ValueError(f"{sample_path}: modal count mismatch")
        if r["above_u16_count"] != sum(c for v, c in hist.items() if v > 0xFFFF):
            raise ValueError(f"{sample_path}: above-u16 count mismatch")
        if r["run_count"] != ann.run_count:
            raise ValueError(f"{sample_path}: run count mismatch")
        if r["colortable_tail_sha256"] != CTAB_TAIL_SHA256 or r["colortable_name"] != CTAB_NAME:
            raise ValueError(f"{sample_path}: colortable identity mismatch")
        digest = hashlib.sha256(actual).hexdigest()
        if digest in seen_hashes:
            raise ValueError(f"{sample_path}: duplicate sample payload")
        seen_hashes.add(digest)
        sample_files.add(sample_path.resolve())
        counts.append(len(stored))
        total_bytes += len(actual)
    on_disk = {p.resolve() for p in (data_root / "samples" / DATASET_ID).rglob("*") if p.is_file()}
    if on_disk != sample_files:
        raise ValueError(f"sample directory has {len(on_disk)} files but index lists {len(sample_files)}")
    median_values = check_floors(counts, total_bytes)
    print(
        f"verified dataset={DATASET_ID} samples={len(counts)} participants={len({r['participant'] for r in index})} "
        f"total_values={sum(counts)} total_bytes={total_bytes} median={median_values}"
    )


def main() -> None:
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("selftest")
    p = sub.add_parser("check-downloads")
    p.add_argument("--selection", required=True, type=Path)
    p.add_argument("--download-dir", required=True, type=Path)
    p = sub.add_parser("build")
    p.add_argument("--selection", required=True, type=Path)
    p.add_argument("--download-dir", required=True, type=Path)
    p.add_argument("--data-root", required=True, type=Path)
    p.add_argument("--samples-dir", required=True, type=Path)
    p.add_argument("--index", required=True, type=Path)
    p.add_argument("--stats", required=True, type=Path)
    p = sub.add_parser("verify")
    p.add_argument("--selection", required=True, type=Path)
    p.add_argument("--download-dir", required=True, type=Path)
    p.add_argument("--data-root", required=True, type=Path)
    p.add_argument("--index", required=True, type=Path)
    args = parser.parse_args()
    if args.command == "selftest":
        selftest()
    elif args.command == "check-downloads":
        check_downloads(args.selection, args.download_dir)
    elif args.command == "build":
        selftest()
        build(args.selection, args.download_dir, args.data_root, args.samples_dir, args.index, args.stats)
    else:
        selftest()
        verify(args.selection, args.download_dir, args.data_root, args.index)


if __name__ == "__main__":
    main()
