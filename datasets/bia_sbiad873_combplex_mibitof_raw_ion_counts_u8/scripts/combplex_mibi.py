#!/usr/bin/env python3
"""CombPlex MIBI-TOF raw ion-count TIFFs (BioImage Archive S-BIAD873) -> raw uint8 samples.

Pure standard library. Subcommands:

  constants                         print layout constants
  check-filelist FILE               validate File List.json against scripts/raw_tiffs.tsv
  check-license FILE                validate the BioStudies study JSON (CC BY 4.0)
  make-pins FILE                    regenerate raw_tiffs.tsv rows (unpinned) from File List.json
  pins                              print "relpath<TAB>url<TAB>local_rel" for every pinned TIFF
  check-tiff FILE RELPATH           structural + semantic check of one downloaded TIFF
  inventory --download-dir D        write source_inventory.json (sizes, SHA-256, stats)
  pin-sha --download-dir D          fill the sha256 column of raw_tiffs.tsv from local files
  build --download-dir D --data-root R
  verify --download-dir D --data-root R --manifest M

Each TIFF is a little-endian baseline TIFF written by tifffile.py (2022): one IFD at
offset 8 with exactly 14 entries, 1024x1024, BitsPerSample 16, SampleFormat 1
(unsigned), Compression 1, Photometric 1, SamplesPerPixel 1, one strip at offset
270 of 2,097,152 bytes, no further IFD. The strip is read as 1,048,576 '<H' values;
every value must be <= 255 (fatal in build and verify, never clipped) and the values
are emitted as uint8 in stored row-major order.
"""
from __future__ import annotations

import argparse
import array
import collections
import hashlib
import json
import math
import struct
import sys
import tomllib
import zlib
from pathlib import Path

DATASET_ID = "bia_sbiad873_combplex_mibitof_raw_ion_counts_u8"
SERIES_ID = "mibi_single_antibody_ion_counts_u8"
SCRIPT_DIR = Path(__file__).resolve().parent
PINS_PATH = SCRIPT_DIR / "raw_tiffs.tsv"

BASE_URL = "https://ftp.ebi.ac.uk/biostudies/fire/S-BIAD/873/S-BIAD873/Files/"
RAW_PREFIX = "CombPlex_data/MIBI_compression_experiment/Raw/"
FILE_SIZE = 2097422
WIDTH = 1024
HEIGHT = 1024
STRIP_OFFSET = 270
STRIP_BYTES = WIDTH * HEIGHT * 2
VALUE_COUNT = WIDTH * HEIGHT
U8_MAX = 255
FILELIST_ENTRIES = 24547
RAW_ENTRIES = 390
RAW_UNIFORM = 386

SINGLE_CHANNELS = ("CD45", "CD8", "HLA-DR", "Ki67", "Pan-Keratin", "SMA", "dsDNA", "p53")
COMBINATORIAL_CHANNELS = ("144_HLA_Keratin_Ki67_SMA", "147_CD8_HLA_SMA", "153_SMA_Keratin_CD45")
UNPINNED = "-"  # sha256 column placeholder before the first verified download
SINGLE_UNIFORM = 329
# The 7 single-antibody images of FOV Slide_238_440-2 are byte-identical copies of
# those of Slide_238_250-2 (full-file SHA-256 checked for dsDNA and Ki67, mid-image
# range SHA-256 for all 7; the 440-2 combinatorial channels are distinct). They are
# excluded from the pins; the 250-2 copies are kept. Any other duplicate is fatal.
DUPLICATE_SINGLE_FOV = "Slide_238_440-2"
EXPECTED_SINGLE = 322

# tag -> (type, count, value) for the fixed IFD entries; 270/305/306 are ASCII.
FIXED_TAGS = {
    254: (4, 1, 0),
    256: (4, 1, WIDTH),
    257: (4, 1, HEIGHT),
    258: (3, 1, 16),
    259: (3, 1, 1),
    262: (3, 1, 1),
    273: (4, 1, STRIP_OFFSET),
    277: (3, 1, 1),
    278: (4, 1, HEIGHT),
    279: (4, 1, STRIP_BYTES),
    339: (3, 1, 1),
}
ASCII_TAGS = {
    270: b'{"shape": [1024, 1024]}\x00',
    305: b"tifffile.py\x00",
}
EXPECTED_TAG_SET = sorted(list(FIXED_TAGS) + list(ASCII_TAGS) + [306])

