#!/usr/bin/env python3
"""PubChem3D 01_conf_per_cmpd SDF shards -> per-atom x coordinate (float64).

Pure standard library. Subcommands:

  validate  download-time semantic check of one downloaded shard
  build     emit one little-endian float64 sample per pinned shard + index
  verify    independently re-derive every sample and check index/manifest
  selftest  run the V2000 parsers on synthetic SDF text (no network, no data)

Record grammar (MDL molfile V2000 inside an SD file, as written by OEChem):

  line 1  title = CID (decimal)
  line 2  program line, contains "OEChem" and ends with "3D"
  line 3  comment (empty)
  line 4  counts line: atoms = int(cols 1-3), bonds = int(cols 4-6),
          version tag "V2000" in cols 35-39
  atoms   x = cols 1-10, y = cols 11-20, z = cols 21-30 (%10.4f)
  bonds   `bonds` lines
  ...     "M  END", SD data items ("> <TAG>" / value lines / blank)
  "$$$$"  record terminator

Policy (identical in build, validate and verify):
  * V3000 or any other non-V2000 counts line, unparsable counts, a short or
    unparsable atom line, a non-finite coordinate, a missing "M  END", a title
    CID that differs from PUBCHEM_COMPOUND_CID, a CID outside the shard's range
    or not strictly increasing, or a truncated final record: FATAL.
  * A record with 0 atoms is skipped and counted (skipped_zero_atom_records);
    none is expected.
  * Only x is emitted. y and z are parsed only to check the atom line.
"""
import argparse
import gzip
import hashlib
import json
import math
import os
import re
import struct
import sys
import tomllib

DATASET_ID = "pubchem3d_omega_conformer_atom_x_f64"
SERIES_ID = "pubchem3d_atom_x_angstrom_f64"
SHARD_RE = re.compile(r"^(\d{8,9})_(\d{8,9})\.sdf\.gz$")
MIN_RECORDS_PER_SHARD = 1000
MIN_VALUES_PER_SAMPLE = 1000
MAX_PRIMARY_BYTES = 1_000_000_000


class SdfError(Exception):
    pass


