#!/usr/bin/env python3
"""ATLAS low-level channel readout (CERN Open Data record 15009): per-event idx.

Commands (pure standard library):
  selftest      synthetic tar.gz round trip of both tar readers and the CSV checks
  check-meta    validate record.json and read_example.py (download.sh)
  check-prefix  validate the downloaded byte-range prefix of the tgz (download.sh)
  build         stream-inflate the prefix, hand-parse ustar/pax headers, emit one
                little-endian uint32 sample per complete event CSV member
  verify        independently re-derive every sample with tarfile + csv, compare
                sample bytes, index rows, ingest stats and the manifest
"""
from __future__ import annotations

import argparse
import array
import collections
import csv
import hashlib
import io
import json
import re
import shutil
import statistics
import sys
import tarfile
import tomllib
import zlib
from pathlib import Path

DATASET_ID = "cern_opendata_atlas_zee_lowlevel_channel_idx_u32"
SERIES_ID = "atlas_event_channel_idx_u32"
NATURAL_RECORD_KIND = "simulated_collision_event_channel_readout"
RECID = "15009"
DOI = "10.7483/OPENDATA.ATLAS.53PM.J6PS"
TGZ_NAME = "z2e2j_zz4e_csv_data.tgz"
TGZ_SIZE = 9574309832
TGZ_CHECKSUM = "adler32:012176e0"
EXAMPLE_NAME = "read_example.py"
EXAMPLE_SIZE = 1106
EXAMPLE_ADLER32 = 0x140444AD
PREFIX_BYTES = 750_000_000
PREFIX_HEAD_BYTES = 32_000_000
PREFIX_HEAD_SHA256 = "0f838f4df37be8fca9e14b4b082933b1009ae054d85d28017a71757cc08589a5"
PREFIX_NAME = "z2e2j_zz4e_csv_data.prefix_0_749999999.tgz"
MIN_EVENTS = 5000
COLUMNS = ["hwid", "idx", "x", "y", "z", "r", "eta", "phi", "raw", "pid", "n",
           "truth_eta", "truth_phi", "truth_pt", "trk_good", "trk_barcode", "trk_pt"]
# Publisher's subdetector cuts on hwid: Pixel<5e17<SCT<3e18<LAr<4.8e18<Tile.
SUBDETECTORS = ("pixel", "sct", "lar", "tile")
TRACKER_FIELDS = 17   # tracker rows carry the trk_good/trk_barcode/trk_pt columns
CALO_FIELDS = 14      # calorimeter rows stop after truth_pt
IDX_LIMIT = 1 << 31
CHUNK = 1 << 20
MEMBER_RE = re.compile(
    r"^(?P<dir>[A-Za-z0-9_]+)/(?P<uuid>[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})"
    r"_nevts1_evtid(?P<evtid>\d{8})_graphcnn_(?P<leptons>\d+)l_(?P<jets>\d+)j\.csv$"
)


def subdetector(hwid: int) -> int:
    if hwid < 500_000_000_000_000_000:
        return 0
    if hwid < 3_000_000_000_000_000_000:
        return 1
    if hwid < 4_800_000_000_000_000_000:
        return 2
    return 3


# --------------------------------------------------------------------------
# Hand-written streaming ustar/pax reader (build path)
# --------------------------------------------------------------------------

def _octal(field: bytes) -> int:
    if field and field[0] & 0x80:  # GNU base-256
        value = field[0] & 0x7F
        for byte in field[1:]:
            value = (value << 8) | byte
        return value
    text = field.split(b"\0", 1)[0].strip()
    return int(text, 8) if text else 0


def _check_header(header: bytes) -> None:
    stored = _octal(header[148:156])
    computed = sum(header[:148]) + 8 * 32 + sum(header[156:])
    if stored != computed:
        raise ValueError(f"tar header checksum mismatch stored={stored} computed={computed}")
    if header[257:263] not in (b"ustar\0", b"ustar "):
        raise ValueError(f"not a ustar header: {header[257:265]!r}")


def _pax_records(data: bytes) -> dict:
    out = {}
    pos = 0
    while pos < len(data):
        space = data.index(b" ", pos)
        length = int(data[pos:space])
        record = data[space + 1:pos + length]
        if not record.endswith(b"\n"):
            raise ValueError("malformed pax record")
        key, _, value = record[:-1].partition(b"=")
        out[key.decode("utf-8")] = value.decode("utf-8")
        pos += length
    return out


