#!/usr/bin/env python3
"""EMPIAR-11113 Timepix3 (.tpx3 SPIDR stream) per-hit coarse ToA extraction.

Pure standard library. Commands:
  selftest                      synthetic round-trip of both decoders
  select LISTING_HTML           print the deterministic 96-file selection
  count | pins                  pinned file count / TSV rows (name size etag)
  check-entry JSON              EMPIAR API entry sanity
  check-license HTML            EMPIAR FAQ must carry the CC0 sentence
  check-listing HTML            autoindex must list 2,975 .tpx3 incl. all pins
  check-range FILE NAME         validate one fetched leading range
  inventory --download-dir D    check all pinned ranges are present and valid
  build  --download-dir D --data-root R
  verify --download-dir D --data-root R --manifest M

TPX3 layout (SPIDR readout, as written by the Amsterdam Scientific Instruments /
Nikhef SPIDR software and parsed by tpx3HitParser): a sequence of chunks, each an
8-byte header b'TPX3' + chip index (u8) + mode (u8) + payload size in bytes
(u16 LE), followed by size/8 little-endian 64-bit packets. A pixel hit packet
has type nibble p>>60 == 0xB; its coarse time of arrival is ToA = (p>>30) & 0x3FFF
(14 bits, 25 ns ticks), ToT = (p>>20) & 0x3FF, FToA = (p>>16) & 0xF,
spidr_time = p & 0xFFFF, pixel address = (p>>44) & 0xFFFF.
"""
from __future__ import annotations

import argparse
import hashlib
import html
import json
import re
import struct
import sys
import tomllib
from array import array
from collections import Counter
from pathlib import Path

DATASET_ID = "empiar_11113_timepix3_raw_hit_toa_codes_u16"
SERIES_ID = "timepix3_hit_toa_u16"
ENTRY_KEY = "EMPIAR-11113"
ENTRY_TITLE_WORDS = ("Timepix3", "cryo-EM")
BASE_URL = "https://ftp.ebi.ac.uk/empiar/world_availability/11113/data/timepix3"
LICENSE_SENTENCE = (
    "All data in EMPIAR is freely and publicly available to the global community under the CC0 license"
)
LISTING_COUNT = 2975
PER_GROUP = 3
RANGE_BYTES = 8 * 1024 * 1024  # leading byte range fetched per file
NAME_RE = re.compile(r"^frame_(\d+)-A_(\d+)_(\d\d)_(\d\d)_(\d\d)_000000\.tpx3$")

MAGIC = b"TPX3"
HIT_TYPE = 0xB
TOA_SHIFT, TOA_MASK = 30, 0x3FFF
N_CHIPS = 4

# Semantic limits shared by download, build and verify (probes: 3 heads of 2 MiB
# each gave 234 chunks of 8,952 bytes, chips 0-3 in 57-60 chunks each, 100 % 0xB
# packets, 16,285-16,295 distinct ToA codes, zero-delta fraction 0.027-0.028).
MIN_CHUNKS = 200
MIN_CHIP_SHARE = 0.10  # every chip 0..3 must own >= 10 % of the chunks
MIN_HIT_FRACTION = 0.90  # 0xB packets / all packets
MIN_HITS = 500_000
MIN_DISTINCT = 4096
MIN_SPAN = 16000  # a wrapping 14-bit counter must sweep (almost) its whole range
MAX_ZERO_DELTA = 0.50
MAX_EQUAL_RUN = 4096

RECIPE_DIR = Path(__file__).resolve().parent.parent
PINS_PATH = RECIPE_DIR / "scripts" / "tpx3_files.tsv"


class SourceError(RuntimeError):
    pass


# ------------------------------------------------------------------ decoders


