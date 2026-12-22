#!/usr/bin/env python3
"""PubChem Compound CURRENT-Full SDF 2-D depiction atom x coordinates -> float64.

Subcommands
  check-prefix  semantic validation of one downloaded leading byte-range prefix
  build         emit one little-endian float64 sample per pinned shard prefix
  verify        independent re-derivation (gzip line reader + token parsing),
                byte comparison, index/manifest/statistics checks
  selftest      run both parsers on a synthetic truncated gzip SDF

Pure standard library. Inputs are untrusted; nothing is executed from them.
"""
import argparse
import gzip
import hashlib
import io
import json
import math
import os
import re
import struct
import sys
import zlib
from collections import Counter

DATASET_ID = "pubchem_compound_sdf_2d_depiction_atom_x_f64"
SERIES_ID = "pubchem_2d_depiction_atom_x_f64"
SHARD_RE = re.compile(r"^Compound_(\d{9})_(\d{9})\.sdf\.gz$")
COORD_RE = re.compile(r"^ *-?\d+\.\d{4}$")
MIN_VALUES_PER_SAMPLE = 100_000
MIN_RECORDS_PER_SAMPLE = 1_000
MAX_SKIP_FRACTION = 0.01
MAX_ABS_X = 1000.0
MAX_TOP_VALUE_SHARE = 0.5
MIN_DISTINCT = 1000
# PubChem 2-D layouts are translated so the drawing starts near x = 2.0
# (heavy atoms at 2.0 or 2.5369, explicit H down to ~1.38; a few multi-fragment
# records start at 0.0 or 0.5369). x is non-negative in every probed record.
ORIGIN_MAX_MIN_X = 2.6
MIN_ORIGIN_OK_FRACTION = 0.9
MAX_NEGATIVE_FRACTION = 0.001


class SdfError(Exception):
    pass


def load_shards(path):
    rows = []
    for line in open(path, encoding="utf-8"):
        if not line.strip() or line.startswith("#"):
            continue
        cols = line.rstrip("\n").split("\t")
        if len(cols) not in (4, 5):  # optional 5th column: pinned prefix SHA-256
            raise SystemExit(f"FATAL: bad shards.tsv row {line!r}")
        name, size, lm, md5 = cols[:4]
        m = SHARD_RE.match(name)
        if not m:
            raise SystemExit(f"FATAL: bad shard name {name!r}")
        rows.append({"name": name, "size": int(size), "last_modified": lm, "md5": md5,
                     "cid_lo": int(m.group(1)), "cid_hi": int(m.group(2)),
                     "stem": name[: -len(".sdf.gz")]})
    return rows


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


# --------------------------------------------------------------------------
# Build parser: zlib.decompressobj(31) + fixed-column V2000 parsing
# --------------------------------------------------------------------------

def decompress_prefix(path):
    raw = open(path, "rb").read()
    if raw[:3] != b"\x1f\x8b\x08":
        raise SdfError("not a gzip/deflate stream")
    d = zlib.decompressobj(31)
    data = d.decompress(raw)
    if d.eof and d.unused_data:
        raise SdfError("multi-member gzip stream not expected")
    return data, d.eof


