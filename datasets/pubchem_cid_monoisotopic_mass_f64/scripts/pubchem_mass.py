#!/usr/bin/env python3
"""PubChem CID-Mass monoisotopic-mass extraction (pure standard library).

Source: PubChem Compound Monthly snapshot 2026-12-01, Extras/CID-Mass.gz, a
gzipped text table with one line per live compound:

    CID <TAB> molecular formula <TAB> monoisotopic mass <TAB> exact mass

The recipe downloads a pinned leading byte-range prefix of the gzip member and
decodes it with zlib (truncated tail tolerated: only complete lines are used,
and only 500,000-CID blocks proven complete by a later CID are emitted).

Subcommands:
  validate-prefix  semantic validation of the downloaded prefix (download.sh)
  build            emit one little-endian float64 sample per complete block
  verify           independently re-derive and check every sample and the index
"""

from __future__ import annotations

import argparse
import array
import hashlib
import json
import math
import re
import struct
import sys
import zlib
from pathlib import Path

DATASET_ID = "pubchem_cid_monoisotopic_mass_f64"
SERIES_ID = "pubchem_monoisotopic_mass_da_f64"
BLOCK = 500_000
MIN_BLOCK_VALUES = 1_000
FIRST_LINE = b"1\tC9H17NO4\t203.11575802\t203.11575802"
CHUNK = 1 << 20

# Most-abundant-isotope masses (Da) used only for the formula consistency
# check; rows whose formula has other elements are not checked.
ISOTOPE_MASS = {
    "H": 1.00782503207, "C": 12.0, "N": 14.0030740048, "O": 15.99491461956,
    "S": 31.97207100, "P": 30.97376163, "F": 18.99840322, "Cl": 34.96885268,
    "Br": 78.9183371, "I": 126.904473, "Si": 27.9769265325, "B": 11.0093054,
    "Se": 79.9165213, "Na": 22.9897692809, "K": 38.96370668,
}
FORMULA_TOKEN = re.compile(r"([A-Z][a-z]?)(\d*)")
CHARGE_SUFFIX = re.compile(r"[+-]\d*$")
FORMULA_CHECK_MODULUS = 31  # check rows whose CID % 31 == 0
FORMULA_TOL = 1e-4
FORMULA_MIN_AGREEMENT = 0.98
FORMULA_MIN_CHECKED = 1000
MEDIAN_FLOOR = 1_000


def block_name(b: int) -> str:
    return f"Compound_{b * BLOCK + 1:09d}_{(b + 1) * BLOCK:09d}"


def iter_gzip_prefix_lines(path: Path):
    """Yield complete lines (without newline) from a possibly truncated gzip.

    Handles multi-member gzip. The incomplete trailing line of a truncated
    prefix is never yielded. Returns (via StopIteration value) a dict with
    'truncated' and 'compressed_bytes'.
    """
    d = zlib.decompressobj(16 + zlib.MAX_WBITS)
    pending = b""
    members = 1
    with path.open("rb") as fh:
        while True:
            raw = fh.read(CHUNK)
            if not raw:
                break
            while raw:
                if d.eof:
                    d = zlib.decompressobj(16 + zlib.MAX_WBITS)
                    members += 1
                out = d.decompress(raw)
                raw = d.unused_data if d.eof else b""
                if out:
                    parts = (pending + out).split(b"\n")
                    pending = parts.pop()
                    yield from parts
    truncated = not d.eof
    if not truncated and pending:
        yield pending
        pending = b""
    return {"truncated": truncated, "members": members, "dropped_tail_bytes": len(pending)}


def formula_mass(formula: str):
    core = CHARGE_SUFFIX.sub("", formula)
    parts = FORMULA_TOKEN.findall(core)
    if not parts or "".join(e + n for e, n in parts) != core:
        return None
    total = 0.0
    for el, n in parts:
        m = ISOTOPE_MASS.get(el)
        if m is None:
            return None
        total += m * (int(n) if n else 1)
    return total


