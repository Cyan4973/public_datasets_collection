#!/usr/bin/env python3
"""Alexandria PBE 3-D (2025.07.02) site fractional coordinates -> float64 samples.

Subcommands
-----------
check-shard  Download-time semantic validation of one .json.bz2 shard: bz2
             stream(s) decode to EOF, the JSON document starts with the
             pymatgen ComputedStructureEntry list, carries enough entries and
             "abc" site keys; prints the SHA-256 of the compressed file.
build        Structural JSON parse (json.JSONDecoder.raw_decode, one
             ComputedStructureEntry object at a time) of every pinned shard;
             emits one component-planar float64 sample per shard
             (all a, then all b, then all c, in entry/site file order).
verify       Independent re-derivation: chunked byte-regex scan of the
             decompressed shard anchored on the '"abc": [' site key, with
             boundary-straddle handling; byte-compares against every sample,
             checks counts, index rows, stored-dtype min/max, value domain and
             non-degeneracy.

Pure standard library. No values are wrapped, rounded or dropped.
"""
from __future__ import annotations

import argparse
import bz2
import codecs
import hashlib
import json
import math
import re
import struct
import sys
from array import array
from pathlib import Path

DATASET_ID = "alexandria_pbe_crystal_fractional_coordinates_f64"
SERIES_ID = "alexandria_pbe_site_fractional_coordinate_f64"
DOC_PREFIX = b'{"entries": [{"@module": "pymatgen.entries.computed_entries", "@class": "ComputedStructureEntry"'
READ_CHUNK = 4 * 1024 * 1024
MIN_ENTRIES_PER_SHARD = 1000
# Fractional coordinates are published as-is (not wrapped). Allow a small
# excursion outside [0, 1] but fail on anything that cannot be a fractional
# coordinate of a relaxed periodic cell.
HARD_MIN, HARD_MAX = -0.5, 1.5
MAX_OUTSIDE_UNIT_FRACTION = 0.001


def log(msg: str) -> None:
    print(msg, flush=True)


def read_shard_list(path: Path) -> list[tuple[str, int]]:
    out = []
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        name, size = line.split("\t")
        if not re.fullmatch(r"alexandria_\d{5}\.json\.bz2", name):
            raise SystemExit(f"bad shard name in list: {name!r}")
        out.append((name, int(size)))
    if not out:
        raise SystemExit("empty shard list")
    return out


class Bz2Stream:
    """Wrap iter_decompressed and detect truncation."""

    def __init__(self, path: Path, digest=None):
        self.path = path
        self.digest = digest

    def __iter__(self):
        dec = bz2.BZ2Decompressor()
        fed = False
        with self.path.open("rb") as fh:
            while True:
                block = fh.read(READ_CHUNK)
                if not block:
                    break
                if self.digest is not None:
                    self.digest.update(block)
                while block:
                    fed = True
                    out = dec.decompress(block)
                    if out:
                        yield out
                    if dec.eof:
                        block = dec.unused_data
                        dec = bz2.BZ2Decompressor()
                        fed = False
                        if block and not block.startswith(b"BZh"):
                            raise SystemExit(f"{self.path.name}: trailing garbage after bz2 stream")
                    else:
                        block = b""
        if fed:
            raise SystemExit(f"{self.path.name}: truncated bz2 stream")


# ---------------------------------------------------------------- check-shard
CHECK_RE = re.compile(rb'"@class": "ComputedStructureEntry"|"abc": \[')


def cmd_check_shard(args: argparse.Namespace) -> int:
    path = Path(args.path)
    size = path.stat().st_size
    if size != args.size:
        raise SystemExit(f"{path.name}: size {size} != pinned {args.size}")
    with path.open("rb") as fh:
        if fh.read(3) != b"BZh":
            raise SystemExit(f"{path.name}: not a bz2 file")
    digest = hashlib.sha256()
    head = b""
    carry = b""
    n_entries = n_abc = 0
    total = 0
    tail = b""
    for chunk in Bz2Stream(path, digest):
        total += len(chunk)
        if len(head) < len(DOC_PREFIX):
            head += chunk[: len(DOC_PREFIX)]
        buf = carry + chunk
        for m in CHECK_RE.finditer(buf, 0):
            if m.start() >= len(buf) - 64:
                break
            if m.group(0).startswith(b'"@class"'):
                n_entries += 1
            else:
                n_abc += 1
        carry = buf[max(len(buf) - 64, 0):]
        tail = (tail + chunk)[-256:]
    for m in CHECK_RE.finditer(carry):
        if m.group(0).startswith(b'"@class"'):
            n_entries += 1
        else:
            n_abc += 1
    if not head.startswith(DOC_PREFIX):
        raise SystemExit(f"{path.name}: decompressed document is not a pymatgen ComputedStructureEntry list: {head[:120]!r}")
    if not tail.rstrip().endswith(b"}"):
        raise SystemExit(f"{path.name}: decompressed JSON does not end with '}}': {tail[-80:]!r}")
    if n_entries < MIN_ENTRIES_PER_SHARD or n_abc < n_entries:
        raise SystemExit(f"{path.name}: implausible content entries={n_entries} abc={n_abc}")
    log(f"check_shard=ok name={path.name} bytes={size} json_bytes={total} entries~={n_entries} abc~={n_abc}")
    print(f"SHA256 {digest.hexdigest()}")
    return 0


