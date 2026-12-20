#!/usr/bin/env python3
"""Independent re-derivation and checks for the MAVEN STATIC d6 epoch recipe.

Does NOT import cdf3.py or maven_d6.py: it walks the CDF v3 records itself
(CDR -> GDR -> zVDR chain -> 'epoch' / 'time_unix' / 'num_dists' VDRs ->
VXR tree (VXRnext chain + nested VXRs) -> VVR / CVVR leaves), applies the same
day policy (FILLVAL, VALIDMIN/VALIDMAX, backward step, UTC-day window,
time_unix agreement, minimum event count), and checks:

* every pinned day is either emitted (byte-identical little-endian int64
  re-derivation) or listed in ingest_stats.json with the same drop reason;
* samples.jsonl fields (paths, sizes, counts, min/max from stored int64,
  ties) and no stray sample files;
* value grid per sample: the lowest set bit of the OR of all stored values
  must be 64 ns if the sample max < 2**59 and 128 ns if the sample min
  >= 2**59 (float64 ulp of the ns value in the L2 software); a sample that
  straddles 2**59 fails; it must equal the index field value_grid_ns;
* non-degeneracy per sample (>= 1,000 values, strictly more than 99% of the
  values distinct, at least 20 distinct consecutive deltas);
* repository floors and manifest sample_count / total_size_bytes.
"""
from __future__ import annotations

import argparse
import calendar
import datetime as dt
import json
import struct
import sys
import tomllib
import zlib
from pathlib import Path

DATASET_ID = "cdaweb_maven_static_d6_ion_event_epoch_tt2000_i64"
SERIES_ID = "event_epoch_tt2000_i64"
FILL = -(2**63)
MIN_EVENTS = 1000
MARGIN = 300_000_000_000
TOL = 512
GRID_SPLIT = 2**59  # float64 ulp of the ns value: 64 ns below, 128 ns at/above
LEAPS = ((2006, 1, 1), (2009, 1, 1), (2012, 7, 1), (2015, 7, 1), (2017, 1, 1))


class Bad(Exception):
    pass


class Drop(Exception):
    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


def be(fmt: str, buf: bytes, off: int):
    return struct.unpack_from(">" + fmt, buf, off)


def walk_vars(img: bytes) -> dict[str, dict]:
    if be("II", img, 0) != (0xCDF30001, 0x0000FFFF):
        raise Bad("not an uncompressed CDF v3")
    _sz, typ, gdr = be("qiq", img, 8)
    if typ != 1:
        raise Bad("no CDR")
    encoding = be("i", img, 8 + 28)[0]
    if encoding != 1:
        raise Bad(f"encoding {encoding}")
    if be("i", img, gdr + 8)[0] != 2:
        raise Bad("no GDR")
    zhead = be("q", img, gdr + 20)[0]
    out = {}
    off, guard = zhead, 0
    while off:
        guard += 1
        if guard > 10000:
            raise Bad("zVDR loop")
        if be("i", img, off + 8)[0] != 8:
            raise Bad("bad zVDR")
        nxt, dtype, maxrec, vxr = be("qiiq", img, off + 12)
        flags, srec = be("ii", img, off + 44)
        nelems, num, cpr = be("iiq", img, off + 64)
        name = img[off + 84: off + 340].split(b"\x00", 1)[0].decode()
        ndims = be("i", img, off + 340)[0]
        out[name] = {"dtype": dtype, "maxrec": maxrec, "vxr": vxr, "flags": flags, "sparse": srec,
                     "nelems": nelems, "num": num, "cpr": cpr, "ndims": ndims}
        off = nxt
    return out


def leaves(img: bytes, head: int, depth: int = 0):
    if depth > 8:
        raise Bad("VXR depth")
    off = head
    while off:
        if be("i", img, off + 8)[0] != 6:
            raise Bad("bad VXR")
        nxt, nent, nused = be("qii", img, off + 12)
        f = be(f"{nent}i", img, off + 28)
        la = be(f"{nent}i", img, off + 28 + 4 * nent)
        o = be(f"{nent}q", img, off + 28 + 8 * nent)
        for k in range(nused):
            t = be("i", img, o[k] + 8)[0]
            if t == 6:
                yield from leaves(img, o[k], depth + 1)
            else:
                yield f[k], la[k], o[k], t
        off = nxt