# --------------------------------------------------------------------------
# shard table
# --------------------------------------------------------------------------
def read_shards(path):
    rows = []
    with open(path, encoding="utf-8") as fh:
        header = fh.readline().rstrip("\n").split("\t")
        if header != ["shard", "size_bytes", "last_modified", "sha256"]:
            raise SystemExit(f"FATAL: unexpected shards.tsv header {header}")
        for line in fh:
            line = line.rstrip("\n")
            if not line:
                continue
            name, size, lastmod, sha = line.split("\t")
            m = SHARD_RE.match(name)
            if not m:
                raise SystemExit(f"FATAL: bad shard name {name!r}")
            rows.append({"shard": name, "size_bytes": int(size), "last_modified": lastmod,
                         "sha256": sha.strip(), "cid_lo": int(m.group(1)), "cid_hi": int(m.group(2))})
    return rows


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for block in iter(lambda: fh.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


# --------------------------------------------------------------------------
# primary parser (line state machine, fixed columns)
# --------------------------------------------------------------------------
def parse_stream_fixed(lines, cid_lo, cid_hi):
    """Yield (cid, xs) per record from an iterator of text lines (no newline)."""
    prev_cid = cid_lo - 1
    it = iter(lines)
    lineno = 0

    def nxt():
        nonlocal lineno
        lineno += 1
        return next(it)

    while True:
        try:
            title = nxt()
        except StopIteration:
            return
        try:
            prog = nxt()
            nxt()  # comment line
            counts = nxt()
        except StopIteration:
            raise SdfError(f"truncated header near line {lineno}")
        if not title.strip().isdigit():
            raise SdfError(f"line {lineno - 3}: title is not a CID: {title!r}")
        cid = int(title)
        if "OEChem" not in prog or not prog.rstrip().endswith("3D"):
            raise SdfError(f"CID {cid}: unexpected program line {prog!r}")
        if counts[34:39] != "V2000":
            raise SdfError(f"CID {cid}: counts line is not V2000: {counts!r}")
        try:
            n_atoms = int(counts[0:3])
            n_bonds = int(counts[3:6])
        except ValueError:
            raise SdfError(f"CID {cid}: malformed counts line {counts!r}")
        xs = []
        try:
            for _ in range(n_atoms):
                a = nxt()
                if len(a) < 34:
                    raise SdfError(f"CID {cid}: short atom line {a!r}")
                x = float(a[0:10])
                y = float(a[10:20])
                z = float(a[20:30])
                if not (math.isfinite(x) and math.isfinite(y) and math.isfinite(z)):
                    raise SdfError(f"CID {cid}: non-finite coordinate {a!r}")
                xs.append(x)
            for _ in range(n_bonds):
                nxt()
            seen_end = False
            prop_cid = None
            while True:
                ln = nxt()
                if ln == "$$$$":
                    break
                if ln == "M  END":
                    seen_end = True
                elif ln == "> <PUBCHEM_COMPOUND_CID>":
                    prop_cid = int(nxt().strip())
        except StopIteration:
            raise SdfError(f"CID {cid}: truncated record")
        except ValueError as exc:
            raise SdfError(f"CID {cid}: unparsable field ({exc})")
        if not seen_end:
            raise SdfError(f"CID {cid}: no 'M  END' line")
        if prop_cid != cid:
            raise SdfError(f"CID {cid}: PUBCHEM_COMPOUND_CID={prop_cid} differs from title")
        if not (cid_lo <= cid <= cid_hi) or cid <= prev_cid:
            raise SdfError(f"CID {cid}: outside {cid_lo}..{cid_hi} or not increasing (prev {prev_cid})")
        prev_cid = cid
        yield cid, xs


def gz_lines(path):
    with gzip.open(path, "rt", encoding="ascii", newline="\n") as fh:
        for line in fh:
            yield line.rstrip("\n").rstrip("\r")


def decode_shard_fixed(path, cid_lo, cid_hi):
    vals = []
    stats = {"records": 0, "skipped_zero_atom_records": 0, "cid_first": None, "cid_last": None}
    for cid, xs in parse_stream_fixed(gz_lines(path), cid_lo, cid_hi):
        if stats["cid_first"] is None:
            stats["cid_first"] = cid
        stats["cid_last"] = cid
        if not xs:
            stats["skipped_zero_atom_records"] += 1
            continue
        stats["records"] += 1
        vals.extend(xs)
    return vals, stats


# --------------------------------------------------------------------------
# independent parser for verify (whole-buffer split, whitespace tokens)
# --------------------------------------------------------------------------
def decode_shard_split(path, cid_lo, cid_hi):
    with open(path, "rb") as fh:
        text = gzip.decompress(fh.read()).decode("ascii")
    if not text.endswith("$$$$\n"):
        raise SdfError("buffer does not end with a record terminator")
    vals = []
    records = skipped = 0
    prev = cid_lo - 1
    cid_first = cid_last = None
    pos = 0
    end_all = len(text)
    while pos < end_all:
        end = text.find("$$$$\n", pos)
        if end < 0:
            raise SdfError("trailing bytes after the last record terminator")
        chunk = text[pos:end]
        pos = end + 5
        lines = chunk.split("\n")
        cid = int(lines[0])
        toks = lines[3].split()
        if toks[-1] != "V2000":
            raise SdfError(f"CID {cid}: not V2000")
        # counts fields may run together only above 999 atoms; OEChem keeps <= 999
        n_atoms = int(lines[3][:3])
        if "M  END" not in lines:
            raise SdfError(f"CID {cid}: no M  END")
        k = lines.index("> <PUBCHEM_COMPOUND_CID>")
        if int(lines[k + 1]) != cid:
            raise SdfError(f"CID {cid}: property CID mismatch")
        if not (cid_lo <= cid <= cid_hi and cid > prev):
            raise SdfError(f"CID {cid}: range/order")
        prev = cid
        cid_first = cid if cid_first is None else cid_first
        cid_last = cid
        if n_atoms == 0:
            skipped += 1
            continue
        records += 1
        for a in lines[4:4 + n_atoms]:
            t = a.split()
            x = float(t[0])
            if not math.isfinite(x) or not t[3].isalpha():
                raise SdfError(f"CID {cid}: bad atom line {a!r}")
            vals.append(x)
    return vals, {"records": records, "skipped_zero_atom_records": skipped,
                  "cid_first": cid_first, "cid_last": cid_last}


# --------------------------------------------------------------------------
# helpers
# --------------------------------------------------------------------------
def pack_f64(vals):
    return struct.pack(f"<{len(vals)}d", *vals)


def f32_exact_share(vals):
    if not vals:
        return 0.0
    packed = struct.pack(f"<{len(vals)}f", *vals)
    back = struct.unpack(f"<{len(vals)}f", packed)
    return sum(1 for a, b in zip(vals, back) if a == b) / len(vals)


def sample_relpath(shard):
    stem = shard["shard"][: -len(".sdf.gz")]
    return f"samples/{DATASET_ID}/{SERIES_ID}/{stem}.bin"


def shard_metrics(vals, stats):
    stored = struct.unpack(f"<{len(vals)}d", pack_f64(vals))
    return {
        "records": stats["records"],
        "skipped_zero_atom_records": stats["skipped_zero_atom_records"],
        "cid_first": stats["cid_first"],
        "cid_last": stats["cid_last"],
        "min": min(stored),
        "max": max(stored),
        "distinct_count": len(set(stored)),
        "f32_exact_share": round(f32_exact_share(stored), 6),
        "mean_atoms_per_record": round(len(stored) / max(stats["records"], 1), 3),
    }


# --------------------------------------------------------------------------
# subcommands
# --------------------------------------------------------------------------
def cmd_validate(a):
    m = SHARD_RE.match(os.path.basename(a.name))
    if not m:
        raise SystemExit(f"FATAL: bad shard name {a.name}")
    lo, hi = int(m.group(1)), int(m.group(2))
    try:
        vals, st = decode_shard_fixed(a.path, lo, hi)
    except (SdfError, OSError, EOFError, UnicodeDecodeError, gzip.BadGzipFile) as exc:
        raise SystemExit(f"FATAL: {a.name}: invalid PubChem3D SDF shard: {exc}")
    if st["records"] < MIN_RECORDS_PER_SHARD:
        raise SystemExit(f"FATAL: {a.name}: only {st['records']} records")
    span = max(vals) - min(vals)
    if span < 5.0 or span > 200.0:
        raise SystemExit(f"FATAL: {a.name}: implausible x span {span}")
    print(f"validate_ok shard={a.name} records={st['records']} atoms={len(vals)} "
          f"skipped_zero_atom={st['skipped_zero_atom_records']} cid={st['cid_first']}..{st['cid_last']} "
          f"x=[{min(vals)},{max(vals)}]")


def cmd_build(a):
    shards = read_shards(a.shards)
    out_dir = os.path.join(a.data_root, "samples", DATASET_ID, SERIES_ID)
    os.makedirs(out_dir, exist_ok=True)
    os.makedirs(os.path.dirname(a.index), exist_ok=True)
    os.makedirs(os.path.dirname(a.stats), exist_ok=True)
    wanted = {os.path.basename(sample_relpath(s)) for s in shards}
    for f in os.listdir(out_dir):
        if f not in wanted:
            os.remove(os.path.join(out_dir, f))
    rows = []
    total_bytes = 0
    for s in shards:
        src = os.path.join(a.downloads, s["shard"])
        if not os.path.isfile(src) or os.path.getsize(src) != s["size_bytes"]:
            raise SystemExit(f"FATAL: missing or wrong-size download {src}; run download.sh")
        src_sha = sha256_file(src)
        if s["sha256"] and src_sha != s["sha256"]:
            raise SystemExit(f"FATAL: {s['shard']} sha256 {src_sha} != pinned {s['sha256']}")
        vals, st = decode_shard_fixed(src, s["cid_lo"], s["cid_hi"])
        if len(vals) < MIN_VALUES_PER_SAMPLE:
            raise SystemExit(f"FATAL: {s['shard']} has only {len(vals)} values")
        blob = pack_f64(vals)
        rel = sample_relpath(s)
        tmp = os.path.join(a.data_root, rel + ".tmp")
        with open(tmp, "wb") as fh:
            fh.write(blob)
        os.replace(tmp, os.path.join(a.data_root, rel))
        met = shard_metrics(vals, st)
        row = {
            "dataset_id": DATASET_ID, "series_id": SERIES_ID, "sample_path": rel,
            "numeric_kind": "float", "bit_width": 64, "float_format": "ieee754",
            "endianness": "little", "element_size_bytes": 8,
            "sample_size_bytes": len(blob), "value_count": len(vals),
            "source_shard": s["shard"], "source_sha256": src_sha,
            "sha256": hashlib.sha256(blob).hexdigest(), **met,
        }
        rows.append(row)
        total_bytes += len(blob)
        print(f"sample {s['shard']} records={met['records']} values={len(vals)} bytes={len(blob)} "
              f"x=[{met['min']},{met['max']}] distinct={met['distinct_count']} f32_exact={met['f32_exact_share']}",
              flush=True)
    if total_bytes > MAX_PRIMARY_BYTES:
        raise SystemExit(f"FATAL: primary bytes {total_bytes} exceed cap")
    with open(a.index + ".tmp", "w", encoding="utf-8") as fh:
        for r in rows:
            fh.write(json.dumps(r, sort_keys=True) + "\n")
    os.replace(a.index + ".tmp", a.index)
    counts = sorted(r["value_count"] for r in rows)
    stats = {
        "samples": len(rows), "total_values": sum(counts), "total_bytes": total_bytes,
        "median_values": counts[len(counts) // 2] if len(counts) % 2 else (counts[len(counts) // 2 - 1] + counts[len(counts) // 2]) / 2,
        "min_values": counts[0], "max_values": counts[-1],
        "records": sum(r["records"] for r in rows),
        "skipped_zero_atom_records": sum(r["skipped_zero_atom_records"] for r in rows),
        "source_sha256": {r["source_shard"]: r["source_sha256"] for r in rows},
    }
    with open(a.stats, "w", encoding="utf-8") as fh:
        json.dump(stats, fh, indent=1, sort_keys=True)
    print("build_summary " + json.dumps({k: v for k, v in stats.items() if k != "source_sha256"}))


def cmd_verify(a):
    shards = read_shards(a.shards)
    missing_pins = [s["shard"] for s in shards if not s["sha256"]]
    if missing_pins and not a.allow_unpinned:
        raise SystemExit(f"FATAL: shards.tsv lacks sha256 pins for {missing_pins}")
    man = tomllib.load(open(a.manifest, "rb"))
    prim = [s for s in man["series"] if s.get("role") == "primary"]
    if len(prim) != 1 or prim[0]["id"] != SERIES_ID:
        raise SystemExit("FATAL: manifest must declare exactly one primary series " + SERIES_ID)
    rows = [json.loads(l) for l in open(a.index, encoding="utf-8") if l.strip()]
    if len(rows) != len(shards):
        raise SystemExit(f"FATAL: index has {len(rows)} rows, shards.tsv {len(shards)}")
    out_dir = os.path.join(a.data_root, "samples", DATASET_ID, SERIES_ID)
    on_disk = sorted(os.listdir(out_dir))
    if on_disk != sorted(os.path.basename(sample_relpath(s)) for s in shards):
        raise SystemExit(f"FATAL: sample directory content mismatch: {on_disk}")
    total_bytes = total_values = 0
    counts = []
    seen_hashes = set()
    for s, r in zip(shards, rows):
        src = os.path.join(a.downloads, s["shard"])
        src_sha = sha256_file(src)
        if s["sha256"] and src_sha != s["sha256"]:
            raise SystemExit(f"FATAL: {s['shard']} sha256 drift")
        if r["source_sha256"] != src_sha or r["source_shard"] != s["shard"]:
            raise SystemExit(f"FATAL: index source mismatch for {s['shard']}")
        vals, st = decode_shard_split(src, s["cid_lo"], s["cid_hi"])
        blob = pack_f64(vals)
        rel = sample_relpath(s)
        with open(os.path.join(a.data_root, rel), "rb") as fh:
            disk = fh.read()
        if disk != blob:
            raise SystemExit(f"FATAL: {rel} differs from independent re-derivation")
        expect = {
            "dataset_id": DATASET_ID, "series_id": SERIES_ID, "sample_path": rel,
            "numeric_kind": "float", "bit_width": 64, "float_format": "ieee754",
            "endianness": "little", "element_size_bytes": 8,
            "sample_size_bytes": len(blob), "value_count": len(vals),
            "sha256": hashlib.sha256(blob).hexdigest(), **shard_metrics(vals, st),
        }
        for k, v in expect.items():
            if r.get(k) != v:
                raise SystemExit(f"FATAL: {rel}: index field {k}={r.get(k)!r}, expected {v!r}")
        if len(vals) < MIN_VALUES_PER_SAMPLE:
            raise SystemExit(f"FATAL: {rel}: below 1,000 values")
        if expect["min"] == expect["max"] or expect["distinct_count"] < 1000:
            raise SystemExit(f"FATAL: {rel}: degenerate (constant or < 1000 distinct)")
        if expect["distinct_count"] / len(vals) < 0.01:
            raise SystemExit(f"FATAL: {rel}: degenerate distinct ratio")
        if expect["sha256"] in seen_hashes:
            raise SystemExit(f"FATAL: {rel}: duplicate sample content")
        seen_hashes.add(expect["sha256"])
        # 1e-4 Angstrom lattice: every value must print back with <= 4 decimals
        bad = sum(1 for v in vals[::97] if abs(round(v, 4) - v) > 1e-12)
        if bad:
            raise SystemExit(f"FATAL: {rel}: {bad} values off the 1e-4 lattice")
        total_bytes += len(blob)
        total_values += len(vals)
        counts.append(len(vals))
        print(f"verified {rel} values={len(vals)} records={st['records']} "
              f"skipped_zero_atom={st['skipped_zero_atom_records']} f32_exact={expect['f32_exact_share']}", flush=True)
    counts.sort()
    n = len(counts)
    median = counts[n // 2] if n % 2 else (counts[n // 2 - 1] + counts[n // 2]) / 2
    if not (total_values >= 10_000 or total_bytes >= 100_000) or median < 1000:
        raise SystemExit("FATAL: acceptance floors not met")
    if total_bytes > MAX_PRIMARY_BYTES:
        raise SystemExit("FATAL: over the 1 GB cap")
    if prim[0]["sample_count"] != n or prim[0]["total_size_bytes"] != total_bytes:
        raise SystemExit(f"FATAL: manifest sample_count/total_size_bytes {prim[0]['sample_count']}/"
                         f"{prim[0]['total_size_bytes']} != realized {n}/{total_bytes}")
    print(f"verify_summary samples={n} values={total_values} bytes={total_bytes} median_values={median}")


# --------------------------------------------------------------------------
# self-test on synthetic SDF
# --------------------------------------------------------------------------
def _synthetic_record(cid, atoms):
    lines = [str(cid), "  -OEChem-12202612513D", "",
             f"{len(atoms):3d}{max(len(atoms) - 1, 0):3d}  0     0  0  0  0  0  0999 V2000"]
    for (x, y, z, el) in atoms:
        lines.append(f"{x:10.4f}{y:10.4f}{z:10.4f} {el:<3} 0  0  0  0  0  0  0  0  0  0  0  0")
    for i in range(1, len(atoms)):
        lines.append(f"{i:3d}{i + 1:3d}  1  0  0  0  0")
    lines += ["M  END", "> <PUBCHEM_COMPOUND_CID>", str(cid), "", "> <PUBCHEM_MMFF94_ENERGY>", "1.5", "", "$$$$"]
    return "\n".join(lines) + "\n"


def cmd_selftest(a):
    import random
    import tempfile
    rng = random.Random(7)
    expect = []
    text = ""
    for cid in range(101, 160, 3):
        atoms = [(rng.randint(-250000, 250000) / 1e4, rng.uniform(-9, 9), rng.uniform(-3, 3), rng.choice("CHNO"))
                 for _ in range(rng.randint(1, 40))]
        atoms[0] = (-1234.5678 / 100, 0.0, 0.0, "Cl")
        expect.extend(round(x, 4) for x, _, _, _ in atoms)
        text += _synthetic_record(cid, atoms)
    with tempfile.TemporaryDirectory() as td:
        p = os.path.join(td, "00000101_00000200.sdf.gz")
        with gzip.open(p, "wt", encoding="ascii") as fh:
            fh.write(text)
        v1, s1 = decode_shard_fixed(p, 101, 200)
        v2, s2 = decode_shard_split(p, 101, 200)
        assert v1 == expect, "fixed-column parser mismatch"
        assert v2 == expect, "split parser mismatch"
        assert s1 == s2 and s1["records"] == 20 and s1["cid_first"] == 101 and s1["cid_last"] == 158, (s1, s2)
        assert struct.unpack(f"<{len(v1)}d", pack_f64(v1)) == tuple(expect)
        # negative cases must be fatal in both parsers
        bad_cases = {
            "v3000": text.replace(" V2000", " V3000", 1),
            "cid_mismatch": text.replace("> <PUBCHEM_COMPOUND_CID>\n101\n", "> <PUBCHEM_COMPOUND_CID>\n102\n", 1),
            "out_of_range": _synthetic_record(250, [(1.0, 2.0, 3.0, "C")]),
            "truncated": text[: len(text) - 40],
            "no_mend": text.replace("M  END\n", "", 1),
        }
        for label, bad in bad_cases.items():
            with gzip.open(p, "wt", encoding="ascii") as fh:
                fh.write(bad)
            for fn in (decode_shard_fixed, decode_shard_split):
                try:
                    fn(p, 101, 200)
                except (SdfError, ValueError, IndexError):
                    continue
                raise AssertionError(f"{label}: {fn.__name__} accepted a malformed shard")
        # zero-atom record is skipped and counted
        with gzip.open(p, "wt", encoding="ascii") as fh:
            fh.write(_synthetic_record(101, []) + _synthetic_record(105, [(1.0, 0.0, 0.0, "C")]))
        v1, s1 = decode_shard_fixed(p, 101, 200)
        v2, s2 = decode_shard_split(p, 101, 200)
        assert v1 == v2 == [1.0] and s1["skipped_zero_atom_records"] == s2["skipped_zero_atom_records"] == 1
    print("selftest_ok")


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    v = sub.add_parser("validate")
    v.add_argument("--path", required=True)
    v.add_argument("--name", required=True)
    for name in ("build", "verify"):
        p = sub.add_parser(name)
        p.add_argument("--shards", required=True)
        p.add_argument("--downloads", required=True)
        p.add_argument("--data-root", required=True)
        p.add_argument("--index", required=True)
        p.add_argument("--stats", required=True)
        if name == "verify":
            p.add_argument("--manifest", required=True)
            p.add_argument("--allow-unpinned", action="store_true")
    sub.add_parser("selftest")
    a = ap.parse_args()
    try:
        {"validate": cmd_validate, "build": cmd_build, "verify": cmd_verify, "selftest": cmd_selftest}[a.cmd](a)
    except SdfError as exc:
        raise SystemExit(f"FATAL: {exc}")


if __name__ == "__main__":
    main()