# ---------------------------------------------------------------- build
def stored(value: float) -> float:
    return struct.unpack("<d", struct.pack("<d", value))[0]


def is_number(v) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def parse_shard_structural(path: Path, digest=None):
    """Return (a, b, c, stats) via entry-by-entry structural JSON decoding."""
    decoder = json.JSONDecoder()
    utf8 = codecs.getincrementaldecoder("utf-8")()
    a, b, c = array("d"), array("d"), array("d")
    stats = {"entries": 0, "sites": 0, "nsites_field_checked": 0}
    buf = ""
    pos = 0
    state = "prefix"
    stream = iter(Bz2Stream(path, digest))
    eof = False

    def more() -> bool:
        nonlocal buf, pos, eof
        try:
            chunk = next(stream)
        except StopIteration:
            if not eof:
                buf = buf[pos:] + utf8.decode(b"", final=True)
                pos = 0
            eof = True
            return False
        buf = buf[pos:] + utf8.decode(chunk)
        pos = 0
        return True

    ws = " \t\r\n"
    while True:
        if state == "prefix":
            while len(buf) - pos < 32 and more():
                pass
            m = re.match(r'\s*\{\s*"entries"\s*:\s*\[', buf[pos:])
            if not m:
                raise SystemExit(f"{path.name}: document does not start with {{\"entries\": [")
            pos += m.end()
            state = "item"
            continue
        # skip whitespace and separators
        while True:
            while pos < len(buf) and buf[pos] in ws:
                pos += 1
            if pos < len(buf):
                break
            if not more():
                raise SystemExit(f"{path.name}: unexpected end inside entries list")
        ch = buf[pos]
        if state == "item":
            if ch == "]" and stats["entries"] == 0:
                raise SystemExit(f"{path.name}: empty entries list")
            if ch != "{":
                raise SystemExit(f"{path.name}: expected entry object at entry {stats['entries']}, got {ch!r}")
            while True:
                try:
                    obj, end = decoder.raw_decode(buf, pos)
                    break
                except json.JSONDecodeError:
                    if not more():
                        raise SystemExit(f"{path.name}: malformed or truncated entry {stats['entries']}")
            pos = end
            handle_entry(path, obj, stats, a, b, c)
            state = "sep"
        elif state == "sep":
            if ch == ",":
                pos += 1
                state = "item"
            elif ch == "]":
                pos += 1
                break
            else:
                raise SystemExit(f"{path.name}: expected ',' or ']' after entry {stats['entries']}, got {ch!r}")
        if pos > READ_CHUNK:
            buf = buf[pos:]
            pos = 0
    # trailing document text after the entries list
    while more():
        pass
    trailing = buf[pos:].strip()
    if not trailing.endswith("}"):
        raise SystemExit(f"{path.name}: document does not close after entries list: {trailing[:120]!r}")
    stats["trailing_chars"] = len(trailing)
    return a, b, c, stats


def handle_entry(path: Path, obj, stats, a, b, c) -> None:
    idx = stats["entries"]
    if not isinstance(obj, dict) or obj.get("@class") != "ComputedStructureEntry":
        raise SystemExit(f"{path.name}: entry {idx} is not a ComputedStructureEntry")
    structure = obj.get("structure")
    if not isinstance(structure, dict) or structure.get("@class") != "Structure":
        raise SystemExit(f"{path.name}: entry {idx} has no pymatgen Structure")
    sites = structure.get("sites")
    if not isinstance(sites, list) or not sites:
        raise SystemExit(f"{path.name}: entry {idx} has no sites")
    for j, site in enumerate(sites):
        abc = site.get("abc") if isinstance(site, dict) else None
        if not isinstance(abc, list) or len(abc) != 3 or not all(is_number(v) for v in abc):
            raise SystemExit(f"{path.name}: entry {idx} site {j} has malformed abc {abc!r}")
        x, y, z = float(abc[0]), float(abc[1]), float(abc[2])
        if not (math.isfinite(x) and math.isfinite(y) and math.isfinite(z)):
            raise SystemExit(f"{path.name}: entry {idx} site {j} has non-finite abc {abc!r}")
        a.append(x)
        b.append(y)
        c.append(z)
    data = obj.get("data")
    if isinstance(data, dict) and "nsites" in data:
        if data["nsites"] != len(sites):
            raise SystemExit(f"{path.name}: entry {idx} data.nsites={data['nsites']} != len(sites)={len(sites)}")
        stats["nsites_field_checked"] += 1
    stats["entries"] += 1
    stats["sites"] += len(sites)