def parse_records_fixed(data, cid_lo, cid_hi):
    """Return dict with xs (list of float) and per-record bookkeeping.

    Only records terminated by a '$$$$' line are considered; the trailing
    partial record of a truncated prefix is dropped before parsing.
    """
    text = data.decode("latin-1")
    end = text.rfind("\n$$$$\n")
    if end < 0:
        raise SdfError("no complete record in prefix")
    body = text[: end + 1]
    recs = body.split("$$$$\n")
    xs = []
    n_rec = n_atoms = 0
    skipped = []  # (cid, reason)
    first_cid = last_cid = None
    origin_ok = negatives = 0
    prev = cid_lo - 1
    for rec in recs:
        lines = rec.split("\n")
        if len(lines) < 5:
            raise SdfError(f"record after CID {prev} too short")
        title = lines[0].strip()
        if not title.isdigit():
            raise SdfError(f"non-integer title line {lines[0]!r} after CID {prev}")
        cid = int(title)
        if not (cid_lo <= cid <= cid_hi) or cid <= prev:
            raise SdfError(f"CID {cid} out of range/order (prev {prev}, shard {cid_lo}-{cid_hi})")
        prev = cid
        try:
            tag_i = lines.index("> <PUBCHEM_COMPOUND_CID>")
        except ValueError:
            raise SdfError(f"CID {cid}: missing PUBCHEM_COMPOUND_CID tag")
        if lines[tag_i + 1].strip() != title:
            raise SdfError(f"CID {cid}: title/tag CID mismatch")
        prog, counts = lines[1], lines[3]
        if len(prog) < 22 or prog[2:10] != "-OEChem-" or prog[20:22] != "2D":
            raise SdfError(f"CID {cid}: program line {prog!r} is not an OEChem 2D header")
        if counts[34:39] == "V3000":
            skipped.append((cid, "V3000"))
            continue
        if counts[34:39] != "V2000":
            raise SdfError(f"CID {cid}: counts line {counts!r} not V2000")
        natoms = int(counts[0:3])
        nbonds = int(counts[3:6])
        if natoms <= 0:
            skipped.append((cid, "zero_atoms"))
            continue
        atom_lines = lines[4: 4 + natoms]
        bond_lines = lines[4 + natoms: 4 + natoms + nbonds]
        if len(atom_lines) != natoms or len(bond_lines) != nbonds:
            raise SdfError(f"CID {cid}: truncated connection table")
        rec_x = []
        overflow = False
        for al in atom_lines:
            xt, yt, zt = al[0:10], al[10:20], al[20:30]
            if not (COORD_RE.match(xt) and COORD_RE.match(yt) and COORD_RE.match(zt)):
                raise SdfError(f"CID {cid}: malformed atom line {al!r}")
            if not al[31:34].strip()[:1].isalpha():
                raise SdfError(f"CID {cid}: atom line without element symbol {al!r}")
            if float(zt) != 0.0:
                raise SdfError(f"CID {cid}: non-zero z in a 2D record {al!r}")
            x = float(xt)
            if not math.isfinite(x):
                raise SdfError(f"CID {cid}: non-finite x {al!r}")
            if abs(x) >= MAX_ABS_X or abs(float(yt)) >= MAX_ABS_X:
                overflow = True
            rec_x.append(x)
        for bl in bond_lines:
            if len(bl) < 9 or not bl[0:3].strip().isdigit() or not bl[3:6].strip().isdigit():
                raise SdfError(f"CID {cid}: malformed bond line {bl!r}")
        mend = 4 + natoms + nbonds
        if "M  END" not in lines[mend:tag_i]:
            raise SdfError(f"CID {cid}: no 'M  END' before the data items")
        if overflow:
            # Failed depiction: fragments flung to x ~ 7e4 and the %10.4f
            # overflow sentinel 99999.9999 (seen in CID 160500559, a Zr salt).
            # The whole record is dropped, never partially emitted.
            skipped.append((cid, "layout_overflow"))
            continue
        if 0.0 <= min(rec_x) <= ORIGIN_MAX_MIN_X:
            origin_ok += 1
        negatives += sum(1 for v in rec_x if v < 0.0)
        xs.extend(rec_x)
        n_rec += 1
        n_atoms += natoms
        if first_cid is None:
            first_cid = cid
        last_cid = cid
    return {"xs": xs, "records": n_rec, "atoms": n_atoms, "skipped": skipped,
            "first_cid": first_cid, "last_cid": last_cid,
            "origin_ok_records": origin_ok, "negative_values": negatives, "complete_text_bytes": len(body)}


def stats_of(xs):
    stored = struct.unpack(f"<{len(xs)}d", struct.pack(f"<{len(xs)}d", *xs))
    c = Counter(stored)
    top_v, top_n = c.most_common(1)[0]
    f32_exact = sum(1 for v in c if struct.unpack("<f", struct.pack("<f", v))[0] == v)
    return {"min": min(stored), "max": max(stored), "distinct": len(c),
            "top_value": top_v, "top_value_share": top_n / len(stored),
            "distinct_f32_exact_fraction": f32_exact / len(c)}