def decode_tpx3(buf: bytes) -> tuple[array, dict]:
    """Primary decoder (struct). Returns (ToA codes as array('H'), stats).

    Stops at the last complete chunk; raises on a chunk not starting with TPX3,
    a payload size that is zero or not a multiple of 8, or a chip index >= 4.
    """
    toa = array("H")
    chips: Counter = Counter()
    modes: Counter = Counter()
    types: Counter = Counter()
    i = 0
    n = len(buf)
    chunks = 0
    max_chunk = 0
    while i + 8 <= n:
        if buf[i:i + 4] != MAGIC:
            raise SourceError(f"chunk at byte {i} does not start with TPX3: {buf[i:i + 8].hex()}")
        chip = buf[i + 4]
        mode = buf[i + 5]
        size = struct.unpack_from("<H", buf, i + 6)[0]
        if size == 0 or size % 8:
            raise SourceError(f"chunk at byte {i}: bad payload size {size}")
        if chip >= N_CHIPS:
            raise SourceError(f"chunk at byte {i}: chip index {chip}")
        if i + 8 + size > n:
            break  # trailing partial chunk: dropped
        chunks += 1
        chips[chip] += 1
        modes[mode] += 1
        max_chunk = max(max_chunk, size)
        append = toa.append
        for (p,) in struct.iter_unpack("<Q", buf[i + 8:i + 8 + size]):
            t = p >> 60
            types[t] += 1
            if t == HIT_TYPE:
                append((p >> TOA_SHIFT) & TOA_MASK)
        i += 8 + size
    stats = {
        "chunks": chunks,
        "consumed_bytes": i,
        "dropped_tail_bytes": n - i,
        "max_chunk_payload": max_chunk,
        "chip_chunks": {str(k): chips[k] for k in sorted(chips)},
        "modes": {str(k): modes[k] for k in sorted(modes)},
        "packet_types": {f"0x{k:X}": types[k] for k in sorted(types)},
        "packets": sum(types.values()),
        "hits": len(toa),
    }
    return toa, stats


def decode_tpx3_independent(buf: bytes) -> bytes:
    """Second decoder (int.from_bytes on the high 34 bits only) returning LE uint16 bytes."""
    out = bytearray()
    mv = memoryview(buf)
    i = 0
    n = len(buf)
    while i + 8 <= n:
        if bytes(mv[i:i + 4]) != MAGIC:
            raise SourceError(f"independent decoder: bad magic at {i}")
        size = mv[i + 6] | (mv[i + 7] << 8)
        if size == 0 or size % 8:
            raise SourceError(f"independent decoder: bad size at {i}")
        end = i + 8 + size
        if end > n:
            break
        for j in range(i + 8, end, 8):
            hi = int.from_bytes(mv[j + 4:j + 8], "little")  # bits 32..63
            if hi >> 28 != HIT_TYPE:
                continue
            lo_top = mv[j + 3] >> 6  # bits 30, 31
            code = ((hi & 0xFFF) << 2) | lo_top
            out += bytes((code & 0xFF, code >> 8))
        i = end
    return bytes(out)


def to_le_bytes(a: array) -> bytes:
    if sys.byteorder != "little":
        a = array("H", a)
        a.byteswap()
    return a.tobytes()


def series_stats(vals) -> dict:
    n = len(vals)
    zero = 0
    run = best = 1
    for k in range(1, n):
        if vals[k] == vals[k - 1]:
            zero += 1
            run += 1
            if run > best:
                best = run
        else:
            run = 1
    return {
        "min": min(vals), "max": max(vals), "distinct": len(set(vals)),
        "zero_delta_fraction": round(zero / max(1, n - 1), 6), "longest_equal_run": best,
    }


def semantic_check(stats: dict, sstats: dict, label: str) -> None:
    if stats["chunks"] < MIN_CHUNKS:
        raise SourceError(f"{label}: only {stats['chunks']} complete chunks")
    for chip in range(N_CHIPS):
        share = stats["chip_chunks"].get(str(chip), 0) / stats["chunks"]
        if share < MIN_CHIP_SHARE:
            raise SourceError(f"{label}: chip {chip} owns {share:.3f} of chunks")
    if stats["hits"] == 0:
        raise SourceError(f"{label}: no 0xB pixel-hit packets")
    if stats["hits"] / stats["packets"] < MIN_HIT_FRACTION:
        raise SourceError(f"{label}: 0xB fraction {stats['hits'] / stats['packets']:.3f}")
    if stats["dropped_tail_bytes"] > stats["max_chunk_payload"] + 8:
        raise SourceError(f"{label}: dropped tail {stats['dropped_tail_bytes']} exceeds one chunk")
    if stats["hits"] < MIN_HITS:
        raise SourceError(f"{label}: only {stats['hits']} hits")
    if sstats["distinct"] < MIN_DISTINCT or sstats["max"] - sstats["min"] < MIN_SPAN:
        raise SourceError(f"{label}: degenerate ToA value set {sstats}")
    if sstats["zero_delta_fraction"] > MAX_ZERO_DELTA or sstats["longest_equal_run"] > MAX_EQUAL_RUN:
        raise SourceError(f"{label}: degenerate ToA sequence {sstats}")