class TarStream:
    """Feed inflated bytes; yields ('file'|'dir'|'other', name, data|None) per member.

    A member is emitted as soon as its header and all `size` data bytes are
    present; block padding is skipped lazily. Whatever is left when the input
    ends is the truncated tail member, which is never emitted.
    """

    def __init__(self) -> None:
        self.buf = bytearray()
        self.pos = 0
        self.skip = 0
        self.pending_pax: dict = {}
        self.pending_longname: str | None = None
        self.ended = False
        self.headers_seen = 0
        self.pax_headers = 0
        self.global_headers = 0

    def feed(self, data: bytes):
        if self.ended:
            return
        self.buf += data
        while True:
            if self.skip:
                take = min(self.skip, len(self.buf) - self.pos)
                self.pos += take
                self.skip -= take
                if self.skip:
                    break
            avail = len(self.buf) - self.pos
            if avail < 512:
                break
            header = bytes(self.buf[self.pos:self.pos + 512])
            if header == b"\0" * 512:
                self.ended = True
                break
            _check_header(header)
            size = _octal(header[124:136])
            if avail < 512 + size:
                break  # member data not complete yet
            payload = bytes(self.buf[self.pos + 512:self.pos + 512 + size])
            self.pos += 512 + size
            self.skip = (-size) % 512
            self.headers_seen += 1
            typeflag = header[156:157]
            name = header[0:100].split(b"\0", 1)[0].decode("utf-8")
            prefix = header[345:500].split(b"\0", 1)[0].decode("utf-8")
            if prefix:
                name = prefix + "/" + name
            if self.pos > (16 << 20):
                del self.buf[:self.pos]
                self.pos = 0
            if typeflag == b"x":
                self.pax_headers += 1
                self.pending_pax = _pax_records(payload)
                if "size" in self.pending_pax:
                    raise ValueError("pax size override not supported")
                continue
            if typeflag == b"g":
                self.global_headers += 1
                continue
            if typeflag == b"L":
                self.pending_longname = payload.split(b"\0", 1)[0].decode("utf-8")
                continue
            if self.pending_longname is not None:
                name = self.pending_longname
            name = self.pending_pax.get("path", name)
            self.pending_pax = {}
            self.pending_longname = None
            if typeflag in (b"0", b"\0", b"7"):
                yield ("file", name, payload)
            elif typeflag == b"5":
                yield ("dir", name, None)
            else:
                yield ("other", name, None)

    def pending_member(self) -> str | None:
        """Name of the member whose header is present but whose data is truncated."""
        if self.ended or self.skip or len(self.buf) - self.pos < 512:
            return None
        header = bytes(self.buf[self.pos:self.pos + 512])
        if header == b"\0" * 512:
            return None
        name = header[0:100].split(b"\0", 1)[0].decode("utf-8", "replace")
        return self.pending_pax.get("path", name)


def iter_prefix_members(path: Path, stats: dict | None = None):
    """Yield complete tar members from the gzip byte prefix, in stored order."""
    inflater = zlib.decompressobj(wbits=31)
    tar = TarStream()
    inflated = 0
    with path.open("rb") as handle:
        while True:
            chunk = handle.read(CHUNK)
            if not chunk:
                break
            out = inflater.decompress(chunk)
            inflated += len(out)
            yield from tar.feed(out)
            if tar.ended:
                break
        out = inflater.flush()
        inflated += len(out)
        yield from tar.feed(out)
    # Whatever remains in the buffer is the truncated tail member (dropped).
    if stats is not None:
        stats["inflated_bytes"] = inflated
        stats["tar_headers_parsed"] = tar.headers_seen
        stats["pax_extended_headers"] = tar.pax_headers
        stats["pax_global_headers"] = tar.global_headers
        stats["truncated_tail_member"] = tar.pending_member()
        stats["archive_end_reached"] = tar.ended


# --------------------------------------------------------------------------
# Event CSV decoding (build path: str.split)
# --------------------------------------------------------------------------