def check_sample(name, res, st):
    n = len(res["xs"])
    tot = res["records"] + len(res["skipped"])
    if res["records"] < MIN_RECORDS_PER_SAMPLE or n < MIN_VALUES_PER_SAMPLE:
        raise SdfError(f"{name}: only {res['records']} records / {n} values")
    if tot and len(res["skipped"]) / tot > MAX_SKIP_FRACTION:
        raise SdfError(f"{name}: skipped {len(res['skipped'])}/{tot} records")
    if st["distinct"] < MIN_DISTINCT or st["top_value_share"] > MAX_TOP_VALUE_SHARE:
        raise SdfError(f"{name}: degenerate (distinct {st['distinct']}, top share {st['top_value_share']:.3f})")
    if res["origin_ok_records"] < MIN_ORIGIN_OK_FRACTION * res["records"]:
        raise SdfError(f"{name}: layout origin convention (record min x in [0, {ORIGIN_MAX_MIN_X}]) "
                       f"holds for only {res['origin_ok_records']}/{res['records']} records")
    if res["negative_values"] > MAX_NEGATIVE_FRACTION * n:
        raise SdfError(f"{name}: {res['negative_values']} negative x values")


def cmd_check_prefix(a):
    m = SHARD_RE.match(a.shard_name)
    data, eof = decompress_prefix(a.prefix)
    res = parse_records_fixed(data, int(m.group(1)), int(m.group(2)))
    st = stats_of(res["xs"])
    check_sample(a.shard_name, res, st)
    print(f"OK {a.shard_name} records={res['records']} values={len(res['xs'])} "
          f"cids={res['first_cid']}-{res['last_cid']} skipped={len(res['skipped'])} "
          f"distinct={st['distinct']} top_share={st['top_value_share']:.4f} "
          f"range={st['min']}..{st['max']} stream_eof={eof}")
    print(f"SHA256 {sha256_file(a.prefix)}")


def check_downloads(shards, downloads):
    sums_path = os.path.join(downloads, "SHA256SUMS")
    sums = {}
    for line in open(sums_path, encoding="utf-8"):
        h, n = line.split()
        sums[n] = h
    for s in shards:
        p = os.path.join(downloads, s["stem"] + ".prefix.gz")
        if s["stem"] + ".prefix.gz" not in sums:
            raise SystemExit(f"FATAL: {p} missing from SHA256SUMS")
        if sha256_file(p) != sums[s["stem"] + ".prefix.gz"]:
            raise SystemExit(f"FATAL: SHA-256 mismatch for {p}")
    return sums


def cmd_build(a):
    shards = load_shards(a.shards)
    sums = check_downloads(shards, a.downloads)
    out_dir = os.path.join(a.samples_dir, SERIES_ID)
    os.makedirs(out_dir, exist_ok=True)
    for f in os.listdir(out_dir):
        if f.endswith(".bin"):
            os.remove(os.path.join(out_dir, f))
    os.makedirs(os.path.dirname(a.index), exist_ok=True)
    os.makedirs(os.path.dirname(a.stats), exist_ok=True)
    rows, per_shard = [], []
    tot_vals = tot_bytes = 0
    for s in shards:
        p = os.path.join(a.downloads, s["stem"] + ".prefix.gz")
        data, eof = decompress_prefix(p)
        res = parse_records_fixed(data, s["cid_lo"], s["cid_hi"])
        st = stats_of(res["xs"])
        check_sample(s["name"], res, st)
        payload = struct.pack(f"<{len(res['xs'])}d", *res["xs"])
        out = os.path.join(out_dir, s["stem"] + ".bin")
        with open(out + ".tmp", "wb") as f:
            f.write(payload)
        os.replace(out + ".tmp", out)
        row = {
            "dataset_id": DATASET_ID, "series_id": SERIES_ID,
            "sample_path": os.path.relpath(out, a.data_root),
            "numeric_kind": "float", "bit_width": 64, "float_format": "ieee754",
            "endianness": "little", "element_size_bytes": 8,
            "sample_size_bytes": len(payload), "value_count": len(res["xs"]),
            "source_shard": s["name"], "source_shard_md5": s["md5"],
            "source_prefix_sha256": sums[s["stem"] + ".prefix.gz"],
            "record_count": res["records"], "atom_count": res["atoms"],
            "first_cid": res["first_cid"], "last_cid": res["last_cid"],
            "skipped_records": len(res["skipped"]),
            "min": st["min"], "max": st["max"], "distinct_values": st["distinct"],
            "top_value": st["top_value"], "top_value_share": round(st["top_value_share"], 6),
            "sha256": hashlib.sha256(payload).hexdigest(),
        }
        rows.append(row)
        per_shard.append({"shard": s["name"], "records": res["records"], "values": len(res["xs"]),
                          "skipped": res["skipped"][:50], "skipped_count": len(res["skipped"]),
                          "origin_ok_records": res["origin_ok_records"],
                          "negative_values": res["negative_values"],
                          "decompressed_complete_bytes": res["complete_text_bytes"],
                          "distinct_f32_exact_fraction": round(st["distinct_f32_exact_fraction"], 6)})
        tot_vals += len(res["xs"])
        tot_bytes += len(payload)
        print(f"sample {s['stem']} records={res['records']} values={len(res['xs'])} "
              f"cids={res['first_cid']}-{res['last_cid']} skipped={len(res['skipped'])} "
              f"distinct={st['distinct']} top={st['top_value']}@{st['top_value_share']:.4f} "
              f"range={st['min']}..{st['max']}", flush=True)
    with open(a.index + ".tmp", "w", encoding="utf-8") as f:
        for r in rows:
            f.write(json.dumps(r, sort_keys=True) + "\n")
    os.replace(a.index + ".tmp", a.index)
    with open(a.stats, "w", encoding="utf-8") as f:
        json.dump({"dataset_id": DATASET_ID, "samples": len(rows), "values": tot_vals,
                   "bytes": tot_bytes, "per_shard": per_shard}, f, indent=1)
    print(f"build_total samples={len(rows)} values={tot_vals} bytes={tot_bytes}")