# Degeneracy thresholds (identical in download check, build and verify).
MIN_DISTINCT = 4
MIN_MAXIMUM = 3
MAX_ZERO_FRACTION = 0.995
MAX_CONSTANT_ROWS = 1000


class RecipeError(Exception):
    pass


def fail(msg: str) -> None:
    raise RecipeError(msg)


# --------------------------------------------------------------------------- pins

def load_pins() -> list[dict[str, str]]:
    rows = []
    with PINS_PATH.open(encoding="utf-8") as handle:
        header = handle.readline().rstrip("\n").split("\t")
        if header != ["relpath", "fov", "channel", "size_bytes", "sha256"]:
            fail(f"unexpected pin header {header}")
        for line in handle:
            line = line.rstrip("\n")
            if not line:
                continue
            parts = line.split("\t")
            if len(parts) != 5:
                fail(f"bad pin row {line!r}")
            row = dict(zip(header, parts))
            if row["sha256"] == UNPINNED:
                row["sha256"] = ""
            rows.append(row)
    if len(rows) != EXPECTED_SINGLE:
        fail(f"pin table has {len(rows)} rows, expected {EXPECTED_SINGLE}")
    seen = set()
    for row in rows:
        rel = row["relpath"]
        if rel in seen:
            fail(f"duplicate pin {rel}")
        seen.add(rel)
        if not rel.startswith(RAW_PREFIX) or rel.count("/") != 4:
            fail(f"pin outside Raw/: {rel}")
        fov, fname = rel[len(RAW_PREFIX):].split("/")
        if fov != row["fov"] or fname != row["channel"] + ".tiff":
            fail(f"pin fields disagree with path: {row}")
        if row["fov"] == DUPLICATE_SINGLE_FOV:
            fail(f"duplicate FOV must not be pinned: {rel}")
        if row["channel"] not in SINGLE_CHANNELS:
            fail(f"pin is not a single-antibody channel: {rel}")
        if int(row["size_bytes"]) != FILE_SIZE:
            fail(f"pin size not {FILE_SIZE}: {rel}")
        if row["sha256"] and len(row["sha256"]) != 64:
            fail(f"bad sha256 pin for {rel}")
    if [r["relpath"] for r in rows] != sorted(seen):
        fail("pin table is not sorted by relpath")
    return rows


def local_rel(relpath: str) -> str:
    fov, fname = relpath[len(RAW_PREFIX):].split("/")
    return f"raw/{fov}/{fname}"


def sample_name(row: dict[str, str]) -> str:
    return f"{row['fov']}__{row['channel']}.u8"


# --------------------------------------------------------------------------- metadata checks

def check_filelist(path: Path) -> None:
    data = path.read_bytes()
    if not data:
        fail("File List.json is empty")
    entries = json.loads(data)
    if not isinstance(entries, list) or len(entries) != FILELIST_ENTRIES:
        fail(f"File List.json has {len(entries) if isinstance(entries, list) else '?'} entries, expected {FILELIST_ENTRIES}")
    raw = {e["path"]: e["size"] for e in entries if e.get("path", "").startswith(RAW_PREFIX)}
    if len(raw) != RAW_ENTRIES:
        fail(f"Raw/ has {len(raw)} entries, expected {RAW_ENTRIES}")
    uniform = sorted(p for p, s in raw.items() if s == FILE_SIZE)
    if len(uniform) != RAW_UNIFORM:
        fail(f"Raw/ has {len(uniform)} files of {FILE_SIZE} bytes, expected {RAW_UNIFORM}")
    odd = sorted(p for p, s in raw.items() if s != FILE_SIZE)
    if not all(p.endswith("/dsDNA.tif") for p in odd):
        fail(f"unexpected odd-size Raw/ entries: {odd}")
    single = []
    for p in uniform:
        chan = p.rsplit("/", 1)[1][:-5]
        if chan in SINGLE_CHANNELS:
            single.append(p)
        elif chan not in COMBINATORIAL_CHANNELS:
            fail(f"unexpected Raw/ channel {p}")
    if len(single) != SINGLE_UNIFORM:
        fail(f"{len(single)} uniform single-antibody files, expected {SINGLE_UNIFORM}")
    dup = [p for p in single if p.split("/")[-2] == DUPLICATE_SINGLE_FOV]
    if len(dup) != 7:
        fail(f"expected 7 duplicate single-antibody files in {DUPLICATE_SINGLE_FOV}, found {len(dup)}")
    single = [p for p in single if p not in dup]
    pins = [r["relpath"] for r in load_pins()]
    if single != pins:
        fail("single-antibody Raw/ selection in File List.json differs from scripts/raw_tiffs.tsv")
    print(f"File List.json ok: {len(entries)} entries, {len(raw)} Raw/, {len(uniform)} uniform, "
          f"{len(single)} single-antibody pinned, {len(dup)} duplicate {DUPLICATE_SINGLE_FOV} files and "
          f"{len(odd)} odd dsDNA.tif excluded")