def planar_bytes(a: array, b: array, c: array) -> bytes:
    out = array("d", a)
    out.extend(b)
    out.extend(c)
    if sys.byteorder != "little":
        out.byteswap()
    return out.tobytes()


def value_stats(values) -> dict:
    vals = list(values)
    n = len(vals)
    f32_exact = 0
    special = 0
    for v in vals:
        if struct.unpack("<f", struct.pack("<f", v))[0] == v:
            f32_exact += 1
        if (v * 8.0).is_integer():
            special += 1
    return {
        "min": stored(min(vals)),
        "max": stored(max(vals)),
        "negative_count": sum(1 for v in vals if v < 0.0),
        "ge_one_count": sum(1 for v in vals if v >= 1.0),
        "exact_one_count": sum(1 for v in vals if v == 1.0),
        "outside_unit_count": sum(1 for v in vals if v < 0.0 or v > 1.0),
        "float32_exact_fraction": f32_exact / n,
        "eighths_fraction": special / n,
        "distinct_values": len(set(vals)),
    }


def cmd_build(args: argparse.Namespace) -> int:
    data_root = Path(args.data_root).resolve()
    downloads = Path(args.downloads)
    shards = read_shard_list(Path(args.shards))
    checksums = read_checksums(downloads / "SHA256SUMS")
    series_dir = Path(args.samples_dir) / SERIES_ID
    series_dir.mkdir(parents=True, exist_ok=True)
    for stale in series_dir.glob("*.bin"):
        stale.unlink()
    index_path = Path(args.index)
    index_path.parent.mkdir(parents=True, exist_ok=True)
    stats_path = Path(args.stats)
    stats_path.parent.mkdir(parents=True, exist_ok=True)
    rows, all_stats = [], []
    for name, size in shards:
        src = downloads / name
        if not src.is_file() or src.stat().st_size != size:
            raise SystemExit(f"missing or wrong-sized local shard {src}")
        digest = hashlib.sha256()
        a, b, c, st = parse_shard_structural(src, digest)
        if name not in checksums or digest.hexdigest() != checksums[name]:
            raise SystemExit(f"{name}: SHA-256 differs from download-time record")
        if st["entries"] < MIN_ENTRIES_PER_SHARD:
            raise SystemExit(f"{name}: only {st['entries']} entries")
        payload = planar_bytes(a, b, c)
        n = 3 * st["sites"]
        if len(payload) != 8 * n:
            raise SystemExit(f"{name}: payload size mismatch")
        vs = value_stats(a)
        vs_all = value_stats(list(a) + list(b) + list(c))
        check_domain(name, vs_all, n)
        out = series_dir / (name.split(".")[0] + ".bin")
        out.write_bytes(payload)
        rel = out.resolve().relative_to(data_root).as_posix()
        row = {
            "dataset_id": DATASET_ID,
            "series_id": SERIES_ID,
            "sample_path": rel,
            "numeric_kind": "float",
            "bit_width": 64,
            "float_format": "ieee754",
            "endianness": "little",
            "element_size_bytes": 8,
            "sample_size_bytes": len(payload),
            "value_count": n,
            "sample_layout": "component_planar_a_then_b_then_c",
            "source_shard": name,
            "source_sha256": checksums[name],
            "entry_count": st["entries"],
            "site_count": st["sites"],
            "min": vs_all["min"],
            "max": vs_all["max"],
        }
        rows.append(row)
        all_stats.append({"shard": name, **st, "values": n, **vs_all, "a_component": {k: vs[k] for k in ("float32_exact_fraction", "eighths_fraction")}})
        log(f"built {name}: entries={st['entries']} sites={st['sites']} values={n} min={vs_all['min']} max={vs_all['max']} "
            f"neg={vs_all['negative_count']} eq1={vs_all['exact_one_count']} f32exact={vs_all['float32_exact_fraction']:.4f} "
            f"distinct={vs_all['distinct_values']}")
    with index_path.open("w", encoding="utf-8") as fh:
        for row in rows:
            fh.write(json.dumps(row, sort_keys=True) + "\n")
    total_values = sum(r["value_count"] for r in rows)
    total_bytes = sum(r["sample_size_bytes"] for r in rows)
    stats_path.write_text(json.dumps({"dataset_id": DATASET_ID, "series_id": SERIES_ID, "sample_count": len(rows),
                                      "total_values": total_values, "total_size_bytes": total_bytes,
                                      "shards": all_stats}, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    log(f"build_summary samples={len(rows)} values={total_values} bytes={total_bytes}")
    return 0


def check_domain(name: str, vs: dict, n: int) -> None:
    if vs["min"] < HARD_MIN or vs["max"] > HARD_MAX:
        raise SystemExit(f"{name}: fractional coordinate outside [{HARD_MIN}, {HARD_MAX}]: min={vs['min']} max={vs['max']}")
    if vs["outside_unit_count"] > MAX_OUTSIDE_UNIT_FRACTION * n:
        raise SystemExit(f"{name}: too many values outside [0,1]: {vs['outside_unit_count']} of {n}")
    if vs["distinct_values"] < 1000 or vs["min"] == vs["max"]:
        raise SystemExit(f"{name}: degenerate sample distinct={vs['distinct_values']}")


def read_checksums(path: Path) -> dict[str, str]:
    if not path.is_file():
        raise SystemExit(f"missing download-time checksum file {path}")
    out = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            h, n = line.split()
            out[n.lstrip("*")] = h
    return out


# ---------------------------------------------------------------- verify
SCAN_RE = re.compile(rb'"@class": "ComputedStructureEntry"|"species": \[|"abc": \[([^\]]{0,256})\]')
TOKEN_RE = re.compile(rb"-?\d+(?:\.\d+)?(?:[eE][-+]?\d+)?")
SCAN_OVERLAP = 512


def scan_shard_regex(path: Path, digest=None):
    a, b, c = array("d"), array("d"), array("d")
    counts = {"entries": 0, "species": 0, "abc": 0}

    def take(m) -> None:
        tok = m.group(0)
        if tok.startswith(b'"@class"'):
            counts["entries"] += 1
            return
        if tok.startswith(b'"species"'):
            counts["species"] += 1
            return
        parts = [p.strip() for p in m.group(1).split(b",")]
        if len(parts) != 3 or not all(TOKEN_RE.fullmatch(p) for p in parts):
            raise SystemExit(f"{path.name}: malformed abc token {m.group(0)[:120]!r}")
        a.append(float(parts[0]))
        b.append(float(parts[1]))
        c.append(float(parts[2]))
        counts["abc"] += 1

    carry = b""
    for chunk in Bz2Stream(path, digest):
        buf = carry + chunk
        cut = max(len(buf) - SCAN_OVERLAP, 0)
        keep_from = cut
        for m in SCAN_RE.finditer(buf):
            if m.start() >= cut:
                break
            take(m)
            keep_from = max(keep_from, m.end())
        carry = buf[keep_from:]
    for m in SCAN_RE.finditer(carry):
        take(m)
    return a, b, c, counts


def cmd_verify(args: argparse.Namespace) -> int:
    data_root = Path(args.data_root).resolve()
    downloads = Path(args.downloads)
    shards = read_shard_list(Path(args.shards))
    checksums = read_checksums(downloads / "SHA256SUMS")
    rows = [json.loads(line) for line in Path(args.index).read_text(encoding="utf-8").splitlines() if line.strip()]
    if len(rows) != len(shards):
        raise SystemExit(f"index has {len(rows)} rows, expected {len(shards)}")
    stats = json.loads(Path(args.stats).read_text(encoding="utf-8"))
    by_shard = {s["shard"]: s for s in stats["shards"]}
    series_dir = Path(args.samples_dir) / SERIES_ID
    on_disk = sorted(p.name for p in series_dir.glob("*"))
    expected_files = sorted(n.split(".")[0] + ".bin" for n, _ in shards)
    if on_disk != expected_files:
        raise SystemExit(f"sample directory content mismatch: {on_disk[:5]}... vs {expected_files[:5]}...")
    total_values = total_bytes = 0
    payload_hashes = set()
    for (name, size), row in zip(shards, rows):
        src = downloads / name
        if row.get("source_shard") != name:
            raise SystemExit(f"index order mismatch: {row.get('source_shard')} vs {name}")
        if not src.is_file() or src.stat().st_size != size:
            raise SystemExit(f"missing or wrong-sized local shard {src}")
        digest = hashlib.sha256()
        a, b, c, counts = scan_shard_regex(src, digest)
        if digest.hexdigest() != checksums.get(name) or digest.hexdigest() != row.get("source_sha256"):
            raise SystemExit(f"{name}: SHA-256 mismatch against download-time record")
        if not (counts["abc"] == counts["species"] == row["site_count"] == by_shard[name]["sites"]):
            raise SystemExit(f"{name}: site count mismatch regex abc={counts['abc']} species={counts['species']} "
                             f"index={row['site_count']} stats={by_shard[name]['sites']}")
        if not (counts["entries"] == row["entry_count"] == by_shard[name]["entries"]):
            raise SystemExit(f"{name}: entry count mismatch regex={counts['entries']} index={row['entry_count']}")
        expected = planar_bytes(a, b, c)
        sample = data_root / row["sample_path"]
        actual = sample.read_bytes()
        n = 3 * counts["abc"]
        for key, want in (("dataset_id", DATASET_ID), ("series_id", SERIES_ID), ("numeric_kind", "float"),
                          ("bit_width", 64), ("endianness", "little"), ("element_size_bytes", 8),
                          ("float_format", "ieee754"), ("value_count", n), ("sample_size_bytes", 8 * n)):
            if row.get(key) != want:
                raise SystemExit(f"{name}: index field {key}={row.get(key)!r} expected {want!r}")
        if len(actual) != len(expected) or actual != expected:
            raise SystemExit(f"{name}: sample bytes differ from independent regex re-derivation")
        stored_vals = array("d")
        stored_vals.frombytes(actual)
        if sys.byteorder != "little":
            stored_vals.byteswap()
        if not all(math.isfinite(v) for v in stored_vals):
            raise SystemExit(f"{name}: non-finite stored value")
        vmin, vmax = min(stored_vals), max(stored_vals)
        if vmin != row["min"] or vmax != row["max"]:
            raise SystemExit(f"{name}: index min/max {row['min']},{row['max']} != stored {vmin},{vmax}")
        vs = {
            "min": vmin, "max": vmax,
            "outside_unit_count": sum(1 for v in stored_vals if v < 0.0 or v > 1.0),
            "distinct_values": len(set(stored_vals)),
        }
        check_domain(name, vs, n)
        # each component block must itself be non-constant
        third = n // 3
        for k in range(3):
            block = stored_vals[k * third:(k + 1) * third]
            if min(block) == max(block):
                raise SystemExit(f"{name}: component block {k} is constant")
        h = hashlib.sha256(actual).hexdigest()
        if h in payload_hashes:
            raise SystemExit(f"{name}: duplicate sample payload")
        payload_hashes.add(h)
        total_values += n
        total_bytes += len(actual)
        log(f"verified {name}: entries={counts['entries']} sites={counts['abc']} values={n} "
            f"min={vmin} max={vmax} outside_unit={vs['outside_unit_count']} distinct={vs['distinct_values']}")
    if total_values != stats["total_values"] or total_bytes != stats["total_size_bytes"]:
        raise SystemExit("totals differ from build stats")
    if args.manifest:
        import tomllib
        man = tomllib.loads(Path(args.manifest).read_text(encoding="utf-8"))
        ser = [s for s in man["series"] if s["id"] == SERIES_ID][0]
        if ser["sample_count"] != len(rows) or ser["total_size_bytes"] != total_bytes:
            raise SystemExit(f"manifest sample_count/total_size_bytes {ser['sample_count']}/{ser['total_size_bytes']} "
                             f"!= realized {len(rows)}/{total_bytes}")
    log(f"verify_summary samples={len(rows)} values={total_values} bytes={total_bytes}")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("check-shard")
    p.add_argument("path")
    p.add_argument("size", type=int)
    for name in ("build", "verify"):
        p = sub.add_parser(name)
        p.add_argument("--shards", required=True)
        p.add_argument("--downloads", required=True)
        p.add_argument("--samples-dir", required=True)
        p.add_argument("--index", required=True)
        p.add_argument("--stats", required=True)
        p.add_argument("--data-root", required=True)
        if name == "verify":
            p.add_argument("--manifest", default="")
    args = ap.parse_args()
    return {"check-shard": cmd_check_shard, "build": cmd_build, "verify": cmd_verify}[args.cmd](args)


if __name__ == "__main__":
    raise SystemExit(main())
