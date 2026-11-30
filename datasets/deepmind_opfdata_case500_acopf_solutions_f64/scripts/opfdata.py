#!/usr/bin/env python3
"""Build / verify the DeepMind OPFData (GridOpt) case500_goc AC-OPF solution recipe.

Input: a fixed-length byte-range PREFIX of the pinned GCS object
dataset_release_1/pglib_opf_case500_goc_0.tar.gz (generation 1713959852406713).
The prefix is NOT a complete gzip stream: it is inflated incrementally and the
tar member that is cut by the prefix end is dropped.

Subcommands
  check-prefix  semantic check used by download.sh (gzip + tar + first example JSON)
  build         custom streaming ustar walker (pax 'x'/'g' and GNU 'L' aware)
  verify        independent re-derivation via the stdlib tarfile stream reader,
                byte-exact comparison against the emitted samples and the index

Pure standard library.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import re
import statistics
import struct
import sys
import tarfile
import zlib
from pathlib import Path

DATASET_ID = "deepmind_opfdata_case500_acopf_solutions_f64"
PREFIX_BYTES = 335_000_000
# Pinned from the first download (2026-11-30): sha256 of the 335,000,000-byte prefix
# and the number of complete example members it holds (tail member dropped).
PREFIX_SHA256 = "ed294fcaa7a3233a7d8867b8ade0b9ca900bec0d8b65d4c68297ca0cea5e4cc8"
EXPECTED_COMPLETE_EXAMPLES = 4175
TARGET_EXAMPLES = 3900

N_BUS = 500
N_AC_LINE = 536
N_TRANSFORMER = 192
BUS_VALUES = N_BUS * 2
BRANCH_VALUES = (N_AC_LINE + N_TRANSFORMER) * 4
BUS_SERIES = "bus_voltage_angle_magnitude_f64"
BRANCH_SERIES = "branch_power_flow_f64"

MEMBER_RE = re.compile(r"^gridopt-dataset-tmp/dataset_release_1/pglib_opf_case500_goc/group_0/example_(\d+)\.json$")
DIR_NAME = "gridopt-dataset-tmp/dataset_release_1/pglib_opf_case500_goc/group_0/"

# Skip policy (identical in build and verify): the release publishes only
# solved instances and carries no solver status flag; metadata holds only the
# objective. An instance is skipped (not emitted) when the objective is missing,
# non-finite or <= 0, when any emitted solution value is non-finite or
# non-numeric, or when any bus vm lies outside its own grid [vmin, vmax] bounds
# by more than VM_BOUND_TOL. More than MAX_SKIP_FRACTION skips is fatal.
VM_BOUND_TOL = 1e-4
MAX_SKIP_FRACTION = 0.01

# Near-duplicate policy over consecutive emitted instances.
PAIR_MIN_BRANCH_RELDIFF = 0.02
MEDIAN_MIN_BRANCH_RELDIFF = 0.05
PAIR_MIN_VA_RELDIFF = 0.002
MAX_IDENTICAL_FRACTION = 0.10

CHUNK = 1 << 20


class Fatal(Exception):
    pass


def _nan_constant(_token):
    return float("nan")


def parse_example(payload: bytes) -> dict:
    try:
        return json.loads(payload, parse_constant=_nan_constant)
    except (ValueError, UnicodeDecodeError) as exc:
        raise Fatal(f"complete member is not valid JSON: {exc}") from exc


def _matrix(obj, rows, cols, what):
    if not isinstance(obj, list) or len(obj) != rows:
        raise Fatal(f"{what}: expected {rows} rows, got {len(obj) if isinstance(obj, list) else type(obj).__name__}")
    for row in obj:
        if not isinstance(row, list) or len(row) != cols:
            raise Fatal(f"{what}: row width != {cols}")
    return obj


def topology(ex: dict) -> tuple:
    """Grid topology that must be identical in every instance (homogeneity)."""
    g = ex["grid"]["edges"]
    s = ex["solution"]["edges"]
    topo = (
        tuple(g["ac_line"]["senders"]), tuple(g["ac_line"]["receivers"]),
        tuple(g["transformer"]["senders"]), tuple(g["transformer"]["receivers"]),
    )
    sol = (
        tuple(s["ac_line"]["senders"]), tuple(s["ac_line"]["receivers"]),
        tuple(s["transformer"]["senders"]), tuple(s["transformer"]["receivers"]),
    )
    if topo != sol:
        raise Fatal("solution edge senders/receivers differ from grid edge senders/receivers")
    if len(topo[0]) != N_AC_LINE or len(topo[2]) != N_TRANSFORMER:
        raise Fatal("unexpected edge counts")
    return topo


def extract(ex: dict) -> tuple[list[float] | None, list[float] | None, dict]:
    """Return (bus_values, branch_values, status). Values are None when skipped.

    Structural deviations are fatal; solution-quality failures are skips.
    """
    for key in ("grid", "solution", "metadata"):
        if key not in ex:
            raise Fatal(f"missing top-level key {key}")
    sol = ex["solution"]
    bus = _matrix(sol["nodes"]["bus"], N_BUS, 2, "solution.nodes.bus")
    ac = _matrix(sol["edges"]["ac_line"]["features"], N_AC_LINE, 4, "solution.edges.ac_line.features")
    tr = _matrix(sol["edges"]["transformer"]["features"], N_TRANSFORMER, 4, "solution.edges.transformer.features")
    gbus = _matrix(ex["grid"]["nodes"]["bus"], N_BUS, 4, "grid.nodes.bus")
    status = {"objective": None, "reason": "ok", "vm_bound_violation": 0.0}
    obj = ex["metadata"].get("objective")
    if isinstance(obj, bool) or not isinstance(obj, (int, float)) or not math.isfinite(obj) or obj <= 0:
        status["reason"] = "objective_missing_or_invalid"
        status["objective"] = obj if isinstance(obj, (int, float)) and not isinstance(obj, bool) and math.isfinite(obj) else None
        return None, None, status
    status["objective"] = float(obj)
    bus_vals: list[float] = []
    for row in bus:
        bus_vals.extend(row)
    branch_vals: list[float] = []
    for row in ac:
        branch_vals.extend(row)
    for row in tr:
        branch_vals.extend(row)
    for v in bus_vals + branch_vals:
        if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v):
            status["reason"] = "non_finite_solution_value"
            return None, None, status
    worst = 0.0
    for (va, vm), g in zip(bus, gbus):
        vmin, vmax = g[2], g[3]
        worst = max(worst, vmin - vm, vm - vmax)
    status["vm_bound_violation"] = worst
    if worst > VM_BOUND_TOL:
        status["reason"] = "vm_outside_bounds"
        return None, None, status
    return [float(v) for v in bus_vals], [float(v) for v in branch_vals], status


def pack(values: list[float]) -> bytes:
    return struct.pack("<%dd" % len(values), *values)


def reldiff_median(a: list[float], b: list[float]) -> float:
    rel = []
    for p, q in zip(a, b):
        den = max(abs(p), abs(q))
        rel.append(0.0 if den < 1e-12 else abs(p - q) / den)
    return statistics.median(rel)


def check_pairs(prev_bus, prev_br, bus, br, pair_stats):
    br_rd = reldiff_median(prev_br, br)
    va_rd = reldiff_median(prev_bus[0::2], bus[0::2])
    ident = sum(1 for p, q in zip(prev_bus + prev_br, bus + br) if p == q) / (len(bus) + len(br))
    if br_rd < PAIR_MIN_BRANCH_RELDIFF:
        raise Fatal(f"near-duplicate consecutive instances: branch median reldiff {br_rd:.4f}")
    if va_rd < PAIR_MIN_VA_RELDIFF:
        raise Fatal(f"near-duplicate consecutive instances: va median reldiff {va_rd:.5f}")
    if ident > MAX_IDENTICAL_FRACTION:
        raise Fatal(f"near-duplicate consecutive instances: identical-value fraction {ident:.3f}")
    pair_stats["branch"].append(br_rd)
    pair_stats["va"].append(va_rd)
    pair_stats["identical"].append(ident)


def finish_pairs(pair_stats) -> dict:
    if not pair_stats["branch"]:
        raise Fatal("no consecutive pairs")
    med = statistics.median(pair_stats["branch"])
    if med < MEDIAN_MIN_BRANCH_RELDIFF:
        raise Fatal(f"median consecutive branch reldiff {med:.4f} < {MEDIAN_MIN_BRANCH_RELDIFF}")
    return {
        "branch_reldiff_min": min(pair_stats["branch"]),
        "branch_reldiff_median": med,
        "va_reldiff_min": min(pair_stats["va"]),
        "va_reldiff_median": statistics.median(pair_stats["va"]),
        "identical_fraction_max": max(pair_stats["identical"]),
    }


# --------------------------------------------------------------------------
# Build path: custom streaming ustar walker over an incremental zlib inflate.
# --------------------------------------------------------------------------

def _octal(field: bytes) -> int:
    field = field.rstrip(b"\0 ").lstrip(b" ")
    if not field:
        return 0
    if field[0] & 0x80:  # GNU base-256
        return int.from_bytes(field, "big") & ~(0x80 << (8 * (len(field) - 1)))
    return int(field, 8)


def _checksum_ok(header: bytes) -> bool:
    stored = _octal(header[148:156])
    calc = sum(header[:148]) + 8 * 32 + sum(header[156:])
    return stored == calc


def _parse_pax(data: bytes) -> dict:
    out = {}
    pos = 0
    while pos < len(data):
        sp = data.index(b" ", pos)
        length = int(data[pos:sp])
        rec = data[sp + 1: pos + length - 1]
        key, _, value = rec.partition(b"=")
        out[key.decode("utf-8")] = value.decode("utf-8")
        pos += length
    return out


class InflateReader:
    """Byte reader over a (possibly truncated) gzip stream."""

    def __init__(self, path: Path):
        self.fh = open(path, "rb")
        self.dec = zlib.decompressobj(31)
        self.buf = bytearray()
        self.eof = False
        self.compressed_read = 0

    def _fill(self, need: int) -> None:
        while len(self.buf) < need and not self.eof:
            chunk = self.fh.read(CHUNK)
            if not chunk:
                self.buf += self.dec.flush() if self.dec.eof else b""
                self.eof = True
                break
            self.compressed_read += len(chunk)
            self.buf += self.dec.decompress(chunk)
            if self.dec.eof:
                self.eof = True

    def read(self, n: int) -> bytes | None:
        """Return exactly n bytes or None when the stream ends first."""
        self._fill(n)
        if len(self.buf) < n:
            return None
        out = bytes(self.buf[:n])
        del self.buf[:n]
        return out

    def close(self):
        self.fh.close()


def walk_members(path: Path):
    """Yield ('file', name, payload) for each complete regular member, then
    ('end', reason, info) once. Handles pax ('x','g') and GNU 'L'/'K' headers."""
    rd = InflateReader(path)
    pending_name = None
    try:
        while True:
            header = rd.read(512)
            if header is None:
                yield ("end", "truncated_header", None)
                return
            if header == b"\0" * 512:
                yield ("end", "zero_block", None)
                return
            if not _checksum_ok(header):
                raise Fatal("tar header checksum mismatch")
            magic = header[257:263]
            if magic not in (b"ustar\x00", b"ustar "):
                raise Fatal(f"unexpected tar magic {magic!r}")
            size = _octal(header[124:136])
            typ = header[156:157]
            name = header[0:100].split(b"\0", 1)[0].decode("utf-8")
            prefix = header[345:500].split(b"\0", 1)[0].decode("utf-8") if magic == b"ustar\x00" else ""
            if prefix:
                name = prefix + "/" + name
            padded = (size + 511) // 512 * 512
            data = rd.read(padded) if padded else b""
            if data is None:
                yield ("end", "truncated_member", pending_name or name)
                return
            payload = data[:size]
            if typ == b"x":
                pax = _parse_pax(payload)
                if "path" in pax:
                    pending_name = pax["path"]
                continue
            if typ == b"g":
                continue
            if typ == b"L":
                pending_name = payload.split(b"\0", 1)[0].decode("utf-8")
                continue
            if typ == b"K":
                continue
            if pending_name is not None:
                name = pending_name
                pending_name = None
            if typ in (b"0", b"\0", b"7"):
                yield ("file", name, payload)
            elif typ == b"5":
                yield ("dir", name, None)
            else:
                raise Fatal(f"unexpected tar member type {typ!r} for {name}")
    finally:
        rd.close()


def check_prefix_file(path: Path, expect_bytes: int | None) -> None:
    size = path.stat().st_size
    if expect_bytes is not None and size != expect_bytes:
        raise Fatal(f"prefix size {size} != {expect_bytes}")
    with open(path, "rb") as fh:
        head = fh.read(3)
    if head != b"\x1f\x8b\x08":
        raise Fatal(f"prefix does not start with gzip deflate magic: {head.hex()}")


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(CHUNK), b""):
            h.update(chunk)
    return h.hexdigest()


def cmd_check_prefix(args) -> None:
    path = Path(args.prefix)
    check_prefix_file(path, args.expect_bytes)
    seen_dir = False
    for kind, name, payload in walk_members(path):
        if kind == "dir":
            if name != DIR_NAME:
                raise Fatal(f"unexpected first directory {name}")
            seen_dir = True
            continue
        if kind == "file":
            m = MEMBER_RE.match(name)
            if not m:
                raise Fatal(f"unexpected member {name}")
            ex = parse_example(payload)
            bus, br, status = extract(ex)
            topology(ex)
            if bus is None:
                raise Fatal(f"first example unusable: {status}")
            print(f"check-prefix ok: dir={seen_dir} first_member={name} objective={status['objective']}")
            return
        raise Fatal(f"prefix ended before first example: {name}")


def cmd_build(args) -> None:
    prefix = Path(args.prefix)
    data_root = Path(args.data_root)
    samples_dir = Path(args.samples_dir)
    index_path = Path(args.index)
    stats_path = Path(args.stats)
    check_prefix_file(prefix, PREFIX_BYTES)
    prefix_sha = sha256_file(prefix)
    if PREFIX_SHA256 and prefix_sha != PREFIX_SHA256:
        raise Fatal(f"prefix sha256 {prefix_sha} != pinned {PREFIX_SHA256}")
    for sid in (BUS_SERIES, BRANCH_SERIES):
        d = samples_dir / sid
        d.mkdir(parents=True, exist_ok=True)
        for old in d.glob("*.bin"):
            old.unlink()
    index_path.parent.mkdir(parents=True, exist_ok=True)
    stats_path.parent.mkdir(parents=True, exist_ok=True)
    status_path = stats_path.parent / "example_status.tsv"

    rows = []
    status_lines = ["tar_position\tmember\texample_id\tobjective\tvm_bound_violation\tdecision\tsample_seq"]
    complete = 0
    emitted = 0
    skipped = {}
    ref_topo = None
    prev = None
    pair_stats = {"branch": [], "va": [], "identical": []}
    end_reason = None
    truncated_member = None
    dirs = 0
    seen_ids = set()
    for kind, name, payload in walk_members(prefix):
        if kind == "end":
            end_reason, truncated_member = name, payload
            break
        if kind == "dir":
            if name != DIR_NAME:
                raise Fatal(f"unexpected directory {name}")
            dirs += 1
            continue
        m = MEMBER_RE.match(name)
        if not m:
            raise Fatal(f"unexpected member {name}")
        complete += 1
        if emitted >= TARGET_EXAMPLES:
            continue  # count the remaining complete members only
        example_id = int(m.group(1))
        if example_id in seen_ids:
            raise Fatal(f"duplicate member {name}")
        seen_ids.add(example_id)
        ex = parse_example(payload)
        topo = topology(ex)
        if ref_topo is None:
            ref_topo = topo
        elif topo != ref_topo:
            raise Fatal(f"{name}: grid topology differs from the first example")
        bus, br, status = extract(ex)
        if bus is None:
            skipped[status["reason"]] = skipped.get(status["reason"], 0) + 1
            status_lines.append(f"{complete - 1}\t{name}\t{example_id}\t{status['objective']}\t{status['vm_bound_violation']!r}\tskip:{status['reason']}\t")
            continue
        if prev is not None:
            check_pairs(prev[0], prev[1], bus, br, pair_stats)
        prev = (bus, br)
        seq = emitted
        stem = f"{seq:04d}_example_{example_id}"
        for sid, vals in ((BUS_SERIES, bus), (BRANCH_SERIES, br)):
            raw = pack(vals)
            out = samples_dir / sid / f"{stem}.bin"
            out.write_bytes(raw)
            stored = struct.unpack("<%dd" % len(vals), raw)
            rows.append({
                "dataset_id": DATASET_ID,
                "series_id": sid,
                "sample_path": os.path.relpath(out, data_root),
                "numeric_kind": "float",
                "bit_width": 64,
                "float_format": "ieee754",
                "endianness": "little",
                "element_size_bytes": 8,
                "sample_size_bytes": len(raw),
                "value_count": len(vals),
                "sample_seq": seq,
                "tar_position": complete - 1,
                "source_member": name,
                "example_id": example_id,
                "solver_objective": status["objective"],
                "solver_status": "solved_published_no_status_flag",
                "vm_bound_violation": status["vm_bound_violation"],
                "min": min(stored),
                "max": max(stored),
                "sha256": hashlib.sha256(raw).hexdigest(),
            })
        status_lines.append(f"{complete - 1}\t{name}\t{example_id}\t{status['objective']!r}\t{status['vm_bound_violation']!r}\temit\t{seq}")
        emitted += 1
        if emitted % 500 == 0:
            print(f"  emitted {emitted}/{TARGET_EXAMPLES}", flush=True)

    if end_reason is None:
        raise Fatal("member walk ended without an end marker")
    if end_reason != "truncated_member" and end_reason != "truncated_header":
        raise Fatal(f"prefix ended with {end_reason}; expected a truncated tail member")
    if dirs != 1:
        raise Fatal(f"expected exactly one directory member, saw {dirs}")
    if emitted < TARGET_EXAMPLES:
        raise Fatal(f"only {emitted} usable examples in the prefix (need {TARGET_EXAMPLES}); raise PREFIX_BYTES")
    considered = emitted + sum(skipped.values())
    if sum(skipped.values()) > MAX_SKIP_FRACTION * considered:
        raise Fatal(f"too many skipped instances: {skipped}")
    if EXPECTED_COMPLETE_EXAMPLES is not None and complete != EXPECTED_COMPLETE_EXAMPLES:
        raise Fatal(f"complete members {complete} != pinned {EXPECTED_COMPLETE_EXAMPLES}")
    pairs = finish_pairs(pair_stats)

    with open(index_path, "w", encoding="utf-8") as fh:
        for row in rows:
            fh.write(json.dumps(row, sort_keys=True) + "\n")
    status_path.write_text("\n".join(status_lines) + "\n", encoding="utf-8")
    agg = hashlib.sha256()
    for row in rows:
        agg.update(row["sha256"].encode())
    stats = {
        "dataset_id": DATASET_ID,
        "prefix_bytes": prefix.stat().st_size,
        "prefix_sha256": prefix_sha,
        "complete_example_members_in_prefix": complete,
        "end_reason": end_reason,
        "dropped_truncated_member": truncated_member,
        "considered_examples": considered,
        "emitted_examples": emitted,
        "skipped": skipped,
        "pair_checks": pairs,
        "series": {
            BUS_SERIES: {"samples": emitted, "values_per_sample": BUS_VALUES, "total_size_bytes": emitted * BUS_VALUES * 8},
            BRANCH_SERIES: {"samples": emitted, "values_per_sample": BRANCH_VALUES, "total_size_bytes": emitted * BRANCH_VALUES * 8},
        },
        "aggregate_sha256_of_sample_sha256s": agg.hexdigest(),
    }
    stats_path.write_text(json.dumps(stats, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(json.dumps(stats, indent=2, sort_keys=True))


# --------------------------------------------------------------------------
# Verify path: stdlib tarfile stream reader (independent of the build walker).
# --------------------------------------------------------------------------

def iter_tarfile(prefix: Path):
    """Yield (name, payload) for complete regular members via tarfile 'r|gz'.
    Returns ('__end__', complete_flag) semantics through the generator end."""
    fh = open(prefix, "rb")
    try:
        tf = tarfile.open(fileobj=fh, mode="r|gz")
        while True:
            try:
                member = tf.next()
            except (tarfile.ReadError, EOFError, zlib.error):
                return
            if member is None:
                return
            if member.isdir():
                yield ("dir", member.name, None)
                continue
            if not member.isfile():
                raise Fatal(f"unexpected member type for {member.name}")
            try:
                f = tf.extractfile(member)
                payload = f.read()
            except (tarfile.ReadError, EOFError, zlib.error):
                return
            if len(payload) != member.size:
                return
            yield ("file", member.name, payload)
    finally:
        fh.close()


def cmd_verify(args) -> None:
    prefix = Path(args.prefix)
    data_root = Path(args.data_root)
    samples_dir = Path(args.samples_dir)
    index_path = Path(args.index)
    manifest_path = Path(args.manifest)
    check_prefix_file(prefix, PREFIX_BYTES)
    if PREFIX_SHA256 and sha256_file(prefix) != PREFIX_SHA256:
        raise Fatal("prefix sha256 mismatch")

    rows = [json.loads(line) for line in index_path.read_text(encoding="utf-8").splitlines() if line.strip()]
    by_key = {}
    for row in rows:
        if row["dataset_id"] != DATASET_ID:
            raise Fatal("index dataset_id mismatch")
        if (row["numeric_kind"], row["bit_width"], row["endianness"], row["element_size_bytes"], row.get("float_format")) != ("float", 64, "little", 8, "ieee754"):
            raise Fatal(f"index typing mismatch: {row['sample_path']}")
        by_key[(row["series_id"], row["sample_seq"])] = row
    if len(by_key) != len(rows):
        raise Fatal("duplicate index rows")

    complete = 0
    emitted = 0
    skipped = {}
    ref_topo = None
    prev = None
    pair_stats = {"branch": [], "va": [], "identical": []}
    seen_files = set()
    hashes = set()
    for kind, name, payload in iter_tarfile(prefix):
        if kind == "dir":
            if name.rstrip("/") + "/" != DIR_NAME:
                raise Fatal(f"unexpected directory {name}")
            continue
        m = MEMBER_RE.match(name)
        if not m:
            raise Fatal(f"unexpected member {name}")
        complete += 1
        if emitted >= TARGET_EXAMPLES:
            continue
        ex = json.loads(payload, parse_constant=_nan_constant)
        topo = topology(ex)
        if ref_topo is None:
            ref_topo = topo
        elif topo != ref_topo:
            raise Fatal(f"{name}: topology differs")
        bus, br, status = extract(ex)
        if bus is None:
            skipped[status["reason"]] = skipped.get(status["reason"], 0) + 1
            continue
        if prev is not None:
            check_pairs(prev[0], prev[1], bus, br, pair_stats)
        prev = (bus, br)
        for sid, vals, n in ((BUS_SERIES, bus, BUS_VALUES), (BRANCH_SERIES, br, BRANCH_VALUES)):
            row = by_key.get((sid, emitted))
            if row is None:
                raise Fatal(f"missing index row {sid} seq {emitted}")
            if row["source_member"] != name or row["tar_position"] != complete - 1 or row["example_id"] != int(m.group(1)):
                raise Fatal(f"index provenance mismatch at {sid} seq {emitted}")
            path = data_root / row["sample_path"]
            expected_rel = f"samples/{DATASET_ID}/{sid}/{emitted:04d}_example_{int(m.group(1))}.bin"
            if row["sample_path"] != expected_rel:
                raise Fatal(f"unexpected sample path {row['sample_path']}")
            raw = path.read_bytes()
            want = struct.pack("<%dd" % n, *vals)
            if len(vals) != n or raw != want:
                raise Fatal(f"sample bytes differ from re-derived values: {row['sample_path']}")
            if row["value_count"] != n or row["sample_size_bytes"] != 8 * n:
                raise Fatal(f"index size mismatch {row['sample_path']}")
            if hashlib.sha256(raw).hexdigest() != row["sha256"]:
                raise Fatal(f"sha256 mismatch {row['sample_path']}")
            if len(set(vals)) < n // 4:
                raise Fatal(f"degenerate sample (few distinct values): {row['sample_path']}")
            if row["sha256"] in hashes:
                raise Fatal(f"duplicate sample content {row['sample_path']}")
            hashes.add(row["sha256"])
            if row["min"] != min(vals) or row["max"] != max(vals):
                raise Fatal(f"index min/max mismatch {row['sample_path']}")
            seen_files.add(path.resolve())
        emitted += 1

    if emitted != TARGET_EXAMPLES:
        raise Fatal(f"re-derived {emitted} examples, expected {TARGET_EXAMPLES}")
    if len(rows) != 2 * TARGET_EXAMPLES:
        raise Fatal(f"index has {len(rows)} rows, expected {2 * TARGET_EXAMPLES}")
    considered = emitted + sum(skipped.values())
    if sum(skipped.values()) > MAX_SKIP_FRACTION * considered:
        raise Fatal(f"too many skipped instances: {skipped}")
    if EXPECTED_COMPLETE_EXAMPLES is not None and complete != EXPECTED_COMPLETE_EXAMPLES:
        raise Fatal(f"complete members {complete} != pinned {EXPECTED_COMPLETE_EXAMPLES}")
    pairs = finish_pairs(pair_stats)
    on_disk = {p.resolve() for sid in (BUS_SERIES, BRANCH_SERIES) for p in (samples_dir / sid).glob("*")}
    if on_disk != seen_files:
        raise Fatal(f"stray or missing sample files: {len(on_disk ^ seen_files)}")

    import tomllib
    manifest = tomllib.loads(manifest_path.read_text(encoding="utf-8"))
    for series in manifest["series"]:
        sid = series["id"]
        srows = [r for r in rows if r["series_id"] == sid]
        if series["sample_count"] != len(srows):
            raise Fatal(f"manifest sample_count mismatch for {sid}")
        if series["total_size_bytes"] != sum(r["sample_size_bytes"] for r in srows):
            raise Fatal(f"manifest total_size_bytes mismatch for {sid}")
    print(json.dumps({
        "verified_examples": emitted,
        "complete_example_members_in_prefix": complete,
        "skipped": skipped,
        "pair_checks": pairs,
        "index_rows": len(rows),
    }, indent=2, sort_keys=True))
    print("verify ok")


def main() -> int:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("check-prefix")
    p.add_argument("--prefix", required=True)
    p.add_argument("--expect-bytes", type=int, default=None)
    for name in ("build", "verify"):
        p = sub.add_parser(name)
        p.add_argument("--prefix", required=True)
        p.add_argument("--samples-dir", required=True)
        p.add_argument("--index", required=True)
        p.add_argument("--data-root", required=True)
        if name == "build":
            p.add_argument("--stats", required=True)
        else:
            p.add_argument("--manifest", required=True)
    args = ap.parse_args()
    try:
        {"check-prefix": cmd_check_prefix, "build": cmd_build, "verify": cmd_verify}[args.cmd](args)
    except Fatal as exc:
        print(f"FATAL: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
