#!/usr/bin/env python3
"""Independent verification of the THEMIS-A L1 FBK SCM1 band samples.

Re-derives every sample from the downloaded daily CDFs with code separate
from the build path: its own CDR -> GDR -> zVDR chain walk (by name), its own
recursive VXR walk over plain VVR leaves, its own support-variable decode and
its own block/record policy. It then byte-compares every sample, recomputes
every index field, re-derives the skip list, and rejects samples that are
short, contain codes above 220, are low-diversity (< 8 distinct codes) or
dominated by one code (>= 0.95), or are duplicated within a series. It also
requires every year 2007-2024 in every series, no stray sample files, and
manifest sample_count / total_size_bytes equal to the realized output.
"""
from __future__ import annotations

import argparse
import bisect
import calendar
import collections
import hashlib
import json
import math
import struct
import sys
import tomllib
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))

import themis_fbk as T  # noqa: E402  (constants and the pinned source list only)

NB = 6
BLK = 256
MAX_MODE_SHARE = 0.95


class VerifyError(Exception):
    pass


class Whole:
    def __init__(self, data: bytes):
        self.data = data

    def read(self, off: int, n: int) -> bytes:
        if off < 0 or off + n > len(self.data):
            raise VerifyError(f"read {off}+{n} outside {len(self.data)}-byte file")
        return self.data[off:off + n]


def be(fmt: str, b: bytes, off: int = 0):
    return struct.unpack_from(">" + fmt, b, off)


def independent_decode(src) -> dict:
    """Return {fb2, fb1, hed, src, time, hed_time} without cdfrange."""
    if src.read(0, 8) != bytes.fromhex("cdf300010000ffff"):
        raise VerifyError("not an uncompressed single-file CDF v3")

    def record(off: int, rtype: int, limit: int | None = None) -> bytes:
        size, typ = be("qi", src.read(off, 12))
        if typ != rtype:
            raise VerifyError(f"record at {off} type {typ} != {rtype}")
        return src.read(off, size if limit is None else min(size, limit))

    cdr = record(8, 1, 36)
    gdr_off, _ver, _rel, enc, flags = be("qiiii", cdr, 12)
    order = {1: ">", 2: ">", 6: "<"}.get(enc)
    if order is None or not flags & 1:
        raise VerifyError(f"encoding {enc} flags {flags}")
    gdr = record(gdr_off, 2, 28)
    z_off = be("q", gdr, 20)[0]
    vdrs = {}
    seen = set()
    while z_off:
        if z_off in seen:
            raise VerifyError("zVDR loop")
        seen.add(z_off)
        vdr = record(z_off, 8)
        name = vdr[84:84 + 256].split(b"\0", 1)[0].decode("ascii")
        vdrs[name] = vdr
        z_off = be("q", vdr, 12)[0]

    def read_var(name: str, rec_bytes: int, want_type: int, want_dims: list[int]) -> tuple[int, bytes]:
        vdr = vdrs.get(name)
        if vdr is None:
            raise VerifyError(f"{name} not found")
        dtype, max_rec, vxr = be("iiq", vdr, 20)
        vflags = be("i", vdr, 44)[0]
        cpr = be("q", vdr, 72)[0]
        ndims = be("i", vdr, 84 + 256)[0]
        dims = list(be(f"{ndims}i", vdr, 84 + 256 + 4))
        if dtype != want_type or dims != want_dims:
            raise VerifyError(f"{name}: dtype {dtype} dims {dims}")
        if vflags & 4 or cpr not in (-1, 0):
            raise VerifyError(f"{name}: compressed (flags {vflags}, CPR {cpr})")
        pieces: list[tuple[int, int, int]] = []

        def walk(off: int, depth: int) -> None:
            while off:
                if depth > 16:
                    raise VerifyError("VXR depth")
                x = record(off, 6)
                nxt, n, used = be("qii", x, 12)
                firsts = be(f"{n}i", x, 28)
                lasts = be(f"{n}i", x, 28 + 4 * n)
                offs = be(f"{n}q", x, 28 + 8 * n)
                for k in range(used):
                    typ = be("qi", src.read(offs[k], 12))[1]
                    if typ == 6:
                        walk(offs[k], depth + 1)
                    elif typ == 7:
                        pieces.append((firsts[k], lasts[k], offs[k]))
                    else:
                        raise VerifyError(f"{name}: leaf record type {typ}")
                off = nxt

        walk(vxr, 0)
        pieces.sort()
        out = bytearray()
        expect = 0
        for first, last, off in pieces:
            if first > max_rec:
                break
            if first != expect:
                raise VerifyError(f"{name}: record coverage breaks at {expect}")
            size = be("q", src.read(off, 12))[0]
            if size - 12 < (last - first + 1) * rec_bytes:
                raise VerifyError(f"{name}: VVR at {off} too short")
            out += src.read(off + 12, (min(last, max_rec) - first + 1) * rec_bytes)
            expect = last + 1
        if len(out) != (max_rec + 1) * rec_bytes:
            raise VerifyError(f"{name}: decoded {len(out)} bytes, expected {(max_rec + 1) * rec_bytes}")
        return max_rec + 1, bytes(out)

    n2, fb2 = read_var("tha_fb2", NB, 11, [NB])
    n1, fb1 = read_var("tha_fb1", NB, 11, [NB])
    nh, hed = read_var("tha_fbk_hed", 16, 11, [16])
    ns, srcv = read_var("tha_fb2_src", 1, 11, [])
    nt, traw = read_var("tha_fbk_time", 8, 22, [])
    nht, htraw = read_var("tha_fbk_hed_time", 8, 22, [])
    # whole 256-record data blocks; headers may outnumber data blocks
    if not (n2 == n1 == nt and n2 % BLK == 0 and n2 >= BLK and nh == ns == nht and nh * BLK >= n2):
        raise VerifyError(f"record counts {n2} {n1} {nt} {nh} {ns} {nht} not block-aligned")
    return {"fb2": fb2, "fb1": fb1, "hed": hed, "src": srcv,
            "time": struct.unpack(f"{order}{nt}d", traw),
            "hed_time": struct.unpack(f"{order}{nht}d", htraw)}