def check_license(path: Path) -> None:
    doc = json.loads(path.read_text(encoding="utf-8"))
    if doc.get("accno") != "S-BIAD873":
        fail("study JSON is not S-BIAD873")
    attrs = doc.get("section", {}).get("attributes", [])
    lic = [a for a in attrs if a.get("name") == "License"]
    if not lic or lic[0].get("value") != "CC BY 4.0":
        fail(f"study License attribute is not 'CC BY 4.0': {lic}")
    urls = [q.get("value") for q in lic[0].get("valqual", []) if q.get("name") == "URL"]
    if "https://creativecommons.org/licenses/by/4.0/legalcode" not in urls:
        fail(f"licence URL missing: {urls}")
    title = next((a.get("value") for a in attrs if a.get("name") == "Title"), "")
    if "CombPlex" not in title:
        fail(f"unexpected study title {title!r}")
    print("licence ok: S-BIAD873 License = CC BY 4.0")


# --------------------------------------------------------------------------- TIFF decode

def parse_tiff(data: bytes) -> dict[str, object]:
    if len(data) != FILE_SIZE:
        fail(f"file size {len(data)} != {FILE_SIZE}")
    if data[:4] != b"II*\x00":
        fail("not a little-endian classic TIFF")
    ifd = struct.unpack_from("<I", data, 4)[0]
    if ifd != 8:
        fail(f"IFD offset {ifd} != 8")
    count = struct.unpack_from("<H", data, ifd)[0]
    if count != len(EXPECTED_TAG_SET):
        fail(f"IFD has {count} entries, expected {len(EXPECTED_TAG_SET)}")
    tags = {}
    order = []
    for i in range(count):
        pos = ifd + 2 + 12 * i
        tag, typ, cnt, val = struct.unpack_from("<HHII", data, pos)
        order.append(tag)
        if typ == 3 and cnt == 1:
            val = struct.unpack_from("<H", data, pos + 8)[0]
            tags[tag] = (typ, cnt, val)
        elif typ == 2:
            raw = data[pos + 8:pos + 8 + cnt] if cnt <= 4 else data[val:val + cnt]
            if cnt > 4 and val + cnt > STRIP_OFFSET:
                fail(f"ASCII tag {tag} overlaps pixel data")
            tags[tag] = (typ, cnt, raw)
        else:
            tags[tag] = (typ, cnt, val)
    if order != EXPECTED_TAG_SET:
        fail(f"IFD tags {order} != {EXPECTED_TAG_SET}")
    next_ifd = struct.unpack_from("<I", data, ifd + 2 + 12 * count)[0]
    if next_ifd != 0:
        fail(f"more than one IFD (next={next_ifd})")
    for tag, want in FIXED_TAGS.items():
        if tags[tag] != want:
            fail(f"tag {tag} = {tags[tag]}, expected {want}")
    for tag, want in ASCII_TAGS.items():
        if tags[tag] != (2, len(want), want):
            fail(f"tag {tag} = {tags[tag]!r}, expected {want!r}")
    dt = tags[306]
    if dt[0] != 2 or dt[1] != 20 or not dt[2].startswith(b"20") or dt[2][-1:] != b"\x00":
        fail(f"DateTime tag malformed: {dt!r}")
    if STRIP_OFFSET + STRIP_BYTES != FILE_SIZE:
        fail("layout constants inconsistent")
    return {"datetime": dt[2][:-1].decode("ascii")}


