#!/usr/bin/env python3
"""Google Workload Traces v2 (DynamoRIO drmemtrace) data-address extractor.

Subcommands
  select     re-derive the pinned thread selection from a GCS JSON listing
  validate   check one downloaded <uuid>.<tid>.memtrace.zip (download time)
  build      emit per-thread uint64 data-access virtual addresses
  verify     independently re-decode every thread and compare byte-for-byte

Record format (DynamoRIO clients/drcachesim/common/trace_entry.h,
`struct _trace_entry_t`, START_PACKED_STRUCTURE, 64-bit addr_t):
    unsigned short type; unsigned short size; addr_t addr;  -> '<HHQ', 12 bytes
trace_type_t: TRACE_TYPE_READ = 0, TRACE_TYPE_WRITE = 1, ... TRACE_TYPE_HEADER =
25, TRACE_TYPE_FOOTER = 26, TRACE_TYPE_MARKER = 28, TRACE_TYPE_ENCODING = 47.
Only types 0 and 1 are kept; their addr field is the data virtual address.

Pure standard library. `build` decodes with zipfile + struct.iter_unpack;
`verify` decodes with its own ZIP central-directory parser + raw zlib inflate
+ strided memoryview casts, so the two paths share no decoding code.
"""
from __future__ import annotations

import argparse
import array
import base64
import collections
import hashlib
import json
import re
import struct
import sys
import zipfile
import zlib
from pathlib import Path

DATASET_ID = "google_workload_traces_v2_data_addresses_u64"
SERIES_ID = "bravo_a_thread_data_access_vaddr_u64"
RECORD = struct.Struct("<HHQ")
RECORD_BYTES = 12
TYPE_READ = 0
TYPE_WRITE = 1
TYPE_HEADER = 25
TYPE_FOOTER = 26
TYPE_THREAD = 22
TYPE_PID = 24
CHUNK_RE = re.compile(r"^chunk\.(\d{4})$")
USER_SPACE_LIMIT = 1 << 47
READ_BLOCK = RECORD_BYTES * (1 << 20)

# Selection rule (pinned in sources.tsv; re-derivable with `select`).
WORKLOAD_PREFIX = "bravo.a/trace/"
BAND_LO = 4_000_000
BAND_HI = 8_000_000
SELECT_K = 60


def load_sources(path: Path) -> list[dict]:
    rows = []
    lines = path.read_text(encoding="utf-8").splitlines()
    header = lines[0].split("\t")
    if header != ["thread_id", "object_name", "size_bytes", "md5"]:
        raise SystemExit(f"unexpected sources.tsv header {header}")
    for line in lines[1:]:
        if not line.strip():
            continue
        tid, name, size, md5 = line.split("\t")
        if not name.endswith(f".{tid}.memtrace.zip") or not name.startswith(WORKLOAD_PREFIX):
            raise SystemExit(f"bad sources row {line!r}")
        rows.append({"thread_id": int(tid), "object_name": name, "size_bytes": int(size), "md5": md5})
    if len({r["thread_id"] for r in rows}) != len(rows):
        raise SystemExit("duplicate thread ids in sources.tsv")
    return rows


def local_zip(download_dir: Path, row: dict) -> Path:
    return download_dir / "trace" / Path(row["object_name"]).name