def decode_event_split(name: str, payload: bytes, ranges: list | None = None):
    text = payload.decode("ascii")
    lines = text.split("\n")
    if lines and lines[-1] == "":
        lines.pop()
    values = array.array("I")
    counts = [0, 0, 0, 0]
    prev = -1
    for number, line in enumerate(lines):
        tabs = line.count("\t")
        if tabs not in (TRACKER_FIELDS - 1, CALO_FIELDS - 1):
            raise ValueError(f"{name}: row {number} has {tabs + 1} fields")
        hwid_text, idx_text, _ = line.split("\t", 2)
        hwid = int(hwid_text)
        idx = int(idx_text)
        if hwid < 0:
            raise ValueError(f"{name}: row {number} negative hwid")
        det = subdetector(hwid)
        if (det < 2) != (tabs == TRACKER_FIELDS - 1):
            raise ValueError(f"{name}: row {number} field count {tabs + 1} inconsistent with {SUBDETECTORS[det]} hwid")
        if not 0 <= idx < IDX_LIMIT:
            raise ValueError(f"{name}: row {number} idx {idx} out of range")
        if idx <= prev:
            raise ValueError(f"{name}: row {number} idx {idx} not strictly ascending after {prev}")
        prev = idx
        counts[det] += 1
        values.append(idx)
        if ranges is not None:
            update_range(ranges, det, idx)
    return values, counts


def decode_event_csv(name: str, payload: bytes, ranges: list | None = None):
    """Independent decoder (verify path): csv module, explicit column map."""
    reader = csv.reader(io.StringIO(payload.decode("ascii"), newline=""), delimiter="\t")
    values = []
    counts = [0, 0, 0, 0]
    for number, row in enumerate(reader):
        if len(row) not in (TRACKER_FIELDS, CALO_FIELDS):
            raise ValueError(f"{name}: row {number} has {len(row)} fields")
        record = dict(zip(COLUMNS, row))
        hwid = int(record["hwid"])
        idx = int(record["idx"])
        det = subdetector(hwid)
        if hwid < 0 or (det < 2) != (len(row) == TRACKER_FIELDS):
            raise ValueError(f"{name}: row {number} bad hwid/field-count pairing")
        if not 0 <= idx < IDX_LIMIT or (values and idx <= values[-1]):
            raise ValueError(f"{name}: row {number} idx {idx} out of range or not ascending")
        counts[det] += 1
        values.append(idx)
        if ranges is not None:
            update_range(ranges, det, idx)
    return array.array("I", values), counts


def update_range(ranges: list, det: int, idx: int) -> None:
    """Per-subdetector [min, max] of idx over all kept events (ingest stat)."""
    cur = ranges[det]
    if cur is None:
        ranges[det] = [idx, idx]
    elif idx < cur[0]:
        cur[0] = idx
    elif idx > cur[1]:
        cur[1] = idx


def to_le_bytes(values: array.array) -> bytes:
    if values.itemsize != 4:
        raise SystemExit("array('I') is not 32-bit on this platform")
    out = array.array("I", values)
    if sys.byteorder != "little":
        out.byteswap()
    return out.tobytes()


def sample_name(order: int, match: re.Match) -> str:
    return f"ev{order:05d}_{match['dir']}_{match['uuid']}_evtid{match['evtid']}.bin"


def index_row(order: int, member: str, match: re.Match, rel_path: str, values, counts, digest: str) -> dict:
    n = len(values)
    return {
        "dataset_id": DATASET_ID, "series_id": SERIES_ID, "role": "primary", "sample_path": rel_path,
        "numeric_kind": "uint", "bit_width": 32, "endianness": "little", "element_size_bytes": 4,
        "sample_size_bytes": 4 * n, "value_count": n, "sample_rank": 1, "sample_axes": ["fired_channel_in_idx_order"],
        "natural_record_kind": NATURAL_RECORD_KIND, "source_resource": "tgz_prefix", "source_member": member,
        "tar_order": order, "source_dir": match["dir"], "source_evtid": int(match["evtid"]),
        "filename_lepton_tag": int(match["leptons"]), "filename_jet_tag": int(match["jets"]),
        "rows_pixel": counts[0], "rows_sct": counts[1], "rows_lar": counts[2], "rows_tile": counts[3],
        "minimum": min(values), "maximum": max(values), "sha256": digest,
    }


