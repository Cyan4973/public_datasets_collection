"""Independent verifier for the NOE upper-limit float64 samples.

Re-derives every entry from the downloaded NEF files with a separate,
regex-based STAR reader (no code shared with nef_build.py), re-applies the
same selection rules, and checks samples, index, stats, and manifest totals.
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
from collections import Counter

DATASET_ID = "wwpdb_nmr_nef_cyana_noe_distance_upper_limit_f64"
SERIES_ID = DATASET_ID

TOKEN = re.compile(r"""'(?:[^']|'(?=\S))*'(?=\s|$)|"(?:[^"]|"(?=\S))*"(?=\s|$)|\S+""")
LATTICE = re.compile(r"^\d+(?:\.\d{1,2})?$")
TWO_DEC = re.compile(r"^\d+\.\d\d$")
P = "_nef_distance_restraint."


def tokens(fh):
    """Yield (text, is_value_literal) STAR tokens; semicolon fields as literals."""
    semi = None
    for line in fh:
        line = line.rstrip("\r\n")
        if semi is not None:
            if line[:1] == ";":
                yield ("\n".join(semi), True)
                semi = None
                line = line[1:]
            else:
                semi.append(line)
                continue
        elif line[:1] == ";":
            semi = [line[1:]]
            continue
        for m in TOKEN.finditer(line):
            t = m.group(0)
            if t[0] == "#":
                break
            if len(t) >= 2 and t[0] in "'\"" and t[-1] == t[0]:
                yield (t[1:-1], True)
            else:
                yield (t, False)
    if semi is not None:
        raise ValueError("unterminated ; field")


def noe_lists(fh):
    """Return [(framecode, origin, [(tags, flat_values)])] for distance-list saveframes."""
    frames = []
    frame = None
    state = "top"      # top | tag | ltags | lvals
    tag = None
    ltags = lvals = None
    toks = tokens(fh)

    def end_loop():
        if frame is not None and ltags:
            frame["loops"].append((ltags, lvals))

    for t, lit in toks:
        if state in ("ltags", "lvals"):
            if not lit and state == "ltags" and t.startswith("_"):
                ltags.append(t)
                continue
            if not lit and (t.startswith("_") or t.lower() in ("loop_", "stop_")
                            or t.lower().startswith(("save_", "data_"))):
                end_loop()
                state = "top"
                if t.lower() == "stop_":
                    continue
            else:
                state = "lvals"
                lvals.append(t)
                continue
        if state == "tag":
            if frame is not None:
                frame["items"][tag] = t
            state = "top"
            continue
        lt = t.lower()
        if lt == "loop_":
            ltags, lvals, state = [], [], "ltags"
        elif lt.startswith("save_"):
            if frame is not None:
                frames.append(frame)
            frame = {"name": t[5:], "items": {}, "loops": []} if len(t) > 5 else None
        elif lt.startswith("data_"):
            pass
        elif t.startswith("_"):
            tag, state = t, "tag"
        else:
            raise ValueError("unexpected token %r" % t)
    if state in ("ltags", "lvals"):
        end_loop()
    if frame is not None:
        frames.append(frame)
    out = []
    for fr in frames:
        it = fr["items"]
        if it.get("_nef_distance_restraint_list.sf_category") != "nef_distance_restraint_list":
            continue
        loops = [(lt_, lv) for lt_, lv in fr["loops"] if lt_[0].startswith(P)]
        out.append((it.get("_nef_distance_restraint_list.sf_framecode", fr["name"]),
                    it.get("_nef_distance_restraint_list.restraint_origin"), loops))
    return out


def is_f32(v):
    return struct.unpack("<f", struct.pack("<f", v))[0] == v


def derive(path):
    """Return (list_of_float_values or None, kept_framecodes)."""
    with gzip.open(path, "rt", encoding="utf-8") as fh:
        lists = noe_lists(fh)
    emitted = set()
    covered = set()   # atom pairs (no bound) of lists kept so far
    toks_out = []
    kept = []
    for fc, origin, loops in lists:
        if origin is None or origin.strip().lower() != "noe":
            continue
        recs = []
        for ltags, lvals in loops:
            w = len(ltags)
            if len(lvals) % w:
                raise ValueError("%s: ragged loop in %s" % (path, fc))
            pos = {name: i for i, name in enumerate(ltags)}
            ri = pos[P + "restraint_id"]
            ui = pos[P + "upper_limit"]
            ka = [pos.get(P + x) for x in ("chain_code_1", "sequence_code_1", "atom_name_1")]
            kb = [pos.get(P + x) for x in ("chain_code_2", "sequence_code_2", "atom_name_2")]
            first = set()
            for s in range(0, len(lvals), w):
                row = lvals[s:s + w]
                if row[ri] in first:
                    continue
                first.add(row[ri])
                if row[ui] in (".", "?"):
                    continue
                a = tuple("" if i is None else row[i] for i in ka)
                b = tuple("" if i is None else row[i] for i in kb)
                recs.append((tuple(sorted((a, b))), row[ui]))
        if not recs:
            continue
        if not all(LATTICE.match(u) for _, u in recs):
            continue
        if not any(TWO_DEC.match(u) for _, u in recs):
            continue
        if sum(is_f32(float(u)) for _, u in recs) / len(recs) >= 0.25:
            continue
        mine = set(k for k, _ in recs)
        if kept and 2 * len(mine & covered) >= len(mine):
            continue          # re-deposited version of an earlier kept list
        covered.update(mine)
        kept.append(fc)
        new = [r for r in recs if r not in emitted]
        emitted.update(new)
        toks_out.extend(u for _, u in new)
    if not toks_out:
        return None, kept
    vals = [float(u) for u in toks_out]
    c = Counter(vals)
    if len(vals) < 500 or len(c) < 50:
        return None, kept
    if sum(map(is_f32, vals)) / len(vals) >= 0.25:
        return None, kept
    if c.most_common(1)[0][1] / len(vals) >= 0.80:
        return None, kept
    if min(vals) < 1.5 or max(vals) > 15.0:
        return None, kept
    return vals, kept


def fail(msg):
    print("VERIFY FAIL: " + msg, file=sys.stderr)
    sys.exit(1)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--manifest", required=True)
    ap.add_argument("--file-list", required=True)
    ap.add_argument("--status", required=True)
    ap.add_argument("--nef-dir", required=True)
    ap.add_argument("--index", required=True)
    ap.add_argument("--stats", required=True)
    ap.add_argument("--data-root", required=True)
    a = ap.parse_args()

    manifest = tomllib.load(open(a.manifest, "rb"))
    series = [s for s in manifest["series"] if s.get("role") == "primary"]
    if len(series) != 1 or series[0]["id"] != SERIES_ID:
        fail("manifest must declare exactly one primary series %s" % SERIES_ID)
    ms = series[0]

    rows = [json.loads(l) for l in open(a.index) if l.strip()]
    by_pid = {}
    for r in rows:
        for k, v in (("dataset_id", DATASET_ID), ("series_id", SERIES_ID), ("numeric_kind", "float"),
                     ("bit_width", 64), ("endianness", "little"), ("element_size_bytes", 8),
                     ("float_format", "ieee754")):
            if r.get(k) != v:
                fail("index field %s=%r for %s" % (k, r.get(k), r.get("sample_path")))
        if r["pdb_id"] in by_pid:
            fail("duplicate pdb_id %s" % r["pdb_id"])
        by_pid[r["pdb_id"]] = r
    sha_seen = Counter(r["sample_sha256"] for r in rows)
    if sha_seen and sha_seen.most_common(1)[0][1] > 1:
        fail("index rows share sample_sha256 %s" % sha_seen.most_common(1)[0][0])

    ok = {}
    for line in open(a.status):
        p = line.rstrip("\n").split("\t")
        if p[1] == "ok":
            ok[p[0]] = p[3]
    pins = sorted(l.split("\t")[0] for l in open(a.file_list).read().splitlines()[1:])

    derived_pids = []
    first_owner = {}      # derived payload sha256 -> earliest qualifying pdb_id
    n_dup = 0
    total_vals = total_bytes = 0
    all_distinct = set()
    for n, pid in enumerate(pins):
        if pid not in ok:
            if pid in by_pid:
                fail("%s indexed but not downloaded" % pid)
            continue
        path = os.path.join(a.nef_dir, pid + "_nmr-data.nef.gz")
        raw = open(path, "rb").read()
        if hashlib.sha256(raw).hexdigest() != ok[pid]:
            fail("source sha256 mismatch %s" % pid)
        vals, kept = derive(path)
        if vals is None:
            if pid in by_pid:
                fail("%s indexed but the independent derivation rejects it" % pid)
            continue
        expect = struct.pack("<%dd" % len(vals), *vals)
        h = hashlib.sha256(expect).hexdigest()
        if h in first_owner:
            n_dup += 1
            if pid in by_pid:
                fail("%s is byte-identical to earlier entry %s but is indexed" % (pid, first_owner[h]))
            continue
        first_owner[h] = pid
        derived_pids.append(pid)
        r = by_pid.get(pid)
        if r is None:
            fail("%s qualifies but is missing from the index" % pid)
        sp = os.path.join(a.data_root, r["sample_path"])
        got = open(sp, "rb").read()
        if got != expect:
            fail("sample bytes differ for %s" % pid)
        if (r["value_count"] != len(vals) or r["sample_size_bytes"] != len(got)
                or len(got) != 8 * len(vals)):
            fail("index counts wrong for %s" % pid)
        if r["sample_sha256"] != hashlib.sha256(got).hexdigest():
            fail("sample sha256 wrong for %s" % pid)
        if r["source_sha256"] != ok[pid]:
            fail("source sha256 in index wrong for %s" % pid)
        if r["noe_lists"] != kept:
            fail("kept list framecodes differ for %s: %s vs %s" % (pid, r["noe_lists"], kept))
        stored = struct.unpack("<%dd" % len(vals), got)
        if any(not math.isfinite(v) for v in stored):
            fail("non-finite value in %s" % pid)
        if r["min"] != min(stored) or r["max"] != max(stored):
            fail("index min/max differ from stored values for %s" % pid)
        if len(set(stored)) < 50:
            fail("degenerate sample %s" % pid)
        all_distinct.update(stored)
        total_vals += len(vals)
        total_bytes += len(got)
        if (n + 1) % 500 == 0:
            print("checked %d/%d pinned entries, %d samples so far" % (n + 1, len(pins), len(derived_pids)))

    if sorted(derived_pids) != sorted(by_pid):
        fail("index pdb ids differ from independent derivation")
    series_dir = os.path.join(a.data_root, "samples", DATASET_ID, SERIES_ID)
    on_disk = sorted(f for f in os.listdir(series_dir) if f.endswith(".bin"))
    if on_disk != sorted(pid + ".bin" for pid in derived_pids):
        fail("stray or missing sample files in %s" % series_dir)
    counts = sorted(r["value_count"] for r in rows)
    median = counts[len(counts) // 2]
    if total_vals < 10000 or median < 1000:
        fail("below floor: values=%d median=%d" % (total_vals, median))
    if total_bytes > 1_000_000_000:
        fail("above 1 GB cap")
    if len(all_distinct) < 100:
        fail("series degenerate across samples")
    if ms["sample_count"] != len(rows) or ms["total_size_bytes"] != total_bytes:
        fail("manifest sample_count/total_size_bytes (%s/%s) != realized (%d/%d)"
             % (ms["sample_count"], ms["total_size_bytes"], len(rows), total_bytes))
    stats = json.load(open(a.stats))
    if stats["samples"] != len(rows) or stats["values"] != total_vals or stats["bytes"] != total_bytes:
        fail("ingest_stats.json disagrees with verified totals")
    if stats.get("duplicate_samples_excluded") != n_dup:
        fail("ingest_stats duplicate_samples_excluded %r != derived %d"
             % (stats.get("duplicate_samples_excluded"), n_dup))
    print("VERIFY OK samples=%d values=%d bytes=%d median_values=%d distinct_values=%d duplicate_samples=%d"
          % (len(rows), total_vals, total_bytes, median, len(all_distinct), n_dup))


if __name__ == "__main__":
    main()