# --------------------------------------------------------------------------
# Verify parser: gzip.GzipFile line reader + whitespace tokens (independent)
# --------------------------------------------------------------------------

# Pattern-based (not column-based) atom line split: every coordinate has
# exactly four decimals, so run-together fields such as "4.501012333.4004"
# (x = 4.5010, y = 12333.4004) still split unambiguously.
ATOM_LINE_RE = re.compile(r"^\s*(-?\d+\.\d{4})\s*(-?\d+\.\d{4})\s*(-?\d+\.\d{4})\s+([A-Za-z]\S*)\s")


def reread_tokens(path):
    """Line reader over the truncated gzip; returns x values of complete records."""
    data = bytearray()
    with open(path, "rb") as raw:
        gz = gzip.GzipFile(fileobj=raw)
        try:
            while True:
                # read1: at most one underlying read per call, so the EOFError
                # raised at the cut cannot discard already-decoded bytes
                # (read(n) loses its partially filled buffer on EOFError).
                chunk = gz.read1(1 << 16)
                if not chunk:
                    break
                data += chunk
        except EOFError:
            pass  # truncated stream: keep everything decoded before the cut
    lines = io.BytesIO(bytes(data)).readlines()
    # Anything after the last '$$$$' line (and a final unterminated line) is partial.
    last = max(i for i, l in enumerate(lines) if l == b"$$$$\n")
    xs, cids = [], []
    n_skipped = 0
    state, cid, natoms, seen, rec_x, big = "title", None, 0, 0, [], False
    for l in lines[: last + 1]:
        s = l.decode("latin-1").rstrip("\n")
        if state == "title":
            cid = int(s)
            state, k = "hdr", 0
        elif state == "hdr":
            k += 1
            if k == 3:  # counts line
                v = s.rstrip().endswith("V3000")
                natoms = 0 if v else int(s[0:3])
                state = "skip" if natoms == 0 else "atoms"
                seen, rec_x, big = 0, [], False
                if natoms == 0:
                    n_skipped += 1
        elif state == "atoms":
            mt = ATOM_LINE_RE.match(s)
            t = mt.groups() if mt else None
            if t is None:
                raise SystemExit(f"FATAL(verify): CID {cid}: atom line {s!r}")
            if float(t[2]) != 0.0:
                raise SystemExit(f"FATAL(verify): CID {cid}: non-zero z")
            rec_x.append(float(t[0]))
            # same missing-value policy as the build: a record with any
            # |x| or |y| >= MAX_ABS_X is a failed layout and is dropped whole
            if abs(float(t[0])) >= MAX_ABS_X or abs(float(t[1])) >= MAX_ABS_X:
                big = True
            seen += 1
            if seen == natoms:
                state = "after_atoms"
        elif state == "after_atoms":
            # The line after the declared atoms must not look like another atom line.
            if ATOM_LINE_RE.match(s):
                raise SystemExit(f"FATAL(verify): CID {cid}: more atom lines than declared")
            if s == "$$$$":
                raise SystemExit(f"FATAL(verify): CID {cid}: record ends right after atom block")
            state = "tail"
        elif state in ("tail", "skip"):
            if s == "$$$$":
                if state == "tail":
                    if big:
                        n_skipped += 1
                    else:
                        xs.extend(rec_x)
                        cids.append(cid)
                state = "title"
    if state != "title":
        raise SystemExit("FATAL(verify): prefix did not end on a record boundary")
    return xs, cids, n_skipped