def summarize(rows: list[dict], deltas: collections.Counter, extra: dict, ranges: list) -> dict:
    counts = [r["value_count"] for r in rows]
    digests = collections.Counter(r["sha256"] for r in rows)
    agg = hashlib.sha256()
    for r in rows:
        agg.update(r["sha256"].encode())
    stats = dict(extra)
    stats.update({
        "dataset_id": DATASET_ID, "series_id": SERIES_ID,
        "sample_count": len(rows), "value_count": sum(counts), "total_size_bytes": 4 * sum(counts),
        "values_per_event_min": min(counts), "values_per_event_median": statistics.median(counts),
        "values_per_event_max": max(counts), "events_below_1000_values": sum(c < 1000 for c in counts),
        "idx_min": min(r["minimum"] for r in rows), "idx_max": max(r["maximum"] for r in rows),
        "idx_range_by_subdetector": {name: ranges[i] for i, name in enumerate(SUBDETECTORS)},
        "rows_by_subdetector": {name: sum(r[f"rows_{name}"] for r in rows) for name in SUBDETECTORS},
        "events_by_source_dir": dict(sorted(collections.Counter(r["source_dir"] for r in rows).items())),
        "events_by_filename_tag": dict(sorted(collections.Counter(
            f"{r['filename_lepton_tag']}l_{r['filename_jet_tag']}j" for r in rows).items())),
        "log2_delta_histogram": {str(k): deltas[k] for k in sorted(deltas)},
        "duplicate_payloads": sum(v - 1 for v in digests.values() if v > 1),
        "aggregate_sha256": agg.hexdigest(),
    })
    return stats


def degenerate_checks(stats: dict) -> None:
    if stats["sample_count"] < MIN_EVENTS:
        raise SystemExit(f"only {stats['sample_count']} events (< {MIN_EVENTS}); prefix wrong?")
    if stats["idx_max"] < 100_000_000:
        raise SystemExit(f"idx max {stats['idx_max']} too small; high bytes unused?")
    if stats["values_per_event_median"] < 1000:
        raise SystemExit("median event below 1000 values")
    if stats["duplicate_payloads"] > stats["sample_count"] // 100:
        raise SystemExit(f"too many duplicate events: {stats['duplicate_payloads']}")
    if stats["values_per_event_min"] < 2:
        raise SystemExit("event with fewer than 2 values")
    if any(stats["rows_by_subdetector"][n] == 0 for n in SUBDETECTORS):
        raise SystemExit("a subdetector has no rows at all")


def accumulate_deltas(values, deltas: collections.Counter) -> None:
    prev = None
    for v in values:
        if prev is not None:
            deltas[(v - prev).bit_length() - 1] += 1
        prev = v


# --------------------------------------------------------------------------
# Commands
# --------------------------------------------------------------------------

def command_check_meta(args) -> None:
    meta = json.loads(Path(args.record).read_text(encoding="utf-8"))["metadata"]
    if str(meta["recid"]) != RECID or meta["doi"] != DOI:
        raise SystemExit("record identity mismatch")
    if meta["type"]["primary"] != "Dataset":
        raise SystemExit("record type mismatch")
    files = {f["key"]: f for f in meta.get("files", meta.get("_files", []))}
    tgz = files.get(TGZ_NAME)
    if not tgz or int(tgz["size"]) != TGZ_SIZE or tgz["checksum"] != TGZ_CHECKSUM:
        raise SystemExit(f"tgz entry mismatch: {tgz}")
    ex = files.get(EXAMPLE_NAME)
    if not ex or int(ex["size"]) != EXAMPLE_SIZE:
        raise SystemExit("read_example.py entry mismatch")
    sem = {d["variable"]: d for d in meta.get("dataset_semantics", [])}
    if "idx" not in sem or "one-dimensional vector" not in sem["idx"]["description"]:
        raise SystemExit("dataset_semantics no longer describes idx")
    data = Path(args.example).read_bytes()
    if len(data) != EXAMPLE_SIZE or zlib.adler32(data) != EXAMPLE_ADLER32:
        raise SystemExit("read_example.py size/adler32 mismatch")
    text = data.decode("utf-8")
    names = re.findall(r'^\s+"(\w+)",$', text.split("col_dtype")[0], re.M)
    if names != COLUMNS or 'sep="\\t"' not in text:
        raise SystemExit(f"read_example.py column list changed: {names}")
    print(f"meta_ok recid={RECID} doi={DOI} tgz_size={TGZ_SIZE} {TGZ_CHECKSUM} columns={len(names)}")