def records(img: bytes, v: dict, width: int) -> tuple[bytes, int]:
    parts, nxt, ncvvr = [], 0, 0
    for first, last, off, t in leaves(img, v["vxr"]):
        if first != nxt:
            raise Bad("gap in records")
        want = (last - first + 1) * width * v["nelems"]
        size = be("q", img, off)[0]
        if t == 7:
            parts.append(img[off + 12: off + 12 + want])
            if size - 12 < want:
                raise Bad("short VVR")
        elif t == 13:
            clen = be("q", img, off + 16)[0]
            data = zlib.decompress(img[off + 24: off + 24 + clen], 16 + zlib.MAX_WBITS)
            if len(data) != want:
                raise Bad("CVVR size")
            parts.append(data)
            ncvvr += 1
        else:
            raise Bad(f"leaf type {t}")
        nxt = last + 1
    if nxt != v["maxrec"] + 1:
        raise Bad("record count != MaxRec+1")
    return b"".join(parts), ncvvr


def leaps(d: dt.date) -> int:
    return sum(d >= dt.date(*x) for x in LEAPS)


def midnight_tt(d: dt.date) -> int:
    return (calendar.timegm(d.timetuple()) + leaps(d) - 946727935) * 10**9 - 816_000_000


def rederive(path: Path, day: str) -> tuple[list[int], int]:
    img = path.read_bytes()
    vs = walk_vars(img)
    ev = vs.get("epoch")
    if not ev or ev["dtype"] != 33 or ev["ndims"] != 0 or ev["nelems"] != 1 or ev["sparse"]:
        raise Bad("epoch layout")
    if ev["flags"] & 4:
        raise Bad("epoch compressed")
    blob, ncv = records(img, ev, 8)
    if ncv:
        raise Bad("epoch CVVR")
    n = len(blob) // 8
    nd, _ = records(img, vs["num_dists"], 4)
    if be("i", nd, 0)[0] != n:
        raise Bad("num_dists mismatch")
    ep = list(struct.unpack(f">{n}q", blob))
    if n < MIN_EVENTS:
        raise Drop("too_few_events")
    if FILL in ep:
        raise Drop("fill_value")
    # VALIDMIN/VALIDMAX of the pinned layout (checked against the attributes by maven_d6.py)
    if min(ep) < 438004867184000000 or max(ep) > 1293883209184000000:
        raise Drop("outside_valid_range")
    ties = 0
    for i in range(1, n):
        if ep[i] < ep[i - 1]:
            raise Drop("nonmonotonic")
        ties += ep[i] == ep[i - 1]
    d = dt.date(int(day[:4]), int(day[4:6]), int(day[6:]))
    nd1 = d + dt.timedelta(days=1)
    if ep[0] < midnight_tt(d) - MARGIN or ep[-1] > midnight_tt(nd1) + MARGIN:
        raise Drop("outside_utc_day")
    tub, _ = records(img, vs["time_unix"], 8)
    tu = struct.unpack(f">{n}d", tub)
    offs = [(leaps(x) - 946727935) * 10**9 - 816_000_000 for x in (d, nd1)]
    for e, t in zip(ep, tu):
        r = e - round(t * 1e9)
        if min(abs(r - o) for o in offs) > TOL:
            raise Drop("time_unix_mismatch")
    return ep, ties


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--downloads", required=True, type=Path)
    ap.add_argument("--recipe-dir", required=True, type=Path)
    ap.add_argument("--data-root", required=True, type=Path)
    a = ap.parse_args()
    root = a.data_root
    lines = (a.recipe_dir / "sources.tsv").read_text().splitlines()[1:]
    pinned = [ln.split("\t") for ln in lines if ln]
    stats = json.loads((root / "filtered" / DATASET_ID / "ingest_stats.json").read_text())
    drops = {x["day"]: x["reason"] for x in stats["dropped_days"]}
    idx = [json.loads(x) for x in (root / "index" / DATASET_ID / "samples.jsonl").read_text().splitlines() if x]
    by_day = {r["day"]: r for r in idx}
    if len(by_day) != len(idx):
        raise SystemExit("duplicate days in index")
    errors = []
    seen_files = set()
    grid_counts: dict[int, int] = {}
    for day, rev, key, size, _etag, _lm in pinned:
        f = a.downloads / "days" / Path(key).name
        if not f.is_file() or f.stat().st_size != int(size):
            errors.append(f"{day}: local file missing")
            continue
        try:
            ep, ties = rederive(f, day)
        except Drop as exc:
            if drops.get(day) != exc.reason or day in by_day:
                errors.append(f"{day}: verify drops ({exc.reason}) but build recorded {drops.get(day)!r}")
            continue
        except (Bad, struct.error, zlib.error, KeyError) as exc:
            errors.append(f"{day}: structural failure {exc}")
            continue
        r = by_day.get(day)
        if r is None:
            errors.append(f"{day}: verify keeps the day but it is not in the index")
            continue
        want = struct.pack(f"<{len(ep)}q", *ep)
        sp = root / r["sample_path"]
        got = sp.read_bytes()
        seen_files.add(sp.name)
        if got != want:
            errors.append(f"{day}: sample bytes differ from re-derivation")
            continue
        stored = struct.unpack(f"<{len(got) // 8}q", got)
        exp = {"dataset_id": DATASET_ID, "series_id": SERIES_ID, "numeric_kind": "int", "bit_width": 64,
               "endianness": "little", "element_size_bytes": 8, "sample_size_bytes": len(got),
               "value_count": len(stored), "min": min(stored), "max": max(stored),
               "tied_consecutive_epochs": ties, "revision": rev, "source_key": key,
               "sample_path": f"samples/{DATASET_ID}/{SERIES_ID}/{day}.i64"}
        for k, v in exp.items():
            if r.get(k) != v:
                errors.append(f"{day}: index {k}={r.get(k)!r}, expected {v!r}")
        acc = 0
        for v in stored:
            acc |= v
        grid = acc & -acc
        lo, hi = min(stored), max(stored)
        if hi < GRID_SPLIT:
            want_grid = 64
        elif lo >= GRID_SPLIT:
            want_grid = 128
        else:
            want_grid = None
            errors.append(f"{day}: sample straddles 2**59 ns ({lo}..{hi})")
        if want_grid is not None and grid != want_grid:
            errors.append(f"{day}: value grid {grid} ns, expected {want_grid} ns (float64 ulp era)")
        if r.get("value_grid_ns") != grid:
            errors.append(f"{day}: index value_grid_ns={r.get('value_grid_ns')!r}, re-derived {grid}")
        grid_counts[grid] = grid_counts.get(grid, 0) + 1
        distinct = len(set(stored))
        deltas = {stored[i + 1] - stored[i] for i in range(min(len(stored) - 1, 200000))}
        if len(stored) < 1000 or distinct <= 0.99 * len(stored) or len(deltas) < 20:
            errors.append(f"{day}: degenerate sample (n={len(stored)}, distinct={distinct}, deltas={len(deltas)})")
    extra = {p.name for p in (root / "samples" / DATASET_ID / SERIES_ID).iterdir()} - seen_files
    if extra:
        errors.append(f"stray sample files: {sorted(extra)[:5]}")
    if set(by_day) - {p[0] for p in pinned}:
        errors.append("index has days that are not pinned")
    counts = sorted(r["value_count"] for r in idx)
    total_v = sum(counts)
    total_b = sum(r["sample_size_bytes"] for r in idx)
    median = counts[len(counts) // 2] if len(counts) % 2 else (counts[len(counts) // 2 - 1] + counts[len(counts) // 2]) / 2
    if not (total_v >= 10000 or total_b >= 100_000) or median < 1000:
        errors.append(f"floors not met: values={total_v} bytes={total_b} median={median}")
    if total_b > 1_000_000_000:
        errors.append("primary output above 1 GB")
    man = tomllib.loads((a.recipe_dir / "manifest.toml").read_text())
    s = [x for x in man["series"] if x["id"] == SERIES_ID][0]
    if s["sample_count"] != len(idx) or s["total_size_bytes"] != total_b:
        errors.append(f"manifest sample_count/total_size_bytes {s['sample_count']}/{s['total_size_bytes']} "
                      f"!= realized {len(idx)}/{total_b}")
    if stats["emitted_days"] != len(idx) or stats["total_bytes"] != total_b:
        errors.append("ingest_stats totals differ from the index")
    if errors:
        for e in errors[:50]:
            print("FAIL", e, file=sys.stderr)
        return 1
    print(json.dumps({"verified_samples": len(idx), "dropped_days": len(drops), "total_values": total_v,
                      "total_bytes": total_b, "median_values": median, "min_values": counts[0],
                      "max_values": counts[-1],
                      "value_grid_ns_counts": {str(k): v for k, v in sorted(grid_counts.items())}}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