def filter_records(d: dict, date: str) -> tuple[bytes, dict]:
    """Independent block/record policy; returns (kept fb2 rows, drop counts)."""
    y, m, dd = int(date[:4]), int(date[4:6]), int(date[6:])
    t0 = calendar.timegm((y, m, dd, 0, 0, 0))
    lo, hi = t0 - 2 * 3600, t0 + 26 * 3600
    keep = bytearray()
    c = collections.Counter()
    # pair each data block with the one header whose time is within 1 s of the
    # block's first record time (sorted header times, bisect)
    order = sorted(range(len(d["hed_time"])), key=lambda i: d["hed_time"][i])
    hts = [d["hed_time"][i] for i in order]
    for j in range(len(d["time"]) // BLK):
        t0 = d["time"][j * BLK]
        lo_i = bisect.bisect_right(hts, t0 - 1.0)
        hi_i = bisect.bisect_left(hts, t0 + 1.0)
        cand = [order[i] for i in range(lo_i, hi_i) if abs(hts[i] - t0) < 1.0]
        if len(cand) != 1:
            c["unmatched"] += 1
            continue
        k = cand[0]
        c["shifted"] += k != j
        s = d["src"][k]
        h = d["hed"][16 * k:16 * k + 16]
        a, b = j * BLK * NB, (j + 1) * BLK * NB
        rows2, rows1 = d["fb2"][a:b], d["fb1"][a:b]
        if s != 9:
            c["src"] += 1
        elif h[12] != 0x32:
            c["config"] += 1
        elif h[14] != 0x20:
            c["speed"] += 1
        elif any(v > 220 for v in rows2) or any(v > 220 for v in rows1):
            c["corrupt"] += 1
        else:
            for i in range(BLK):
                tv = d["time"][j * BLK + i]
                row = rows2[i * NB:i * NB + NB]
                if tv != tv or math.isinf(tv) or tv < lo or tv > hi:
                    c["time"] += 1
                elif row == b"\0" * NB:
                    c["zero"] += 1
                else:
                    keep += row
    return bytes(keep), {"dropped_src_blocks": c["src"], "dropped_config_blocks": c["config"],
                         "dropped_speed_blocks": c["speed"], "dropped_corrupt_blocks": c["corrupt"],
                         "dropped_time_records": c["time"], "dropped_zero_records": c["zero"],
                         "dropped_unmatched_blocks": c["unmatched"], "shifted_blocks": c["shifted"],
                         "kept_records": len(keep) // NB}


def check_values(b: bytes, what: str) -> dict:
    if len(b) < 1000:
        raise VerifyError(f"{what}: only {len(b)} values")
    hist = [0] * 256
    for v in b:
        hist[v] += 1
    if any(hist[221:]):
        raise VerifyError(f"{what}: holds codes above 220")
    nz = [i for i, h in enumerate(hist) if h]
    mode = max(range(256), key=lambda i: (hist[i], -i))
    share = round(hist[mode] / len(b), 6)
    if len(nz) < 8:
        raise VerifyError(f"{what}: only {len(nz)} distinct codes")
    if share >= MAX_MODE_SHARE:
        raise VerifyError(f"{what}: code {mode} holds {share:.3f} of values")
    return {"min": nz[0], "max": nz[-1], "distinct_values": len(nz), "mode_value": mode,
            "mode_share": share, "sha256": hashlib.sha256(b).hexdigest()}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--downloads", type=Path, required=True)
    ap.add_argument("--recipe-dir", type=Path, required=True)
    ap.add_argument("--data-root", type=Path, required=True)
    a = ap.parse_args()
    root = a.data_root
    sources = T.load_sources(a.recipe_dir)
    rows = [json.loads(x) for x in (root / "index" / T.DATASET_ID / "samples.jsonl").read_text().splitlines()]
    stats = json.loads((root / "filtered" / T.DATASET_ID / "ingest_stats.json").read_text())
    by_path = {}
    for r in rows:
        if r["sample_path"] in by_path:
            raise VerifyError(f"duplicate index row {r['sample_path']}")
        by_path[r["sample_path"]] = r
    stated_skips = {s["date"]: s["reason"] for s in stats["skipped_days"]}
    fcenter = (2689.0, 572.0, 144.2, 36.2, 9.05, 2.26)
    series_ids = {2: "tha_fbk_scm1_band2_572hz_codes_u8", 3: "tha_fbk_scm1_band3_144hz_codes_u8",
                  4: "tha_fbk_scm1_band4_36hz_codes_u8", 5: "tha_fbk_scm1_band5_9hz_codes_u8",
                  6: "tha_fbk_scm1_band6_2hz_codes_u8"}
    if series_ids != T.SERIES:
        raise VerifyError("series map differs from the build module")
    seen_paths, skips = set(), {}
    hashes = collections.defaultdict(dict)
    years = collections.defaultdict(set)
    per_series = collections.defaultdict(lambda: [0, 0])
    totals = collections.Counter()
    for s in sources:
        date = s["date"]
        p = a.downloads / "days" / date[:4] / f"tha_l1_fbk_{date}_v01.cdf"
        data = p.read_bytes()
        if len(data) != s["size"] or (s["sha256"] != "-" and hashlib.sha256(data).hexdigest() != s["sha256"]):
            raise VerifyError(f"{date}: download does not match the pin")
        d = independent_decode(Whole(data))
        kept, cnt = filter_records(d, date)
        totals.update(cnt)
        reason = None
        if cnt["kept_records"] < 1024:
            reason = f"kept_records {cnt['kept_records']} < 1024"
        else:
            for f in series_ids:
                b = kept[f - 1::NB]
                dv = len(set(b))
                if dv < 8:
                    reason = f"band {f} has {dv} distinct codes < 8"
                    break
                if max(b.count(v) for v in set(b)) / len(b) >= MAX_MODE_SHARE:
                    reason = f"band {f} mode share >= {MAX_MODE_SHARE}"
                    break
        if reason:
            skips[date] = reason
            continue
        for f, sid in series_ids.items():
            b = kept[f - 1::NB]
            rel = f"samples/{T.DATASET_ID}/{sid}/{date[:4]}/tha_l1_fbk_{date}_scm1_band{f}.bin"
            r = by_path.get(rel)
            if r is None:
                raise VerifyError(f"{rel}: no index row")
            got = (root / rel).read_bytes()
            if got != b:
                raise VerifyError(f"{rel}: bytes differ from the independent re-derivation")
            st = check_values(b, rel)
            want = {"dataset_id": T.DATASET_ID, "series_id": sid, "sample_path": rel, "numeric_kind": "uint",
                    "bit_width": 8, "endianness": "little", "element_size_bytes": 1,
                    "sample_size_bytes": len(b), "value_count": len(b), "date": date,
                    "source_file": f"tha_l1_fbk_{date}_v01.cdf", "band_freqno": f,
                    "band_fcenter_hz": fcenter[f - 1], "records": cnt["kept_records"], **st}
            if r != want:
                diff = {k: (r.get(k), want.get(k)) for k in set(r) | set(want) if r.get(k) != want.get(k)}
                raise VerifyError(f"{rel}: index row differs {diff}")
            if st["sha256"] in hashes[sid]:
                raise VerifyError(f"{rel}: duplicate of {hashes[sid][st['sha256']]}")
            hashes[sid][st["sha256"]] = rel
            seen_paths.add(rel)
            years[sid].add(date[:4])
            per_series[sid][0] += 1
            per_series[sid][1] += len(b)
    if skips != stated_skips:
        raise VerifyError(f"skip list differs: derived {skips} vs ingest_stats {stated_skips}")
    if set(by_path) != seen_paths:
        raise VerifyError(f"index rows without re-derived sample: {sorted(set(by_path) - seen_paths)[:5]}")
    on_disk = {str(q.relative_to(root)) for q in (root / "samples" / T.DATASET_ID).rglob("*") if q.is_file()}
    if on_disk != seen_paths:
        raise VerifyError(f"stray sample files: {sorted(on_disk - seen_paths)[:5]}")
    for sid in series_ids.values():
        missing = [y for y in T.YEARS if y not in years[sid]]
        if missing:
            raise VerifyError(f"{sid}: no sample in years {missing}")
    man = tomllib.loads((a.recipe_dir / "manifest.toml").read_text())
    mseries = {x["id"]: x for x in man["series"] if x.get("role") == "primary"}
    if set(mseries) != set(series_ids.values()):
        raise VerifyError(f"manifest primary series {sorted(mseries)} != {sorted(series_ids.values())}")
    for sid, (n, size) in per_series.items():
        m = mseries[sid]
        if m["sample_count"] != n or m["total_size_bytes"] != size:
            raise VerifyError(f"{sid}: manifest says {m['sample_count']} / {m['total_size_bytes']}, "
                              f"realized {n} / {size}")
    print(f"verify ok: {len(sources)} source days, {len(skips)} skipped, {len(seen_paths)} samples, "
          f"{sum(v[1] for v in per_series.values())} bytes; drops {dict(sorted(totals.items()))}")
    for sid, (n, size) in sorted(per_series.items()):
        print(f"  {sid}: {n} samples, {size} bytes")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except VerifyError as exc:
        print(f"VERIFY FAILED: {exc}", file=sys.stderr)
        sys.exit(1)