def decode_u16(data: bytes) -> array.array:
    values = array.array("H")
    values.frombytes(data[STRIP_OFFSET:STRIP_OFFSET + STRIP_BYTES])
    if sys.byteorder != "little":
        values.byteswap()
    if len(values) != VALUE_COUNT:
        fail("strip length mismatch")
    return values


def to_u8(values: array.array, name: str) -> bytes:
    mx = max(values)
    if mx > U8_MAX:
        fail(f"{name}: maximum {mx} > 255; refusing to clip (family would belong at 16 bits)")
    return array.array("B", values).tobytes()


def stats_of(u8: bytes) -> dict[str, object]:
    n = len(u8)
    hist = collections.Counter(u8)
    zero = hist.get(0, 0)
    total = sum(v * c for v, c in hist.items())
    entropy = -sum(c / n * math.log2(c / n) for c in hist.values())
    constant_rows = 0
    for r in range(HEIGHT):
        row = u8[r * WIDTH:(r + 1) * WIDTH]
        if row.count(row[0]) == WIDTH:
            constant_rows += 1
    return {
        "minimum": min(hist),
        "maximum": max(hist),
        "mean": round(total / n, 6),
        "zero_fraction": round(zero / n, 6),
        "distinct_values": len(hist),
        "entropy_bits": round(entropy, 4),
        "constant_rows": constant_rows,
        "zlib1_ratio": round(len(zlib.compress(u8, 1)) / n, 4),
        "sha256": hashlib.sha256(u8).hexdigest(),
    }


def check_degenerate(st: dict[str, object], name: str) -> None:
    if st["distinct_values"] < MIN_DISTINCT:
        fail(f"{name}: only {st['distinct_values']} distinct values")
    if st["maximum"] < MIN_MAXIMUM:
        fail(f"{name}: maximum {st['maximum']} < {MIN_MAXIMUM}")
    if st["zero_fraction"] > MAX_ZERO_FRACTION:
        fail(f"{name}: zero fraction {st['zero_fraction']} > {MAX_ZERO_FRACTION}")
    if st["constant_rows"] > MAX_CONSTANT_ROWS:
        fail(f"{name}: {st['constant_rows']} constant rows")


def load_and_check(path: Path, row: dict[str, str] | None, require_pin: bool) -> tuple[bytes, dict[str, object]]:
    """Return (uint8 payload, stats) for one local TIFF; every check is fatal."""
    name = str(path)
    data = path.read_bytes()
    file_sha = hashlib.sha256(data).hexdigest()
    if row is not None:
        name = row["relpath"]
        if row["sha256"]:
            if file_sha != row["sha256"]:
                fail(f"{name}: SHA-256 {file_sha} != pin {row['sha256']}")
        elif require_pin:
            fail(f"{name}: no SHA-256 pin recorded (run pin-sha after the first verified download)")
    meta = parse_tiff(data)
    u8 = to_u8(decode_u16(data), name)
    st = stats_of(u8)
    check_degenerate(st, name)
    st["file_sha256"] = file_sha
    st["tiff_datetime"] = meta["datetime"]
    return u8, st


# --------------------------------------------------------------------------- build / verify