class Scan:
    """Single pass over the prefix collecting per-block float64 arrays."""

    def __init__(self, keep_values: bool):
        self.keep_values = keep_values
        self.blocks: dict[int, array.array] = {}
        self.block_cids: dict[int, list[int]] = {}
        self.block_skipped: dict[int, int] = {}
        self.rows = 0
        self.last_cid = 0
        self.empty_mass = 0
        self.unparsable_mass = 0
        self.nonpositive_or_nonfinite = 0
        self.formula_checked = 0
        self.formula_agree = 0
        self.formula_unchecked = 0
        self.first_line = None
        self.stream_info = None

    def run(self, path: Path):
        gen = iter_gzip_prefix_lines(path)
        try:
            while True:
                line = next(gen)
                self.consume(line)
        except StopIteration as stop:
            self.stream_info = stop.value
        return self

    def consume(self, line: bytes):
        if self.first_line is None:
            self.first_line = line
        fields = line.split(b"\t")
        if len(fields) != 4:
            raise SystemExit(f"malformed row (fields={len(fields)}) after CID {self.last_cid}: {line[:120]!r}")
        try:
            cid = int(fields[0])
        except ValueError:
            raise SystemExit(f"non-integer CID after CID {self.last_cid}: {line[:120]!r}")
        if cid <= self.last_cid:
            raise SystemExit(f"CIDs not strictly increasing: {cid} after {self.last_cid}")
        self.last_cid = cid
        self.rows += 1
        b = (cid - 1) // BLOCK
        txt = fields[2]
        if not txt:
            self.empty_mass += 1
            self.block_skipped[b] = self.block_skipped.get(b, 0) + 1
            return
        try:
            v = float(txt)
        except ValueError:
            self.unparsable_mass += 1
            self.block_skipped[b] = self.block_skipped.get(b, 0) + 1
            return
        if not math.isfinite(v) or v <= 0.0:
            self.nonpositive_or_nonfinite += 1
            self.block_skipped[b] = self.block_skipped.get(b, 0) + 1
            return
        if cid % FORMULA_CHECK_MODULUS == 0:
            fm = formula_mass(fields[1].decode("ascii", "replace"))
            if fm is None:
                self.formula_unchecked += 1
            else:
                self.formula_checked += 1
                if abs(fm - v) < FORMULA_TOL:
                    self.formula_agree += 1
        arr = self.blocks.get(b)
        if arr is None:
            arr = self.blocks[b] = array.array("d")
            self.block_cids[b] = [cid, cid]
        arr.append(v)
        self.block_cids[b][1] = cid

    def complete_blocks(self):
        """Blocks proven complete: a later CID (in a later block) was parsed."""
        last_block = (self.last_cid - 1) // BLOCK
        if self.stream_info and not self.stream_info.get("truncated", True):
            last_block += 1  # whole file decoded: the final block is complete too
        return sorted(b for b in self.blocks if b < last_block)

    def formula_agreement(self):
        return self.formula_agree / self.formula_checked if self.formula_checked else 0.0


def common_checks(scan: Scan, min_blocks: int):
    if scan.first_line != FIRST_LINE:
        raise SystemExit(f"unexpected first row {scan.first_line!r}; expected {FIRST_LINE!r}")
    if scan.formula_checked < FORMULA_MIN_CHECKED:
        raise SystemExit(f"too few formula-checkable rows: {scan.formula_checked}")
    agree = scan.formula_agreement()
    if agree < FORMULA_MIN_AGREEMENT:
        raise SystemExit(f"monoisotopic mass disagrees with formula too often: agreement={agree:.5f}")
    complete = scan.complete_blocks()
    if len(complete) < min_blocks:
        raise SystemExit(f"prefix covers only {len(complete)} complete 500k-CID blocks (< {min_blocks})")
    return complete


def to_le_bytes(arr: array.array) -> bytes:
    if sys.byteorder != "little":
        arr = array.array("d", arr)
        arr.byteswap()
    return arr.tobytes()


def cmd_validate_prefix(args):
    scan = Scan(keep_values=False).run(Path(args.prefix))
    complete = common_checks(scan, args.min_blocks)
    info = scan.stream_info or {}
    print(f"prefix_rows={scan.rows} last_complete_line_cid={scan.last_cid} truncated={info.get('truncated')} members={info.get('members')}")
    print(f"complete_blocks={len(complete)} first={block_name(complete[0])} last={block_name(complete[-1])}")
    print(f"empty_mass={scan.empty_mass} unparsable_mass={scan.unparsable_mass} nonpositive_or_nonfinite={scan.nonpositive_or_nonfinite}")
    print(f"formula_checked={scan.formula_checked} formula_agreement={scan.formula_agreement():.5f}")
    print("prefix_validation=ok")