# ---------------------------------------------------------------- select
def cmd_select(args: argparse.Namespace) -> int:
    items = []
    for path in args.listing:
        items += json.loads(Path(path).read_text(encoding="utf-8")).get("items", [])
    threads = [
        item
        for item in items
        if item["name"].startswith(WORKLOAD_PREFIX) and item["name"].endswith(".memtrace.zip")
    ]
    band = [item for item in threads if BAND_LO <= int(item["size"]) < BAND_HI]
    band.sort(key=lambda item: int(item["name"].split(".")[-3]))
    count = len(band)
    if count < SELECT_K:
        raise SystemExit(f"band holds only {count} threads")
    picked = [band[(j * count) // SELECT_K] for j in range(SELECT_K)]
    out = ["thread_id\tobject_name\tsize_bytes\tmd5"]
    for item in picked:
        md5 = base64.b64decode(item["md5Hash"]).hex()
        out.append(f"{item['name'].split('.')[-3]}\t{item['name']}\t{item['size']}\t{md5}")
    Path(args.output).write_text("\n".join(out) + "\n", encoding="utf-8")
    print(
        f"select threads_listed={len(threads)} band=[{BAND_LO},{BAND_HI}) band_count={count} "
        f"picked={len(picked)} picked_bytes={sum(int(i['size']) for i in picked)}"
    )
    return 0


# ---------------------------------------------------------------- shared (build side)
def chunk_members(zf: zipfile.ZipFile, label: str) -> list[zipfile.ZipInfo]:
    chunks = []
    ignored = []
    for info in zf.infolist():
        match = CHUNK_RE.match(info.filename)
        if match:
            chunks.append((int(match.group(1)), info))
        else:
            ignored.append(info.filename)
    chunks.sort(key=lambda pair: pair[0])
    numbers = [n for n, _ in chunks]
    if not chunks or numbers != list(range(len(chunks))):
        raise SystemExit(f"{label}: chunk members missing or non-contiguous: {numbers[:10]}")
    for _, info in chunks:
        if info.file_size % RECORD_BYTES:
            raise SystemExit(f"{label}: {info.filename} size {info.file_size} not a multiple of 12")
    if ignored:
        print(f"note {label}: ignoring non-chunk members {ignored}")
    return [info for _, info in chunks]


# ---------------------------------------------------------------- validate
def cmd_validate(args: argparse.Namespace) -> int:
    path = Path(args.zip)
    label = path.name
    with zipfile.ZipFile(path) as zf:
        bad = zf.testzip()
        if bad is not None:
            raise SystemExit(f"{label}: CRC failure in member {bad}")
        chunks = chunk_members(zf, label)
        with zf.open(chunks[0]) as handle:
            head = handle.read(RECORD_BYTES * 8)
        first = list(RECORD.iter_unpack(head[: len(head) - len(head) % RECORD_BYTES]))
        if not first or first[0][0] != TYPE_HEADER:
            raise SystemExit(f"{label}: first record is not TRACE_TYPE_HEADER: {first[:1]}")
        types = [rec[0] for rec in first]
        if TYPE_THREAD not in types or TYPE_PID not in types:
            raise SystemExit(f"{label}: missing thread/pid records in trace head")
        thread_rec = next(rec for rec in first if rec[0] == TYPE_THREAD)
        tid = int(args.thread_id)
        if thread_rec[2] != tid:
            raise SystemExit(f"{label}: TRACE_TYPE_THREAD tid {thread_rec[2]} != filename tid {tid}")
        last_info = chunks[-1]
        with zf.open(last_info) as handle:
            tail = b""
            while block := handle.read(READ_BLOCK):
                tail = (tail + block)[-RECORD_BYTES * 4 :]
        last = RECORD.unpack(tail[-RECORD_BYTES:])
        if last[0] != TYPE_FOOTER:
            raise SystemExit(f"{label}: last record is not TRACE_TYPE_FOOTER: {last}")
    print(
        f"zip_validation=ok file={label} chunks={len(chunks)} version={first[0][2]} "
        f"inflated_bytes={sum(c.file_size for c in chunks)}"
    )
    return 0


# ---------------------------------------------------------------- build
def extract_thread(path: Path) -> tuple[array.array, collections.Counter, dict]:
    label = path.name
    out = array.array("Q")
    type_counts: collections.Counter = collections.Counter()
    header_version = None
    with zipfile.ZipFile(path) as zf:
        chunks = chunk_members(zf, label)
        for info in chunks:
            with zf.open(info) as handle:
                while True:
                    block = handle.read(READ_BLOCK)
                    if not block:
                        break
                    if len(block) % RECORD_BYTES:
                        rest = handle.read(RECORD_BYTES - len(block) % RECORD_BYTES)
                        block += rest
                        if len(block) % RECORD_BYTES:
                            raise SystemExit(f"{label}: truncated record in {info.filename}")
                    records = RECORD.iter_unpack(block)
                    for rtype, _size, addr in records:
                        type_counts[rtype] += 1
                        if rtype <= TYPE_WRITE:
                            out.append(addr)
                        elif rtype == TYPE_HEADER and header_version is None:
                            header_version = addr
    meta = {"chunks": len(chunks), "header_version": header_version}
    return out, type_counts, meta


def cmd_build(args: argparse.Namespace) -> int:
    if sys.byteorder != "little":
        raise SystemExit("build assumes a little-endian host")
    root = Path(args.repo_root) / args.data_dir
    download_dir = root / "downloads" / DATASET_ID
    sample_dir = root / "samples" / DATASET_ID / SERIES_ID
    index_dir = root / "index" / DATASET_ID
    filtered_dir = root / "filtered" / DATASET_ID
    for directory in (sample_dir, index_dir, filtered_dir):
        directory.mkdir(parents=True, exist_ok=True)
    for stale in sample_dir.glob("*.bin"):
        stale.unlink()
    rows = load_sources(Path(args.sources))
    index_rows = []
    stats = []
    total_reads = total_writes = 0
    for row in rows:
        path = local_zip(download_dir, row)
        if not path.is_file() or path.stat().st_size != row["size_bytes"]:
            raise SystemExit(f"missing or wrong-size local file {path}; run download.sh")
        values, type_counts, meta = extract_thread(path)
        if meta["header_version"] is None:
            raise SystemExit(f"{path.name}: no TRACE_TYPE_HEADER record")
        reads = type_counts[TYPE_READ]
        writes = type_counts[TYPE_WRITE]
        if len(values) != reads + writes or len(values) < 1000:
            raise SystemExit(f"{path.name}: unexpected data-address count {len(values)}")
        name = f"bravo_a_tid{row['thread_id']}.u64.bin"
        out_path = sample_dir / name
        payload = values.tobytes()
        tmp = out_path.with_suffix(".part")
        tmp.write_bytes(payload)
        tmp.replace(out_path)
        vmin, vmax = min(values), max(values)
        zero = values.count(0)
        index_rows.append(
            {
                "dataset_id": DATASET_ID,
                "series_id": SERIES_ID,
                "sample_path": str(out_path.relative_to(root)),
                "numeric_kind": "uint",
                "bit_width": 64,
                "endianness": "little",
                "element_size_bytes": 8,
                "sample_size_bytes": len(payload),
                "value_count": len(values),
                "sha256": hashlib.sha256(payload).hexdigest(),
                "min": vmin,
                "max": vmax,
                "source_object": row["object_name"],
                "thread_id": row["thread_id"],
                "read_count": reads,
                "write_count": writes,
            }
        )
        stats.append(
            {
                "thread_id": row["thread_id"],
                "chunks": meta["chunks"],
                "header_version": meta["header_version"],
                "records": sum(type_counts.values()),
                "type_counts": {str(k): v for k, v in sorted(type_counts.items())},
                "zero_values": zero,
            }
        )
        total_reads += reads
        total_writes += writes
        print(
            f"thread tid={row['thread_id']} records={sum(type_counts.values())} reads={reads} "
            f"writes={writes} min=0x{vmin:x} max=0x{vmax:x} bytes={len(payload)}"
        )
    index_path = index_dir / "samples.jsonl"
    index_path.write_text("".join(json.dumps(r, sort_keys=True) + "\n" for r in index_rows), encoding="utf-8")
    total_bytes = sum(r["sample_size_bytes"] for r in index_rows)
    summary = {
        "dataset_id": DATASET_ID,
        "series_id": SERIES_ID,
        "samples": len(index_rows),
        "values": total_reads + total_writes,
        "bytes": total_bytes,
        "read_share": total_reads / max(1, total_reads + total_writes),
        "threads": stats,
    }
    (filtered_dir / "ingest_stats.json").write_text(json.dumps(summary, indent=1) + "\n", encoding="utf-8")
    print(
        f"build_summary samples={len(index_rows)} values={total_reads + total_writes} bytes={total_bytes} "
        f"read_share={summary['read_share']:.4f}"
    )
    return 0


# ---------------------------------------------------------------- verify (independent decoder)
def raw_zip_members(path: Path) -> dict[str, bytes]:
    """Inflate every member with a hand-written ZIP reader and raw zlib."""
    data = path.read_bytes()
    eocd = data.rfind(b"PK\x05\x06", max(0, len(data) - 65557))
    if eocd < 0:
        raise SystemExit(f"{path.name}: no end-of-central-directory record")
    _sig, _disk, _cd_disk, _n_disk, n_total, cd_size, cd_offset, _cl = struct.unpack_from(
        "<IHHHHIIH", data, eocd
    )
    members: dict[str, bytes] = {}
    pos = cd_offset
    for _ in range(n_total):
        fields = struct.unpack_from("<IHHHHHHIIIHHHHHII", data, pos)
        if fields[0] != 0x02014B50:
            raise SystemExit(f"{path.name}: bad central directory entry")
        flags, method, crc, csize, usize = fields[3], fields[4], fields[7], fields[8], fields[9]
        nlen, elen, clen, lho = fields[10], fields[11], fields[12], fields[16]
        name = data[pos + 46 : pos + 46 + nlen].decode("utf-8" if flags & 0x800 else "cp437")
        pos += 46 + nlen + elen + clen
        if 0xFFFFFFFF in (csize, usize, lho):
            raise SystemExit(f"{path.name}: ZIP64 member {name} not supported by verifier")
        lfh = struct.unpack_from("<IHHHHHIIIHH", data, lho)
        if lfh[0] != 0x04034B50:
            raise SystemExit(f"{path.name}: bad local header for {name}")
        start = lho + 30 + lfh[9] + lfh[10]
        blob = data[start : start + csize]
        if method == 8:
            inflater = zlib.decompressobj(-zlib.MAX_WBITS)
            raw = inflater.decompress(blob) + inflater.flush()
            if not inflater.eof:
                raise SystemExit(f"{path.name}: truncated deflate stream in {name}")
        elif method == 0:
            raw = blob
        else:
            raise SystemExit(f"{path.name}: unsupported compression method {method} in {name}")
        if len(raw) != usize or zlib.crc32(raw) & 0xFFFFFFFF != crc:
            raise SystemExit(f"{path.name}: size/CRC mismatch in {name}")
        members[name] = raw
    return members


def independent_addresses(path: Path) -> tuple[array.array, int, int]:
    members = raw_zip_members(path)
    numbered = sorted((int(n.split(".")[1]), n) for n in members if CHUNK_RE.match(n))
    if not numbered or [n for n, _ in numbered] != list(range(len(numbered))):
        raise SystemExit(f"{path.name}: chunk numbering gap")
    stream = b"".join(members[name] for _, name in numbered)
    if len(stream) % RECORD_BYTES:
        raise SystemExit(f"{path.name}: concatenated chunks not a multiple of 12 bytes")
    view = memoryview(stream)
    types = view.cast("H")[0::6]  # u16 at byte offset 0 of every 12-byte record
    words = view.cast("I")
    lo = words[1::3]  # addr low 32 bits at byte offset 4
    hi = words[2::3]  # addr high 32 bits at byte offset 8
    if types[0] != TYPE_HEADER or types[len(types) - 1] != TYPE_FOOTER:
        raise SystemExit(f"{path.name}: trace does not start with HEADER and end with FOOTER")
    out = array.array("Q")
    reads = writes = 0
    for i, t in enumerate(types.tolist()):
        if t == TYPE_READ:
            reads += 1
            out.append(lo[i] | (hi[i] << 32))
        elif t == TYPE_WRITE:
            writes += 1
            out.append(lo[i] | (hi[i] << 32))
    return out, reads, writes


def cmd_verify(args: argparse.Namespace) -> int:
    if sys.byteorder != "little":
        raise SystemExit("verify assumes a little-endian host")
    root = Path(args.repo_root) / args.data_dir
    download_dir = root / "downloads" / DATASET_ID
    index_path = root / "index" / DATASET_ID / "samples.jsonl"
    rows = load_sources(Path(args.sources))
    index = [json.loads(line) for line in index_path.read_text(encoding="utf-8").splitlines() if line.strip()]
    if len(index) != len(rows):
        raise SystemExit(f"index has {len(index)} rows, sources.tsv has {len(rows)}")
    sample_dir = root / "samples" / DATASET_ID / SERIES_ID
    on_disk = sorted(p.name for p in sample_dir.glob("*.bin"))
    expected_names = sorted(f"bravo_a_tid{r['thread_id']}.u64.bin" for r in rows)
    if on_disk != expected_names:
        raise SystemExit("sample directory does not match sources.tsv")
    total_values = total_bytes = total_reads = total_writes = 0
    high_values = 0
    digests = set()
    for row, entry in zip(rows, index):
        if entry["thread_id"] != row["thread_id"] or entry["source_object"] != row["object_name"]:
            raise SystemExit(f"index order/identity mismatch at tid {row['thread_id']}")
        for key, want in (
            ("dataset_id", DATASET_ID),
            ("series_id", SERIES_ID),
            ("numeric_kind", "uint"),
            ("bit_width", 64),
            ("endianness", "little"),
            ("element_size_bytes", 8),
        ):
            if entry[key] != want:
                raise SystemExit(f"index field {key}={entry[key]!r} for tid {row['thread_id']}")
        zpath = local_zip(download_dir, row)
        zbytes = zpath.read_bytes()
        if len(zbytes) != row["size_bytes"] or hashlib.md5(zbytes).hexdigest() != row["md5"]:
            raise SystemExit(f"{zpath.name}: local source no longer matches pinned size/md5")
        del zbytes
        expected, reads, writes = independent_addresses(zpath)
        sample_path = root / entry["sample_path"]
        payload = sample_path.read_bytes()
        if payload != expected.tobytes():
            raise SystemExit(f"{sample_path.name}: bytes differ from independent decode")
        count = len(expected)
        if count != entry["value_count"] or len(payload) != entry["sample_size_bytes"] or count * 8 != len(payload):
            raise SystemExit(f"{sample_path.name}: value_count/size mismatch")
        if reads != entry["read_count"] or writes != entry["write_count"]:
            raise SystemExit(f"{sample_path.name}: read/write counts mismatch")
        if hashlib.sha256(payload).hexdigest() != entry["sha256"]:
            raise SystemExit(f"{sample_path.name}: sha256 mismatch")
        if count < 1000:
            raise SystemExit(f"{sample_path.name}: fewer than 1000 values")
        vmin, vmax = min(expected), max(expected)
        if (vmin, vmax) != (entry["min"], entry["max"]):
            raise SystemExit(f"{sample_path.name}: min/max mismatch")
        if vmin == vmax:
            raise SystemExit(f"{sample_path.name}: constant series")
        distinct = len(set(expected[: min(count, 200_000)]))
        if distinct < 100:
            raise SystemExit(f"{sample_path.name}: degenerate ({distinct} distinct values in head)")
        zeros = expected.count(0)
        if zeros > count // 100:
            raise SystemExit(f"{sample_path.name}: {zeros} zero addresses (>1%)")
        high = sum(1 for v in expected if v >= USER_SPACE_LIMIT)
        if high > count // 1000:
            raise SystemExit(f"{sample_path.name}: {high} addresses outside 47-bit user space (>0.1%)")
        if reads == 0 or writes == 0:
            raise SystemExit(f"{sample_path.name}: missing reads or writes")
        digest = entry["sha256"]
        if digest in digests:
            raise SystemExit(f"{sample_path.name}: duplicate sample payload")
        digests.add(digest)
        high_values += high
        total_values += count
        total_bytes += len(payload)
        total_reads += reads
        total_writes += writes
        print(
            f"verified tid={row['thread_id']} values={count} reads={reads} writes={writes} "
            f"distinct_head={distinct} zeros={zeros} above_47bit={high}"
        )
    print(
        f"verify_summary samples={len(index)} values={total_values} bytes={total_bytes} "
        f"read_share={total_reads / max(1, total_values):.4f} above_47bit={high_values}"
    )
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("select")
    p.add_argument("--output", required=True)
    p.add_argument("listing", nargs="+")
    p.set_defaults(func=cmd_select)
    p = sub.add_parser("validate")
    p.add_argument("--zip", required=True)
    p.add_argument("--thread-id", required=True)
    p.set_defaults(func=cmd_validate)
    for name, func in (("build", cmd_build), ("verify", cmd_verify)):
        p = sub.add_parser(name)
        p.add_argument("--repo-root", required=True)
        p.add_argument("--data-dir", required=True)
        p.add_argument("--sources", required=True)
        p.set_defaults(func=func)
    args = parser.parse_args()
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