# ------------------------------------------------------------------ source metadata


def listing_names(path: Path) -> list[str]:
    text = path.read_text(encoding="utf-8", errors="replace")
    names = re.findall(r'<a href="([^"?/]+)">', text)
    return [n for n in names if n.endswith(".tpx3")]


def select(names: list[str]) -> list[str]:
    groups: dict[int, list[tuple[int, str]]] = {}
    for n in names:
        m = NAME_RE.match(n)
        if not m:
            raise SourceError(f"unexpected file name {n!r}")
        groups.setdefault(int(m.group(1)), []).append((int(m.group(2)), n))
    out = []
    for square in sorted(groups):
        items = sorted(groups[square])
        k_n = len(items)
        if k_n < PER_GROUP:
            raise SourceError(f"group {square} has only {k_n} files")
        for k in range(PER_GROUP):
            out.append(items[((2 * k + 1) * k_n) // (2 * PER_GROUP)][1])
    return out


def load_pins() -> list[dict]:
    pins = []
    for line in PINS_PATH.read_text(encoding="utf-8").splitlines():
        if not line.strip() or line.startswith("#"):
            continue
        name, size, etag = line.split("\t")
        if not NAME_RE.match(name):
            raise SourceError(f"bad pinned name {name!r}")
        pins.append({"name": name, "size": int(size), "etag": etag})
    if len({p["name"] for p in pins}) != len(pins):
        raise SourceError("duplicate pins")
    return pins


def check_entry(path: Path) -> None:
    doc = json.loads(path.read_text(encoding="utf-8"))
    entry = doc.get(ENTRY_KEY)
    if not isinstance(entry, dict):
        raise SourceError("entry JSON lacks EMPIAR-11113")
    title = entry.get("title") or ""
    if not all(w in title for w in ENTRY_TITLE_WORDS) or entry.get("status") != "REL":
        raise SourceError(f"unexpected title/status {title!r} {entry.get('status')!r}")
    sets = [s for s in entry.get("imagesets") or [] if s.get("directory") == "data/timepix3"]
    if len(sets) != 1:
        raise SourceError("entry has no unique data/timepix3 imageset")
    s = sets[0]
    if s.get("data_format") != "TPX3" or s.get("image_width") != "512" or s.get("image_height") != "512":
        raise SourceError(f"unexpected timepix3 imageset {s.get('data_format')!r} {s.get('image_width')!r}")


def check_license(path: Path) -> None:
    text = path.read_text(encoding="utf-8", errors="replace")
    text = re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", text)))
    if LICENSE_SENTENCE not in text:
        raise SourceError("EMPIAR FAQ no longer states the CC0 licence sentence")


def check_listing(path: Path) -> None:
    names = listing_names(path)
    if len(names) != LISTING_COUNT:
        raise SourceError(f"listing has {len(names)} .tpx3 files, expected {LISTING_COUNT}")
    sel = select(names)
    pinned = [p["name"] for p in load_pins()]
    if sel != pinned:
        raise SourceError("deterministic selection from the listing no longer matches the pins")


def range_path(download_dir: Path, name: str) -> Path:
    return download_dir / "ranges" / (name[:-len(".tpx3")] + ".head")


def range_report(path: Path, name: str, keep: bool = False) -> dict:
    buf = path.read_bytes()
    if len(buf) != RANGE_BYTES:
        raise SourceError(f"{name}: range has {len(buf)} bytes, expected {RANGE_BYTES}")
    toa, stats = decode_tpx3(buf)
    sstats = series_stats(toa)
    semantic_check(stats, sstats, name)
    payload = to_le_bytes(toa)
    rep = {**stats, **sstats, "range_sha256": hashlib.sha256(buf).hexdigest(),
           "sample_sha256": hashlib.sha256(payload).hexdigest()}
    if keep:
        rep["_payload"] = payload
        rep["_buf"] = buf
    return rep


# ------------------------------------------------------------------ build / verify


def output_name(name: str) -> str:
    return name[:-len(".tpx3")] + ".u16"


def index_row(rep: dict, pin: dict, sample_path: str) -> dict:
    n = rep["hits"]
    m = NAME_RE.match(pin["name"])
    return {
        "dataset_id": DATASET_ID, "series_id": SERIES_ID, "sample_path": sample_path,
        "numeric_kind": "uint", "bit_width": 16, "endianness": "little",
        "element_size_bytes": 2, "sample_size_bytes": 2 * n, "value_count": n,
        "sample_shape": [n], "source_file": pin["name"], "source_url": f"{BASE_URL}/{pin['name']}",
        "source_file_size_bytes": pin["size"], "source_etag": pin["etag"],
        "source_byte_range": [0, RANGE_BYTES - 1], "consumed_bytes": rep["consumed_bytes"],
        "grid_square": int(m.group(1)), "acquisition_number": int(m.group(2)),
        "chunks": rep["chunks"], "chip_chunks": rep["chip_chunks"], "packet_types": rep["packet_types"],
        "min": rep["min"], "max": rep["max"], "distinct": rep["distinct"],
        "zero_delta_fraction": rep["zero_delta_fraction"], "longest_equal_run": rep["longest_equal_run"],
        "range_sha256": rep["range_sha256"], "sha256": rep["sample_sha256"],
    }


def summarize(rows: list[dict]) -> dict:
    counts = sorted(r["value_count"] for r in rows)
    other = Counter()
    for r in rows:
        for k, v in r["packet_types"].items():
            if k != "0xB":
                other[k] += v
    return {
        "dataset_id": DATASET_ID, "series_id": SERIES_ID, "sample_count": len(rows),
        "grid_squares": len({r["grid_square"] for r in rows}),
        "total_values": sum(counts), "total_size_bytes": 2 * sum(counts),
        "min_hits": counts[0], "median_hits": counts[len(counts) // 2], "max_hits": counts[-1],
        "min_distinct": min(r["distinct"] for r in rows),
        "zero_delta_fraction_range": [min(r["zero_delta_fraction"] for r in rows),
                                      max(r["zero_delta_fraction"] for r in rows)],
        "non_hit_packets_dropped": dict(other),
    }


def scan(download_dir: Path, keep: bool = False):
    for pin in load_pins():
        path = range_path(download_dir, pin["name"])
        if not path.is_file():
            raise SourceError(f"missing local range {path}")
        yield pin, range_report(path, pin["name"], keep=keep)


def build(args: argparse.Namespace) -> None:
    root = args.data_root
    out_dir = root / "samples" / DATASET_ID / SERIES_ID
    idx_dir = root / "index" / DATASET_ID
    flt_dir = root / "filtered" / DATASET_ID
    for d in (out_dir, idx_dir, flt_dir):
        d.mkdir(parents=True, exist_ok=True)
    for old in out_dir.glob("*"):
        old.unlink()
    rows = []
    digests = set()
    for pin, rep in scan(args.download_dir, keep=True):
        payload = rep.pop("_payload")
        rep.pop("_buf")
        if rep["sample_sha256"] in digests:
            raise SourceError(f"duplicate payload {pin['name']}")
        digests.add(rep["sample_sha256"])
        name = output_name(pin["name"])
        (out_dir / name).write_bytes(payload)
        rows.append(index_row(rep, pin, f"samples/{DATASET_ID}/{SERIES_ID}/{name}"))
        print(f"sample {name} hits={rep['hits']} chunks={rep['chunks']} distinct={rep['distinct']}", flush=True)
    with (idx_dir / "samples.jsonl").open("w", encoding="utf-8") as h:
        for r in rows:
            h.write(json.dumps(r, sort_keys=True) + "\n")
    with (flt_dir / "range_sha256.tsv").open("w", encoding="utf-8") as h:
        h.write("# name\trange_sha256\n")
        for r in rows:
            h.write(f"{r['source_file']}\t{r['range_sha256']}\n")
    summary = summarize(rows)
    (flt_dir / "ingest_stats.json").write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(summary, indent=2))


def verify(args: argparse.Namespace) -> None:
    root = args.data_root
    out_dir = root / "samples" / DATASET_ID / SERIES_ID
    idx_path = root / "index" / DATASET_ID / "samples.jsonl"
    index = [json.loads(line) for line in idx_path.read_text(encoding="utf-8").splitlines() if line.strip()]
    by_path = {r["sample_path"]: r for r in index}
    if len(by_path) != len(index):
        raise SourceError("duplicate sample_path in index")
    expected = []
    for pin, rep in scan(args.download_dir, keep=True):
        payload = rep.pop("_payload")
        buf = rep.pop("_buf")
        rel = f"samples/{DATASET_ID}/{SERIES_ID}/{output_name(pin['name'])}"
        row = index_row(rep, pin, rel)
        expected.append(row)
        if by_path.get(rel) != row:
            raise SourceError(f"index row mismatch for {rel}")
        stored = (root / rel).read_bytes()
        if stored != payload:
            raise SourceError(f"{rel}: stored bytes differ from the primary re-decode")
        if decode_tpx3_independent(buf) != stored:
            raise SourceError(f"{rel}: independent decoder disagrees")
        vals = struct.unpack(f"<{len(stored) // 2}H", stored)
        if max(vals) > TOA_MASK:
            raise SourceError(f"{rel}: value above 14 bits")
        sstats = series_stats(vals)
        for key in ("min", "max", "distinct", "zero_delta_fraction", "longest_equal_run"):
            if sstats[key] != row[key]:
                raise SourceError(f"{rel}: {key} recomputed {sstats[key]} != index {row[key]}")
        if (sstats["distinct"] < MIN_DISTINCT or sstats["max"] - sstats["min"] < MIN_SPAN
                or sstats["zero_delta_fraction"] > MAX_ZERO_DELTA or sstats["longest_equal_run"] > MAX_EQUAL_RUN):
            raise SourceError(f"{rel}: degenerate series {sstats}")
        print(f"ok {rel} n={len(vals)} distinct={sstats['distinct']}", flush=True)
    if len(expected) != len(index):
        raise SourceError(f"index has {len(index)} rows, expected {len(expected)}")
    on_disk = sorted(p.name for p in out_dir.iterdir())
    if on_disk != sorted(Path(r["sample_path"]).name for r in expected):
        raise SourceError("sample directory does not match the index")
    if len({r["sha256"] for r in expected}) != len(expected):
        raise SourceError("duplicate sample payloads")
    summary = summarize(expected)
    manifest = tomllib.loads(args.manifest.read_text(encoding="utf-8"))
    series = [s for s in manifest.get("series", []) if s.get("role", "primary") == "primary"]
    if len(series) != 1 or series[0]["id"] != SERIES_ID:
        raise SourceError("manifest must declare exactly the one primary series")
    if (int(series[0]["sample_count"]) != summary["sample_count"]
            or int(series[0]["total_size_bytes"]) != summary["total_size_bytes"]):
        raise SourceError(f"manifest sample_count/total_size_bytes do not match realized output {summary}")
    print(json.dumps({"verified": True, **summary}, indent=2))


def inventory(args: argparse.Namespace) -> None:
    total_hits = 0
    for pin, rep in scan(args.download_dir):
        total_hits += rep["hits"]
    print(json.dumps({"files": len(load_pins()), "total_hits": total_hits,
                      "primary_bytes": 2 * total_hits}))


# ------------------------------------------------------------------ self-test


def _packet(t: int, toa: int = 0, tot: int = 0, ftoa: int = 0, spidr: int = 0, addr: int = 0) -> int:
    return (t << 60) | (addr << 44) | (toa << 30) | (tot << 20) | (ftoa << 16) | spidr


def _chunk(chip: int, packets: list[int]) -> bytes:
    body = b"".join(struct.pack("<Q", p) for p in packets)
    return MAGIC + bytes((chip, 0)) + struct.pack("<H", len(body)) + body


def selftest() -> None:
    import random
    rng = random.Random(11113)
    expect = []
    stream = b""
    for c in range(8):
        pk = []
        for _ in range(50):
            r = rng.random()
            if r < 0.8:
                toa = rng.randrange(16384)
                pk.append(_packet(0xB, toa, rng.randrange(1024), rng.randrange(16), rng.randrange(65536),
                                  rng.randrange(65536)))
                expect.append(toa)
            elif r < 0.85:
                pk.append(_packet(0xA, rng.randrange(16384), 1023, 15, 65535, 65535))  # other hit mode
            elif r < 0.9:
                pk.append((0x6 << 60) | rng.getrandbits(60))  # TDC
            elif r < 0.95:
                pk.append((0x4 << 60) | rng.getrandbits(60))  # global time
            else:
                pk.append((0x7 << 60) | rng.getrandbits(60))  # control
        stream += _chunk(c % 4, pk)
    full = stream
    stream += _chunk(1, [_packet(0xB, 5)] * 10)[:40]  # trailing partial chunk
    toa, stats = decode_tpx3(stream)
    assert list(toa) == expect, "primary decoder mismatch"
    assert stats["chunks"] == 8 and stats["consumed_bytes"] == len(full) and stats["dropped_tail_bytes"] == 40
    assert decode_tpx3_independent(stream) == struct.pack(f"<{len(expect)}H", *expect), "independent mismatch"
    assert to_le_bytes(toa) == struct.pack(f"<{len(expect)}H", *expect)
    # extreme field values must not leak into neighbouring bits
    edge = _chunk(0, [_packet(0xB, 0x3FFF, 0x3FF, 0xF, 0xFFFF, 0xFFFF), _packet(0xB, 0, 0x3FF, 0xF, 0xFFFF, 0xFFFF),
                      _packet(0xB, 0x2AAA, 0, 0, 0, 0)])
    assert list(decode_tpx3(edge)[0]) == [0x3FFF, 0, 0x2AAA]
    assert decode_tpx3_independent(edge) == struct.pack("<3H", 0x3FFF, 0, 0x2AAA)
    for bad in (b"TPX4" + full[4:], full[:6] + b"\x07\x00" + full[8:], full[:4] + b"\x05" + full[5:]):
        try:
            decode_tpx3(bad)
        except SourceError:
            pass
        else:
            raise AssertionError("corrupt stream accepted")
    try:
        decode_tpx3_independent(b"XPX3" + full[4:])
    except SourceError:
        pass
    else:
        raise AssertionError("independent decoder accepted bad magic")
    # selection rule
    names = [f"frame_{g}-A_{g * 100 + i}_00_00_00_000000.tpx3" for g in (3, 5) for i in range(7)]
    sel = select(names)
    assert sel == [f"frame_3-A_{300 + i}_00_00_00_000000.tpx3" for i in (1, 3, 5)] + \
        [f"frame_5-A_{500 + i}_00_00_00_000000.tpx3" for i in (1, 3, 5)], sel
    print("selftest ok")


# ------------------------------------------------------------------ CLI


def main() -> None:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("selftest")
    sub.add_parser("count")
    sub.add_parser("pins")
    for c in ("select", "check-entry", "check-license", "check-listing"):
        sub.add_parser(c).add_argument("path", type=Path)
    p = sub.add_parser("check-range")
    p.add_argument("path", type=Path)
    p.add_argument("name")
    for c in ("inventory", "build", "verify"):
        p = sub.add_parser(c)
        p.add_argument("--download-dir", type=Path, required=True)
        if c != "inventory":
            p.add_argument("--data-root", type=Path, required=True)
        if c == "verify":
            p.add_argument("--manifest", type=Path, required=True)
    args = ap.parse_args()
    try:
        if args.cmd == "selftest":
            selftest()
        elif args.cmd == "count":
            print(len(load_pins()))
        elif args.cmd == "pins":
            for pin in load_pins():
                print(f"{pin['name']}\t{pin['size']}\t{pin['etag']}")
        elif args.cmd == "select":
            print("\n".join(select(listing_names(args.path))))
        elif args.cmd == "check-entry":
            check_entry(args.path)
        elif args.cmd == "check-license":
            check_license(args.path)
        elif args.cmd == "check-listing":
            check_listing(args.path)
        elif args.cmd == "check-range":
            rep = range_report(args.path, args.name)
            print(json.dumps(rep, sort_keys=True))
        elif args.cmd == "inventory":
            inventory(args)
        elif args.cmd == "build":
            build(args)
        elif args.cmd == "verify":
            verify(args)
    except SourceError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