def cmd_build(args):
    data_root = Path(args.data_root)
    samples_dir = Path(args.samples_dir) / SERIES_ID
    index_path = Path(args.index)
    stats_path = Path(args.stats)
    scan = Scan(keep_values=True).run(Path(args.prefix))
    complete = common_checks(scan, args.min_blocks)

    samples_dir.mkdir(parents=True, exist_ok=True)
    for old in samples_dir.glob("*.bin"):
        old.unlink()
    index_path.parent.mkdir(parents=True, exist_ok=True)
    stats_path.parent.mkdir(parents=True, exist_ok=True)

    rows = []
    small_blocks = []
    total_bytes = 0
    total_values = 0
    max_bytes = args.max_primary_bytes
    for b in complete:
        arr = scan.blocks[b]
        n = len(arr)
        if n < MIN_BLOCK_VALUES:
            small_blocks.append({"block": block_name(b), "values": n})
            continue
        payload = to_le_bytes(arr)
        if total_bytes + len(payload) > max_bytes:
            print(f"primary cap reached before {block_name(b)}; stopping")
            break
        if min(arr) == max(arr):
            raise SystemExit(f"constant block {block_name(b)}")
        out = samples_dir / f"{block_name(b)}.bin"
        out.write_bytes(payload)
        stored = struct.unpack(f"<{n}d", payload)
        rows.append({
            "dataset_id": DATASET_ID,
            "series_id": SERIES_ID,
            "sample_path": str(out.relative_to(data_root)),
            "numeric_kind": "float",
            "bit_width": 64,
            "float_format": "ieee754",
            "endianness": "little",
            "element_size_bytes": 8,
            "sample_size_bytes": len(payload),
            "value_count": n,
            "natural_record": block_name(b),
            "cid_range": [b * BLOCK + 1, (b + 1) * BLOCK],
            "first_cid": scan.block_cids[b][0],
            "last_cid": scan.block_cids[b][1],
            "skipped_rows": scan.block_skipped.get(b, 0),
            "min": min(stored),
            "max": max(stored),
            "distinct_values": len(set(stored)),
            "sha256": hashlib.sha256(payload).hexdigest(),
        })
        total_bytes += len(payload)
        total_values += n

    with index_path.open("w", encoding="utf-8") as fh:
        for r in rows:
            fh.write(json.dumps(r, sort_keys=True) + "\n")

    counts = sorted(r["value_count"] for r in rows)
    agg = hashlib.sha256("".join(r["sha256"] for r in rows).encode()).hexdigest()
    stats = {
        "dataset_id": DATASET_ID,
        "series_id": SERIES_ID,
        "prefix_bytes": Path(args.prefix).stat().st_size,
        "prefix_rows": scan.rows,
        "last_complete_line_cid": scan.last_cid,
        "stream": scan.stream_info,
        "complete_blocks": len(complete),
        "emitted_blocks": len(rows),
        "small_blocks_skipped": small_blocks,
        "empty_mass_rows": scan.empty_mass,
        "unparsable_mass_rows": scan.unparsable_mass,
        "nonpositive_or_nonfinite_rows": scan.nonpositive_or_nonfinite,
        "formula_checked": scan.formula_checked,
        "formula_agreement": scan.formula_agreement(),
        "formula_unchecked": scan.formula_unchecked,
        "total_values": total_values,
        "total_bytes": total_bytes,
        "median_values": counts[len(counts) // 2] if counts else 0,
        "min_block_values": counts[0] if counts else 0,
        "max_block_values": counts[-1] if counts else 0,
        "first_block": rows[0]["natural_record"] if rows else None,
        "last_block": rows[-1]["natural_record"] if rows else None,
        "aggregate_sha256": agg,
    }
    stats_path.write_text(json.dumps(stats, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    for k in ("prefix_rows", "complete_blocks", "emitted_blocks", "total_values", "total_bytes",
              "median_values", "min_block_values", "max_block_values", "first_block", "last_block",
              "empty_mass_rows", "unparsable_mass_rows", "nonpositive_or_nonfinite_rows",
              "formula_checked", "formula_agreement", "aggregate_sha256"):
        print(f"{k}={stats[k]}")
    print(f"small_blocks_skipped={len(small_blocks)}")
    if not rows:
        raise SystemExit("no samples emitted")


# ----------------------------------------------------------------- verify ---

def verify_reparse(prefix: Path):
    """Independent re-derivation: own decompression loop, own row parsing.

    Returns {block: (bytes, first_cid, last_cid, skipped)} for every block seen
    and the last complete-line CID.
    """
    d = zlib.decompressobj(wbits=31)
    tail = b""
    last = 0
    cur_block = None
    cur = bytearray()
    cur_first = cur_last = 0
    skipped = {}
    blocks = {}
    pack = struct.Struct("<d").pack

    def handle(line: bytes):
        nonlocal last, cur_block, cur, cur_first, cur_last
        cid_s, _formula, mono, _exact = line.split(b"\t")
        cid = int(cid_s)
        if cid <= last:
            raise SystemExit(f"verify: non-increasing CID {cid}")
        last = cid
        b = (cid - 1) // BLOCK
        if b != cur_block:
            if cur_block is not None and cur:
                blocks[cur_block] = (bytes(cur), cur_first, cur_last)
            cur_block = b
            cur = bytearray()
            cur_first = 0
        try:
            v = float(mono) if mono else None
        except ValueError:
            v = None
        if v is None or not (v > 0.0) or v == float("inf"):
            skipped[b] = skipped.get(b, 0) + 1
            return
        if not cur:
            cur_first = cid
        cur_last = cid
        cur += pack(v)

    with prefix.open("rb") as fh:
        for raw in iter(lambda: fh.read(4 * CHUNK), b""):
            while raw:
                if d.eof:
                    d = zlib.decompressobj(wbits=31)
                text = tail + d.decompress(raw)
                raw = d.unused_data if d.eof else b""
                lines = text.split(b"\n")
                tail = lines[-1]
                for ln in lines[:-1]:
                    handle(ln)
    if d.eof and tail:
        handle(tail)
    if cur_block is not None and cur:
        blocks[cur_block] = (bytes(cur), cur_first, cur_last)
    return blocks, last, skipped, d.eof


def cmd_verify(args):
    data_root = Path(args.data_root)
    index_path = Path(args.index)
    stats = json.loads(Path(args.stats).read_text(encoding="utf-8"))
    rows = [json.loads(l) for l in index_path.read_text(encoding="utf-8").splitlines() if l.strip()]
    if not rows:
        raise SystemExit("verify: empty index")

    blocks, last_cid, skipped, whole = verify_reparse(Path(args.prefix))
    last_block = (last_cid - 1) // BLOCK + (1 if whole else 0)
    expected = [b for b in sorted(blocks) if b < last_block and len(blocks[b][0]) // 8 >= MIN_BLOCK_VALUES]

    required = {"dataset_id", "series_id", "sample_path", "numeric_kind", "bit_width", "endianness",
                "element_size_bytes", "sample_size_bytes", "value_count", "float_format"}
    names = [r.get("natural_record") for r in rows]
    if names != [block_name(b) for b in expected[: len(rows)]]:
        raise SystemExit("verify: emitted blocks are not the leading complete blocks of the prefix")
    if len(rows) < len(expected):
        cap_used = sum(r["sample_size_bytes"] for r in rows) + len(blocks[expected[len(rows)]][0])
        if cap_used <= args.max_primary_bytes:
            raise SystemExit("verify: complete blocks were dropped without hitting the primary cap")

    seen_files = set()
    total_bytes = total_values = 0
    global_min = math.inf
    global_max = -math.inf
    for r, b in zip(rows, expected):
        missing = required - r.keys()
        if missing:
            raise SystemExit(f"verify: index row missing {sorted(missing)}")
        if (r["dataset_id"], r["series_id"], r["numeric_kind"], r["bit_width"], r["endianness"],
                r["element_size_bytes"], r["float_format"]) != (DATASET_ID, SERIES_ID, "float", 64, "little", 8, "ieee754"):
            raise SystemExit(f"verify: bad index metadata for {r['natural_record']}")
        path = data_root / r["sample_path"]
        payload = path.read_bytes()
        ref, first, last = blocks[b]
        if payload != ref:
            raise SystemExit(f"verify: sample bytes differ from re-derived block {block_name(b)}")
        n = len(payload) // 8
        if len(payload) != r["sample_size_bytes"] or n != r["value_count"] or len(payload) % 8:
            raise SystemExit(f"verify: size/count mismatch for {block_name(b)}")
        if hashlib.sha256(payload).hexdigest() != r["sha256"]:
            raise SystemExit(f"verify: sha256 mismatch for {block_name(b)}")
        vals = struct.unpack(f"<{n}d", payload)
        lo, hi = min(vals), max(vals)
        if lo != r["min"] or hi != r["max"]:
            raise SystemExit(f"verify: min/max mismatch for {block_name(b)}")
        if not all(math.isfinite(x) and x > 0 for x in (lo, hi)):
            raise SystemExit(f"verify: non-finite/non-positive values in {block_name(b)}")
        distinct = len(set(vals))
        if distinct != r["distinct_values"] or distinct < 2 or distinct < n // 100:
            raise SystemExit(f"verify: degenerate or mismatched distinct count in {block_name(b)} ({distinct}/{n})")
        if first != r["first_cid"] or last != r["last_cid"] or skipped.get(b, 0) != r["skipped_rows"]:
            raise SystemExit(f"verify: CID bookkeeping mismatch for {block_name(b)}")
        if not (r["cid_range"][0] <= first <= last <= r["cid_range"][1]):
            raise SystemExit(f"verify: CIDs outside block range for {block_name(b)}")
        seen_files.add(path.resolve())
        total_bytes += len(payload)
        total_values += n
        global_min = min(global_min, lo)
        global_max = max(global_max, hi)

    on_disk = {p.resolve() for p in (Path(args.samples_dir) / SERIES_ID).glob("*")}
    if on_disk != seen_files:
        raise SystemExit(f"verify: stray or missing sample files ({len(on_disk)} on disk vs {len(seen_files)} indexed)")
    counts = sorted(r["value_count"] for r in rows)
    median = counts[len(counts) // 2]
    if total_values < 10_000 or median < MEDIAN_FLOOR:
        raise SystemExit("verify: below acceptance floor")
    if total_bytes > 1_000_000_000:
        raise SystemExit("verify: primary output exceeds 1 GB")
    if total_bytes != stats["total_bytes"] or total_values != stats["total_values"]:
        raise SystemExit("verify: totals disagree with ingest stats")
    agg = hashlib.sha256("".join(r["sha256"] for r in rows).encode()).hexdigest()
    if agg != stats["aggregate_sha256"]:
        raise SystemExit("verify: aggregate hash mismatch")
    if args.expect_samples and len(rows) != args.expect_samples:
        raise SystemExit(f"verify: sample count {len(rows)} != manifest {args.expect_samples}")
    if args.expect_bytes and total_bytes != args.expect_bytes:
        raise SystemExit(f"verify: total bytes {total_bytes} != manifest {args.expect_bytes}")
    if stats["formula_agreement"] < FORMULA_MIN_AGREEMENT:
        raise SystemExit("verify: formula agreement below threshold")
    print(f"verified_samples={len(rows)} total_values={total_values} total_bytes={total_bytes}")
    print(f"median_values={median} min_values={counts[0]} max_values={counts[-1]}")
    print(f"value_range_da=[{global_min!r}, {global_max!r}] aggregate_sha256={agg}")
    print("verify=ok")


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    sub = ap.add_subparsers(dest="cmd", required=True)
    v = sub.add_parser("validate-prefix")
    v.add_argument("--prefix", required=True)
    v.add_argument("--min-blocks", type=int, default=50)
    for name in ("build", "verify"):
        p = sub.add_parser(name)
        p.add_argument("--prefix", required=True)
        p.add_argument("--samples-dir", required=True)
        p.add_argument("--index", required=True)
        p.add_argument("--stats", required=True)
        p.add_argument("--data-root", required=True)
        p.add_argument("--min-blocks", type=int, default=50)
        p.add_argument("--max-primary-bytes", type=int, default=1_000_000_000)
        if name == "verify":
            p.add_argument("--expect-samples", type=int, default=0)
            p.add_argument("--expect-bytes", type=int, default=0)
    args = ap.parse_args(argv)
    {"validate-prefix": cmd_validate_prefix, "build": cmd_build, "verify": cmd_verify}[args.cmd](args)


if __name__ == "__main__":
    main()