def scan(download_dir: Path, require_pin: bool, verbose: bool) -> list[dict[str, object]]:
    """Decode every pinned TIFF; an exact duplicate pixel payload is fatal."""
    reports = []
    first_by_sha: dict[str, str] = {}
    for row in load_pins():
        path = download_dir / local_rel(row["relpath"])
        if not path.is_file():
            fail(f"missing local file {path}")
        u8, st = load_and_check(path, row, require_pin)
        dup_of = first_by_sha.get(st["sha256"])
        if dup_of is not None:
            fail(f"{row['relpath']}: pixel payload duplicates {dup_of}")
        rep = {
            "relpath": row["relpath"],
            "fov": row["fov"],
            "channel": row["channel"],
            **st,
        }
        first_by_sha[st["sha256"]] = row["relpath"]
        reports.append(rep)
        if verbose:
            print(f"{row['fov']}/{row['channel']}: max={st['maximum']} mean={st['mean']:.3f} "
                  f"zero={st['zero_fraction']:.3f} H={st['entropy_bits']:.3f} distinct={st['distinct_values']}")
    return reports


def index_row(rep: dict[str, object], sample_path: str) -> dict[str, object]:
    return {
        "dataset_id": DATASET_ID,
        "series_id": SERIES_ID,
        "sample_path": sample_path,
        "numeric_kind": "uint",
        "bit_width": 8,
        "endianness": "little",
        "element_size_bytes": 1,
        "sample_size_bytes": VALUE_COUNT,
        "value_count": VALUE_COUNT,
        "shape": [HEIGHT, WIDTH],
        "fov": rep["fov"],
        "channel": rep["channel"],
        "source_path": rep["relpath"],
        "source_file_sha256": rep["file_sha256"],
        "sha256": rep["sha256"],
        "minimum": rep["minimum"],
        "maximum": rep["maximum"],
        "mean": rep["mean"],
        "zero_fraction": rep["zero_fraction"],
        "distinct_values": rep["distinct_values"],
        "entropy_bits": rep["entropy_bits"],
    }


def summarize(reports: list[dict[str, object]]) -> dict[str, object]:
    kept = reports
    per_channel = collections.Counter(r["channel"] for r in kept)
    return {
        "pinned_files": len(reports),
        "sample_count": len(kept),
        "total_size_bytes": len(kept) * VALUE_COUNT,
        "fov_count": len({r["fov"] for r in kept}),
        "per_channel": dict(sorted(per_channel.items())),
        "max_over_all": max(r["maximum"] for r in kept),
        "mean_range": [min(r["mean"] for r in kept), max(r["mean"] for r in kept)],
        "zero_fraction_range": [min(r["zero_fraction"] for r in kept), max(r["zero_fraction"] for r in kept)],
        "entropy_range": [min(r["entropy_bits"] for r in kept), max(r["entropy_bits"] for r in kept)],
    }