def parse_manifest_series(path):
    txt = open(path, encoding="utf-8").read()
    def grab(key):
        m = re.search(rf"^{key}\s*=\s*(\d+)\s*$", txt, re.M)
        return int(m.group(1)) if m else None
    return grab("sample_count"), grab("total_size_bytes")


def cmd_verify(a):
    shards = load_shards(a.shards)
    check_downloads(shards, a.downloads)
    rows = [json.loads(l) for l in open(a.index, encoding="utf-8") if l.strip()]
    by_shard = {r["source_shard"]: r for r in rows}
    if len(rows) != len(shards) or set(by_shard) != {s["name"] for s in shards}:
        raise SystemExit(f"FATAL: index has {len(rows)} rows for {len(shards)} pinned shards")
    out_dir = os.path.join(a.samples_dir, SERIES_ID)
    bins = sorted(f for f in os.listdir(out_dir) if f.endswith(".bin"))
    if len(bins) != len(shards):
        raise SystemExit(f"FATAL: {len(bins)} sample files for {len(shards)} shards")
    seen_hash = set()
    tot_vals = tot_bytes = 0
    for s in shards:
        r = by_shard[s["name"]]
        p = os.path.join(a.downloads, s["stem"] + ".prefix.gz")
        xs, cids, n_skipped = reread_tokens(p)
        if n_skipped != r["skipped_records"]:
            raise SystemExit(f"FATAL: {s['name']}: skipped {n_skipped} records, index says {r['skipped_records']}")
        if not cids or cids != sorted(set(cids)) or cids[0] < s["cid_lo"] or cids[-1] > s["cid_hi"]:
            raise SystemExit(f"FATAL: {s['name']}: CID order/range check failed")
        expect = struct.pack(f"<{len(xs)}d", *xs)
        path = os.path.join(a.data_root, r["sample_path"])
        got = open(path, "rb").read()
        if got != expect:
            raise SystemExit(f"FATAL: {s['name']}: sample bytes differ from independent re-derivation")
        h = hashlib.sha256(got).hexdigest()
        if h != r["sha256"] or h in seen_hash:
            raise SystemExit(f"FATAL: {s['name']}: hash mismatch or duplicate sample")
        seen_hash.add(h)
        n = len(got) // 8
        stored = struct.unpack(f"<{n}d", got)
        st_min, st_max = min(stored), max(stored)
        c = Counter(stored)
        top_share = c.most_common(1)[0][1] / n
        if (r["value_count"] != n or r["sample_size_bytes"] != len(got) or r["min"] != st_min
                or r["max"] != st_max or r["distinct_values"] != len(c)
                or r["record_count"] != len(cids) or r["first_cid"] != cids[0]
                or r["last_cid"] != cids[-1]):
            raise SystemExit(f"FATAL: {s['name']}: index row disagrees with sample")
        for k, v in (("dataset_id", DATASET_ID), ("series_id", SERIES_ID), ("numeric_kind", "float"),
                     ("bit_width", 64), ("float_format", "ieee754"), ("endianness", "little"),
                     ("element_size_bytes", 8)):
            if r[k] != v:
                raise SystemExit(f"FATAL: {s['name']}: index {k}={r[k]!r}")
        if (n < MIN_VALUES_PER_SAMPLE or len(c) < MIN_DISTINCT or top_share > MAX_TOP_VALUE_SHARE
                or st_min == st_max or not all(math.isfinite(v) and abs(v) < MAX_ABS_X for v in (st_min, st_max))):
            raise SystemExit(f"FATAL: {s['name']}: degenerate or out-of-domain sample")
        tot_vals += n
        tot_bytes += len(got)
        print(f"verified {s['stem']} values={n} records={len(cids)} distinct={len(c)} top_share={top_share:.4f}")
    sc, tb = parse_manifest_series(a.manifest)
    if sc != len(rows) or tb != tot_bytes:
        raise SystemExit(f"FATAL: manifest sample_count/total_size_bytes {sc}/{tb} != realized {len(rows)}/{tot_bytes}")
    print(f"verify_total samples={len(rows)} values={tot_vals} bytes={tot_bytes}")