def command_check_prefix(args) -> None:
    path = Path(args.prefix)
    size = path.stat().st_size
    if size != PREFIX_BYTES:
        raise SystemExit(f"prefix size {size} != {PREFIX_BYTES}")
    head = hashlib.sha256()
    with path.open("rb") as handle:
        magic = handle.read(3)
        handle.seek(0)
        remaining = PREFIX_HEAD_BYTES
        while remaining:
            block = handle.read(min(CHUNK, remaining))
            head.update(block)
            remaining -= len(block)
    if magic != b"\x1f\x8b\x08":
        raise SystemExit(f"not a gzip/deflate stream: {magic!r}")
    if head.hexdigest() != PREFIX_HEAD_SHA256:
        raise SystemExit("sha256 of the first 32,000,000 bytes changed: upstream file differs")
    # first tar members must parse and the first event CSV must decode
    for kind, name, payload in iter_prefix_members(path):
        if kind == "file":
            match = MEMBER_RE.match(name)
            if not match:
                raise SystemExit(f"unexpected first file member {name}")
            values, counts = decode_event_split(name, payload)
            print(f"prefix_ok bytes={size} first_member={name} values={len(values)} subdetector_rows={counts}")
            return
    raise SystemExit("no complete file member in prefix")


def command_build(args) -> None:
    data_root = Path(args.data_root)
    out_dir = Path(args.samples_dir) / SERIES_ID
    if Path(args.samples_dir).exists():
        shutil.rmtree(args.samples_dir)
    out_dir.mkdir(parents=True)
    rows: list[dict] = []
    deltas: collections.Counter = collections.Counter()
    ranges: list = [None] * len(SUBDETECTORS)
    reader_stats: dict = {}
    skipped = collections.Counter()
    for kind, name, payload in iter_prefix_members(Path(args.prefix), reader_stats):
        if kind != "file":
            skipped[kind] += 1
            continue
        if "PaxHeaders" in name or not name.endswith(".csv"):
            skipped["non_csv_file"] += 1
            continue
        match = MEMBER_RE.match(name)
        if not match:
            raise SystemExit(f"unexpected CSV member name (not a single-event nevts1 file): {name}")
        values, counts = decode_event_split(name, payload, ranges)
        if len(values) < 2:
            raise SystemExit(f"{name}: fewer than 2 rows")
        blob = to_le_bytes(values)
        order = len(rows)
        path = out_dir / sample_name(order, match)
        path.write_bytes(blob)
        accumulate_deltas(values, deltas)
        rows.append(index_row(order, name, match, path.relative_to(data_root).as_posix(), values, counts,
                              hashlib.sha256(blob).hexdigest()))
    extra = dict(reader_stats)
    extra["prefix_bytes"] = PREFIX_BYTES
    extra["skipped_members"] = dict(sorted(skipped.items()))
    stats = summarize(rows, deltas, extra, ranges)
    degenerate_checks(stats)
    index = Path(args.index)
    index.parent.mkdir(parents=True, exist_ok=True)
    index.write_text("".join(json.dumps(r, sort_keys=True) + "\n" for r in rows), encoding="utf-8")
    stats_path = Path(args.stats)
    stats_path.parent.mkdir(parents=True, exist_ok=True)
    stats_path.write_text(json.dumps(stats, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    brief = {k: v for k, v in stats.items() if k not in ("log2_delta_histogram", "events_by_filename_tag")}
    print(json.dumps(brief, sort_keys=True))
    print(f"built_samples={stats['sample_count']} values={stats['value_count']} bytes={stats['total_size_bytes']}")


def iter_tarfile_members(path: Path, stats: dict):
    """Independent reader: tarfile stream mode; stops cleanly at the truncated tail."""
    with path.open("rb") as raw:
        tf = tarfile.open(fileobj=raw, mode="r|gz")
        try:
            for member in tf:
                if not member.isfile():
                    stats["non_file"] = stats.get("non_file", 0) + 1
                    continue
                handle = tf.extractfile(member)
                data = handle.read()
                if len(data) != member.size:
                    stats["truncated_tail_member"] = member.name
                    return
                yield member.name, data
        except (tarfile.ReadError, EOFError, zlib.error) as exc:
            stats["stop_reason"] = f"{type(exc).__name__}: {exc}"
            return


def command_verify(args) -> None:
    data_root = Path(args.data_root)
    samples_root = Path(args.samples_dir) / SERIES_ID
    index_rows = [json.loads(line) for line in Path(args.index).read_text(encoding="utf-8").splitlines() if line.strip()]
    built_stats = json.loads(Path(args.stats).read_text(encoding="utf-8"))
    expected_rows: list[dict] = []
    deltas: collections.Counter = collections.Counter()
    ranges: list = [None] * len(SUBDETECTORS)
    reader: dict = {}
    for name, payload in iter_tarfile_members(Path(args.prefix), reader):
        if not name.endswith(".csv"):
            continue
        match = MEMBER_RE.match(name)
        if not match:
            raise SystemExit(f"unexpected member {name}")
        values, counts = decode_event_csv(name, payload, ranges)
        order = len(expected_rows)
        blob = to_le_bytes(values)
        rel = (samples_root / sample_name(order, match)).relative_to(data_root).as_posix()
        row = index_row(order, name, match, rel, values, counts, hashlib.sha256(blob).hexdigest())
        if order >= len(index_rows):
            raise SystemExit("index has fewer rows than re-derived events")
        if index_rows[order] != row:
            diff = sorted(k for k in set(row) | set(index_rows[order]) if row.get(k) != index_rows[order].get(k))
            raise SystemExit(f"index row {order} mismatch fields={diff}")
        stored = (data_root / rel).read_bytes()
        if stored != blob:
            raise SystemExit(f"sample bytes differ: {rel}")
        accumulate_deltas(values, deltas)
        expected_rows.append(row)
    if len(expected_rows) != len(index_rows):
        raise SystemExit(f"index has {len(index_rows)} rows, re-derived {len(expected_rows)}")
    if reader.get("truncated_tail_member") != built_stats.get("truncated_tail_member") and not (
        built_stats.get("truncated_tail_member") and "stop_reason" in reader
    ):
        raise SystemExit(f"tail handling differs: tarfile={reader} build={built_stats.get('truncated_tail_member')}")
    files = sorted(p.name for p in samples_root.iterdir())
    if files != sorted(Path(r["sample_path"]).name for r in index_rows):
        raise SystemExit("sample directory contents differ from index")
    stats = summarize(expected_rows, deltas, {}, ranges)
    for key, value in stats.items():
        if built_stats.get(key) != value:
            raise SystemExit(f"ingest stat {key} differs: built={built_stats.get(key)} verify={value}")
    degenerate_checks(stats)
    manifest = tomllib.loads(Path(args.manifest).read_text(encoding="utf-8"))
    series = [s for s in manifest["series"] if s["id"] == SERIES_ID]
    if len(series) != 1:
        raise SystemExit("manifest series missing")
    if series[0]["sample_count"] != stats["sample_count"] or series[0]["total_size_bytes"] != stats["total_size_bytes"]:
        raise SystemExit(
            f"manifest scope mismatch: manifest {series[0]['sample_count']}/{series[0]['total_size_bytes']} "
            f"realized {stats['sample_count']}/{stats['total_size_bytes']}")
    print(f"verify_ok samples={stats['sample_count']} values={stats['value_count']} bytes={stats['total_size_bytes']} "
          f"median={stats['values_per_event_median']} idx_max={stats['idx_max']} tail={reader}")


# --------------------------------------------------------------------------
# Self-test on synthetic archives
# --------------------------------------------------------------------------

def _synthetic_event(rng_seed: int, rows: int) -> bytes:
    lines = []
    idx = 1000 + rng_seed
    for i in range(rows):
        idx += 1 + (i * 37 + rng_seed) % 300
        if i < rows // 2:
            hwid = 70_000_000_000_000_000 + i
            lines.append("\t".join([str(hwid), str(idx)] + ["0.5"] * 12 + ["0", "0", "0.0"]))
        else:
            hwid = 3_100_000_000_000_000_000 + i
            lines.append("\t".join([str(hwid), str(idx)] + ["-99.0"] * 12))
    return ("\n".join(lines) + "\n").encode("ascii")


def command_selftest(_args) -> None:
    import gzip
    import tempfile
    work = Path(tempfile.mkdtemp(prefix="atlas_zee_selftest_"))
    try:
        raw = io.BytesIO()
        with tarfile.open(fileobj=raw, mode="w", format=tarfile.PAX_FORMAT) as tf:
            info = tarfile.TarInfo("zej")
            info.type = tarfile.DIRTYPE
            info.pax_headers = {"atime": "1608051957"}
            tf.addfile(info)
            events = []
            for k in range(6):
                name = f"zej/{k:08x}-0000-4000-8000-{k:012x}_nevts1_evtid{k:08d}_graphcnn_2l_{k}j.csv"
                payload = _synthetic_event(k, 50 + 40 * k)
                info = tarfile.TarInfo(name)
                info.size = len(payload)
                info.pax_headers = {"atime": "1607727381", "ctime": "1581299769"}
                tf.addfile(info, io.BytesIO(payload))
                events.append((name, payload))
        blob = gzip.compress(raw.getvalue(), mtime=0)
        full = work / "full.tgz"
        full.write_bytes(blob)
        # complete archive: both readers agree on all members
        got = [(n, p) for kind, n, p in iter_prefix_members(full) if kind == "file"]
        assert got == events, "hand reader mismatch on complete archive"
        st: dict = {}
        got2 = list(iter_tarfile_members(full, st))
        assert got2 == events, "tarfile reader mismatch on complete archive"
        # truncated archives: every cut gives the same kept set from both readers
        for cut in range(200, len(blob), max(1, len(blob) // 97)):
            part = work / "part.tgz"
            part.write_bytes(blob[:cut])
            a = [n for kind, n, p in iter_prefix_members(part) if kind == "file"]
            b = [n for n, _ in iter_tarfile_members(part, {})]
            assert a == b, f"readers disagree at cut {cut}: {len(a)} vs {len(b)}"
            assert a == [n for n, _ in events[:len(a)]]
        # CSV decoders agree and produce strictly ascending little-endian uint32
        for name, payload in events:
            v1, c1 = decode_event_split(name, payload)
            v2, c2 = decode_event_csv(name, payload)
            assert v1 == v2 and c1 == c2
            assert to_le_bytes(v1)[:4] == int(v1[0]).to_bytes(4, "little")
        # rejection cases
        bad_cases = [
            b"1\t5\n2\t4\n",                                              # field count
            _synthetic_event(1, 10).replace(b"\t1038\t", b"\t9\t", 1),    # possibly descending
        ]
        rejected = 0
        for bad in bad_cases:
            try:
                decode_event_split("x.csv", bad)
            except ValueError:
                rejected += 1
        assert rejected >= 1
        swapped = _synthetic_event(2, 10).split(b"\n")
        swapped[0], swapped[1] = swapped[1], swapped[0]
        for decoder in (decode_event_split, decode_event_csv):
            try:
                decoder("x.csv", b"\n".join(swapped))
                raise AssertionError("descending idx accepted")
            except ValueError:
                pass
        mixed = _synthetic_event(3, 10).split(b"\n")
        mixed[0] = mixed[0].rsplit(b"\t", 3)[0]  # tracker row with 14 fields
        for decoder in (decode_event_split, decode_event_csv):
            try:
                decoder("x.csv", b"\n".join(mixed))
                raise AssertionError("tracker row with calorimeter field count accepted")
            except ValueError:
                pass
        assert MEMBER_RE.match("zej/4e1c143b-728f-44fd-b553-f1000c23bebb_nevts1_evtid00000005_graphcnn_1l_0j.csv")
        assert not MEMBER_RE.match("zej/4e1c143b-728f-44fd-b553-f1000c23bebb_nevts2_evtid00000005_graphcnn_1l_0j.csv")
        assert _octal(b"\x80" + (1234567).to_bytes(11, "big")) == 1234567
        print(f"selftest_ok events={len(events)} archive_bytes={len(blob)}")
    finally:
        shutil.rmtree(work, ignore_errors=True)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("command", choices=["selftest", "check-meta", "check-prefix", "build", "verify"])
    parser.add_argument("--record")
    parser.add_argument("--example")
    parser.add_argument("--prefix")
    parser.add_argument("--samples-dir")
    parser.add_argument("--index")
    parser.add_argument("--stats")
    parser.add_argument("--data-root")
    parser.add_argument("--manifest")
    args = parser.parse_args()
    {"selftest": command_selftest, "check-meta": command_check_meta, "check-prefix": command_check_prefix,
     "build": command_build, "verify": command_verify}[args.command](args)


if __name__ == "__main__":
    main()