def build(args: argparse.Namespace) -> None:
    root = args.data_root
    reports = scan(args.download_dir, require_pin=not args.allow_unpinned, verbose=True)
    out_dir = root / "samples" / DATASET_ID / SERIES_ID
    index_dir = root / "index" / DATASET_ID
    filt_dir = root / "filtered" / DATASET_ID
    out_dir.mkdir(parents=True, exist_ok=True)
    index_dir.mkdir(parents=True, exist_ok=True)
    filt_dir.mkdir(parents=True, exist_ok=True)
    for stale in out_dir.iterdir():
        stale.unlink()
    rows = []
    pins = {r["relpath"]: r for r in load_pins()}
    for rep in reports:
        row = pins[rep["relpath"]]
        data = (args.download_dir / local_rel(row["relpath"])).read_bytes()
        u8 = to_u8(decode_u16(data), row["relpath"])
        if hashlib.sha256(u8).hexdigest() != rep["sha256"]:
            fail(f"re-decode mismatch for {row['relpath']}")
        name = sample_name(row)
        tmp = out_dir / (name + ".tmp")
        tmp.write_bytes(u8)
        tmp.rename(out_dir / name)
        rows.append(index_row(rep, f"samples/{DATASET_ID}/{SERIES_ID}/{name}"))
    with (index_dir / "samples.jsonl").open("w", encoding="utf-8") as handle:
        for r in rows:
            handle.write(json.dumps(r, sort_keys=True) + "\n")
    summary = summarize(reports)
    (filt_dir / "ingest_stats.json").write_text(
        json.dumps({**summary, "files": reports}, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    print(json.dumps(summary, indent=1, sort_keys=True))


def verify(args: argparse.Namespace) -> None:
    root = args.data_root
    reports = scan(args.download_dir, require_pin=True, verbose=False)
    summary = summarize(reports)
    out_dir = root / "samples" / DATASET_ID / SERIES_ID
    index_path = root / "index" / DATASET_ID / "samples.jsonl"
    stored_rows = [json.loads(line) for line in index_path.read_text(encoding="utf-8").splitlines() if line.strip()]
    pins = {r["relpath"]: r for r in load_pins()}
    expected_rows = []
    for rep in reports:
        name = sample_name(pins[rep["relpath"]])
        rel = f"samples/{DATASET_ID}/{SERIES_ID}/{name}"
        sample = (root / rel).read_bytes()
        if len(sample) != VALUE_COUNT:
            fail(f"{rel}: size {len(sample)} != {VALUE_COUNT}")
        # independent re-derivation: unpack '<H' with struct, compare value by value
        data = (args.download_dir / local_rel(rep["relpath"])).read_bytes()
        src = struct.unpack_from(f"<{VALUE_COUNT}H", data, STRIP_OFFSET)
        if max(src) > U8_MAX:
            fail(f"{rel}: source maximum {max(src)} > 255")
        if bytes(src) != sample:
            fail(f"{rel}: sample bytes differ from source strip")
        st = stats_of(sample)
        check_degenerate(st, rel)
        for key in ("sha256", "maximum", "mean", "zero_fraction", "distinct_values", "entropy_bits"):
            if st[key] != rep[key]:
                fail(f"{rel}: {key} recompute {st[key]} != {rep[key]}")
        expected_rows.append(json.loads(json.dumps(index_row(rep, rel), sort_keys=True)))
    if stored_rows != expected_rows:
        fail("samples.jsonl differs from a fresh recomputation")
    on_disk = sorted(p.name for p in out_dir.iterdir())
    listed = sorted(Path(r["sample_path"]).name for r in expected_rows)
    if on_disk != listed:
        fail("sample directory does not match the index")
    shas = [r["sha256"] for r in expected_rows]
    if len(set(shas)) != len(shas):
        fail("duplicate sample payloads in output")
    manifest = tomllib.loads(args.manifest.read_text(encoding="utf-8"))
    series = [s for s in manifest["series"] if s["id"] == SERIES_ID]
    if len(series) != 1:
        fail("manifest series missing")
    s = series[0]
    if s["sample_count"] != summary["sample_count"] or s["total_size_bytes"] != summary["total_size_bytes"]:
        fail(f"manifest counts {s['sample_count']}/{s['total_size_bytes']} != realized "
             f"{summary['sample_count']}/{summary['total_size_bytes']}")
    stats_path = root / "filtered" / DATASET_ID / "ingest_stats.json"
    stored = json.loads(stats_path.read_text(encoding="utf-8"))
    if stored.get("files") != json.loads(json.dumps(reports)):
        fail("ingest_stats.json differs from recomputation")
    print(json.dumps({"verify": "ok", **summary}, indent=1, sort_keys=True))


# --------------------------------------------------------------------------- download helpers

def cmd_pins(_args: argparse.Namespace) -> None:
    for row in load_pins():
        print(f"{row['relpath']}\t{BASE_URL}{row['relpath']}\t{local_rel(row['relpath'])}")


def cmd_check_tiff(args: argparse.Namespace) -> None:
    pins = {r["relpath"]: r for r in load_pins()}
    row = pins.get(args.relpath)
    if row is None:
        fail(f"{args.relpath} is not pinned")
    data = args.path.read_bytes()
    if row["sha256"] and hashlib.sha256(data).hexdigest() != row["sha256"]:
        fail(f"{args.relpath}: SHA-256 differs from pin")
    parse_tiff(data)
    values = decode_u16(data)
    mx = max(values)
    if mx > U8_MAX:
        # valid transfer, but build/verify will refuse it: warn instead of discarding the bytes
        print(f"WARNING: {args.relpath} maximum {mx} > 255; build/verify will refuse it", file=sys.stderr)
        return
    st = stats_of(array.array("B", values).tobytes())
    check_degenerate(st, args.relpath)
    print(f"ok {args.relpath} max={st['maximum']} mean={st['mean']:.3f} zero={st['zero_fraction']:.3f}")


def cmd_inventory(args: argparse.Namespace) -> None:
    inv = []
    for row in load_pins():
        path = args.download_dir / local_rel(row["relpath"])
        data = path.read_bytes()
        inv.append({"relpath": row["relpath"], "size": len(data), "sha256": hashlib.sha256(data).hexdigest()})
    (args.download_dir / "source_inventory.json").write_text(json.dumps(inv, indent=1) + "\n", encoding="utf-8")
    print(f"inventory: {len(inv)} files, {sum(i['size'] for i in inv)} bytes")


def cmd_make_pins(args: argparse.Namespace) -> None:
    """Regenerate the pin table (sha256 column empty) from a File List.json; used by discover.sh."""
    entries = json.loads(args.path.read_bytes())
    rows = []
    for e in entries:
        p = e.get("path", "")
        if not p.startswith(RAW_PREFIX) or e.get("size") != FILE_SIZE:
            continue
        fov, fname = p[len(RAW_PREFIX):].split("/")
        chan = fname[:-5] if fname.endswith(".tiff") else None
        if chan in SINGLE_CHANNELS and fov != DUPLICATE_SINGLE_FOV:
            rows.append((p, fov, chan))
    rows.sort()
    sys.stdout.write("relpath\tfov\tchannel\tsize_bytes\tsha256\n")
    for p, fov, chan in rows:
        sys.stdout.write(f"{p}\t{fov}\t{chan}\t{FILE_SIZE}\t{UNPINNED}\n")


def cmd_pin_sha(args: argparse.Namespace) -> None:
    rows = load_pins()
    lines = ["relpath\tfov\tchannel\tsize_bytes\tsha256"]
    for row in rows:
        data = (args.download_dir / local_rel(row["relpath"])).read_bytes()
        parse_tiff(data)
        sha = hashlib.sha256(data).hexdigest()
        if row["sha256"] and row["sha256"] != sha:
            fail(f"{row['relpath']}: existing pin differs")
        lines.append(f"{row['relpath']}\t{row['fov']}\t{row['channel']}\t{row['size_bytes']}\t{sha}")
    PINS_PATH.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"pinned {len(rows)} SHA-256 values")


def main() -> None:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("constants")
    p = sub.add_parser("check-filelist"); p.add_argument("path", type=Path)
    p = sub.add_parser("check-license"); p.add_argument("path", type=Path)
    sub.add_parser("pins")
    p = sub.add_parser("make-pins"); p.add_argument("path", type=Path)
    p = sub.add_parser("check-tiff"); p.add_argument("path", type=Path); p.add_argument("relpath")
    for name in ("inventory", "pin-sha"):
        p = sub.add_parser(name); p.add_argument("--download-dir", type=Path, required=True)
    p = sub.add_parser("build")
    p.add_argument("--download-dir", type=Path, required=True)
    p.add_argument("--data-root", type=Path, required=True)
    p.add_argument("--allow-unpinned", action="store_true")
    p = sub.add_parser("verify")
    p.add_argument("--download-dir", type=Path, required=True)
    p.add_argument("--data-root", type=Path, required=True)
    p.add_argument("--manifest", type=Path, required=True)
    args = ap.parse_args()
    try:
        if args.cmd == "constants":
            print(FILE_SIZE, STRIP_OFFSET, STRIP_BYTES, EXPECTED_SINGLE)
        elif args.cmd == "check-filelist":
            check_filelist(args.path)
        elif args.cmd == "check-license":
            check_license(args.path)
        elif args.cmd == "make-pins":
            cmd_make_pins(args)
        elif args.cmd == "pins":
            cmd_pins(args)
        elif args.cmd == "check-tiff":
            cmd_check_tiff(args)
        elif args.cmd == "inventory":
            cmd_inventory(args)
        elif args.cmd == "pin-sha":
            cmd_pin_sha(args)
        elif args.cmd == "build":
            build(args)
        elif args.cmd == "verify":
            verify(args)
    except RecipeError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