# --------------------------------------------------------------------------
# Self-test on synthetic data
# --------------------------------------------------------------------------

def _synthetic_record(cid, atoms):
    out = [f"{cid}", "  -OEChem-12202608182D", ""]
    out.append(f"{len(atoms):3d}{max(len(atoms) - 1, 0):3d}  0     0  0  0  0  0  0999 V2000")
    for x, y, el in atoms:
        out.append(f"{x:10.4f}{y:10.4f}{0.0:10.4f} {el:<3} 0  0  0  0  0  0  0  0  0  0  0  0")
    for i in range(1, len(atoms)):
        out.append(f"{i:3d}{i + 1:3d}  1  0  0  0  0")
    out += ["M  END", "> <PUBCHEM_COMPOUND_CID>", f"{cid}", "", "$$$$"]
    return "\n".join(out) + "\n"


def cmd_selftest(a):
    import random
    rnd = random.Random(7)
    recs, expect = [], []
    for cid in range(1, 400):
        n = rnd.randint(1, 120)
        atoms = [(2.0 + round(rnd.uniform(0, 25), 4) if i else 2.0, round(rnd.uniform(-9, 9), 4),
                  rnd.choice(["C", "N", "O", "H", "Cl"])) for i in range(n)]
        if cid in (5, 77):  # failed layouts: the whole record must be dropped
            atoms[-1] = (99999.9999, 0.0, "Zr") if cid == 5 else (4.501, 12333.4004, "Zr")
        recs.append(_synthetic_record(cid, atoms))
        expect.append([] if cid in (5, 77) else [float(f"{x:.4f}") for x, _, _ in atoms])
    # a >99-atom counts line runs columns together ("108107"): exercised by n up to 120
    blob = gzip.compress("".join(recs).encode("ascii"), 6)
    cut = int(len(blob) * 0.83)
    path = os.path.join(a.tmpdir, "synthetic_prefix.gz")
    open(path, "wb").write(blob[:cut])
    data, eof = decompress_prefix(path)
    assert not eof
    res = parse_records_fixed(data, 1, 500000)
    k = res["records"] + len(res["skipped"])
    assert 100 < k < len(recs), k
    assert [c for c, why in res["skipped"]] == [5, 77], res["skipped"]
    flat = [v for e in expect[:k] for v in e]
    assert res["xs"] == flat, "fixed-column parser mismatch"
    xs2, cids2, n_skip2 = reread_tokens(path)
    assert xs2 == flat and cids2 == [c for c in range(1, k + 1) if c not in (5, 77)], "token parser mismatch"
    assert n_skip2 == 2, n_skip2
    # z != 0 must be fatal
    bad = _synthetic_record(1, [(2.0, 0.0, "C")]).replace("    0.0000 C", "    0.5000 C", 1)
    try:
        parse_records_fixed(bad.encode(), 1, 10)
        raise AssertionError("z check missed")
    except SdfError:
        pass
    print(f"selftest OK: {k} complete records of {len(recs)}, {len(flat)} values, cut at {cut}/{len(blob)} bytes")


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("check-prefix")
    p.add_argument("prefix")
    p.add_argument("shard_name")
    for name in ("build", "verify"):
        p = sub.add_parser(name)
        p.add_argument("--shards", required=True)
        p.add_argument("--downloads", required=True)
        p.add_argument("--samples-dir", required=True)
        p.add_argument("--index", required=True)
        p.add_argument("--stats", required=True)
        p.add_argument("--data-root", required=True)
        if name == "verify":
            p.add_argument("--manifest", required=True)
    p = sub.add_parser("selftest")
    p.add_argument("--tmpdir", required=True)
    a = ap.parse_args()
    try:
        {"check-prefix": cmd_check_prefix, "build": cmd_build, "verify": cmd_verify,
         "selftest": cmd_selftest}[a.cmd](a)
    except SdfError as e:
        raise SystemExit(f"FATAL: {e}")


if __name__ == "__main__":
    main()
