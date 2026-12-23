#!/usr/bin/env python3
"""Independent re-derivation and checks for the MAVEN LPW HSBM-HF int16 recipe.

Does NOT import cdf3.py or lpw_hsbm.py. It walks the CDF v3 records itself
(CDR -> GDR -> zVDR chain -> 'data' / 'time_unix' VDRs -> VXR tree (VXRnext
chain + nested VXRs) -> VVR / GZIP-CVVR leaves), decodes every burst with
struct ('>4097f'), applies the same day policy (E12 samples finite, integral,
in [-8192, 8191]; orbit-mode word integral in [0, 255]; time_unix inside the
UTC day +-300 s), and checks:

* every pinned day is either emitted (byte-identical '<4096h' x bursts
  re-derivation, element 4096 of each record dropped) or listed in
  ingest_stats.json with the same drop reason;
* samples.jsonl fields (paths, sizes, counts, bursts, min/max and rail counts
  from the STORED int16 values) and no stray sample files;
* non-degeneracy per sample (>= 1,000 values, >= 64 distinct values, not
  constant), no burst-level constancy across a whole day, and no two samples
  byte-identical;
* repository floors and manifest sample_count / total_size_bytes.
"""
from __future__ import annotations

import argparse
import calendar
import hashlib
import json
import math
import struct
import sys
import tomllib
import zlib
from pathlib import Path

DATASET_ID = "pds_ppi_maven_lpw_l0b_hsbm_hf_waveform_adc_i16"
SERIES_ID = "hsbm_hf_e12_adc_code_i16"
NE = 4097
NS = 4096


class Bad(Exception):
    pass


class Drop(Exception):
    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


def be(fmt: str, buf: bytes, off: int):
    return struct.unpack_from(">" + fmt, buf, off)


def walk_vars(img: bytes) -> dict[str, dict]:
    m1, m2 = be("II", img, 0)
    if m1 != 0xCDF30001:
        raise Bad("not CDF v3")
    if m2 == 0xCCCC0001:  # whole-file GZIP compression: CCR at 8, body from 40
        ccr_size, _t, _cpr, usize = be("qiqq", img, 8)
        body = zlib.decompress(img[40: 8 + ccr_size], 16 + zlib.MAX_WBITS)
        if len(body) != usize:
            raise Bad("CCR size")
        img = struct.pack(">II", 0xCDF30001, 0x0000FFFF) + body
    elif m2 != 0x0000FFFF:
        raise Bad("magic")
    _sz, typ, gdr = be("qiq", img, 8)
    if typ != 1:
        raise Bad("no CDR")
    if be("i", img, 8 + 28)[0] != 1:
        raise Bad("encoding is not network/big-endian")
    if be("i", img, gdr + 8)[0] != 2:
        raise Bad("no GDR")
    off = be("q", img, gdr + 20)[0]
    out = {"__img__": img}
    guard = 0
    while off:
        guard += 1
        if guard > 1000 or be("i", img, off + 8)[0] != 8:
            raise Bad("bad zVDR chain")
        nxt, dtype, maxrec, vxr = be("qiiq", img, off + 12)
        flags, srec = be("ii", img, off + 44)
        nelems = be("i", img, off + 64)[0]
        name = img[off + 84: off + 340].split(b"\x00", 1)[0].decode()
        ndims = be("i", img, off + 340)[0]
        dims = list(be(f"{ndims}i", img, off + 344)) if ndims else []
        out[name] = {"dtype": dtype, "maxrec": maxrec, "vxr": vxr, "flags": flags, "sparse": srec,
                     "nelems": nelems, "dims": dims}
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


def records(img: bytes, v: dict, rec_bytes: int) -> bytes:
    parts, nxt = [], 0
    for first, last, off, t in leaves(img, v["vxr"]):
        if first != nxt or first > v["maxrec"]:
            raise Bad("gap in records")
        want = (last - first + 1) * rec_bytes
        size = be("q", img, off)[0]
        if t == 7:
            if size - 12 < want:
                raise Bad("short VVR")
            parts.append(img[off + 12: off + 12 + want])
        elif t == 13:
            clen = be("q", img, off + 16)[0]
            data = zlib.decompress(img[off + 24: off + 24 + clen], 16 + zlib.MAX_WBITS)
            if len(data) != want:
                raise Bad("CVVR size")
            parts.append(data)
        else:
            raise Bad(f"leaf type {t}")
        if last > v["maxrec"]:  # allocated but unwritten records past MaxRec
            parts[-1] = parts[-1][: (v["maxrec"] - first + 1) * rec_bytes]
            last = v["maxrec"]
        nxt = last + 1
    if nxt != v["maxrec"] + 1:
        raise Bad("record count != MaxRec+1")
    return b"".join(parts)


def rederive(path: Path, day: str, bursts: int) -> bytes:
    vs = walk_vars(path.read_bytes())
    img = vs["__img__"]
    dv, tv = vs.get("data"), vs.get("time_unix")
    if not dv or dv["dtype"] != 44 or dv["dims"] != [NE] or dv["nelems"] != 1 or dv["sparse"]:
        raise Bad("data layout")
    if dv["maxrec"] + 1 != bursts:
        raise Bad("burst count differs from pin")
    if not tv or tv["dtype"] != 45 or tv["dims"] or tv["maxrec"] != dv["maxrec"]:
        raise Bad("time_unix layout")
    t0 = calendar.timegm((int(day[:4]), int(day[4:6]), int(day[6:]), 0, 0, 0))
    for t in struct.unpack(f">{bursts}d", records(img, tv, 8)):
        if not (math.isfinite(t) and t0 - 300 <= t <= t0 + 86400 + 300):
            raise Drop("time_outside_utc_day")
    blob = records(img, dv, NE * 4)
    out = bytearray()
    for b in range(bursts):
        rec = struct.unpack_from(f">{NE}f", blob, b * NE * 4)
        for x in rec[:NS]:
            if not (math.isfinite(x) and x.is_integer() and -8192 <= x <= 8191):
                raise Drop("non_integral_or_out_of_range")
        m = rec[NS]
        if not (math.isfinite(m) and m.is_integer() and 0 <= m <= 255):
            raise Drop("bad_orbit_mode")
        out += struct.pack(f"<{NS}h", *[int(x) for x in rec[:NS]])
    return bytes(out)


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
    errors: list[str] = []
    digests: dict[str, str] = {}
    sizes: list[int] = []
    for n, (day, _rev, rel, size, _md5, nb) in enumerate(pinned, 1):
        name = rel.rsplit("/", 1)[-1]
        src = a.downloads / "cdf" / name
        if src.stat().st_size != int(size):
            errors.append(f"{day}: source size")
            continue
        try:
            want = rederive(src, day, int(nb))
            reason = None
        except Drop as exc:
            want, reason = None, exc.reason
        if reason is not None:
            if drops.get(day) != reason or day in by_day:
                errors.append(f"{day}: verify drops ({reason}), build says {drops.get(day)!r}")
            continue
        if day in drops or day not in by_day:
            errors.append(f"{day}: verify keeps the day, build dropped or did not index it")
            continue
        r = by_day[day]
        rel_s = f"samples/{DATASET_ID}/{SERIES_ID}/{day}.i16"
        got = (root / rel_s).read_bytes()
        if got != want:
            errors.append(f"{day}: sample bytes differ from re-derivation")
            continue
        vals = struct.unpack(f"<{len(got) // 2}h", got)
        expect = {
            "dataset_id": DATASET_ID, "series_id": SERIES_ID, "sample_path": rel_s, "numeric_kind": "int",
            "bit_width": 16, "endianness": "little", "element_size_bytes": 2,
            "sample_size_bytes": len(got), "value_count": len(vals), "n_bursts": int(nb),
            "samples_per_burst": NS, "min": min(vals), "max": max(vals),
            "n_at_adc_min": vals.count(-8192), "n_at_adc_max": vals.count(8191), "source_file": name,
        }
        for k, v in expect.items():
            if r.get(k) != v:
                errors.append(f"{day}: index {k}={r.get(k)!r}, expected {v!r}")
        if len(vals) != int(nb) * NS:
            errors.append(f"{day}: value count != bursts x 4096")
        distinct = len(set(vals))
        if len(vals) < 1000 or distinct < 64 or min(vals) == max(vals):
            errors.append(f"{day}: degenerate sample ({len(vals)} values, {distinct} distinct)")
        const_bursts = sum(1 for b in range(int(nb)) if len(set(vals[b * NS:(b + 1) * NS])) == 1)
        if const_bursts == int(nb):
            errors.append(f"{day}: every burst is constant")
        dg = hashlib.sha256(got).hexdigest()
        if dg in digests:
            errors.append(f"{day}: byte-identical to {digests[dg]}")
        digests[dg] = day
        sizes.append(len(vals))
        print(f"[{n}/{len(pinned)}] {day}: ok ({int(nb)} bursts, {distinct} distinct, "
              f"{min(vals)}..{max(vals)}, constant bursts {const_bursts})")
    on_disk = {p.name for p in (root / "samples" / DATASET_ID / SERIES_ID).glob("*")}
    expected_files = {f"{d}.i16" for d in by_day}
    if on_disk != expected_files:
        errors.append(f"stray or missing sample files: {sorted(on_disk ^ expected_files)[:5]}")
    total_vals = sum(sizes)
    total_bytes = 2 * total_vals
    sizes.sort()
    median = sizes[len(sizes) // 2] if sizes else 0
    if not (total_vals >= 10_000 or total_bytes >= 100_000) or median < 1000:
        errors.append(f"floors: {total_vals} values, median {median}")
    man = tomllib.loads((a.recipe_dir / "manifest.toml").read_text())
    prim = [s for s in man["series"] if s.get("role") == "primary"]
    if len(prim) != 1 or prim[0]["id"] != SERIES_ID:
        errors.append("manifest primary series")
    else:
        if prim[0]["sample_count"] != len(sizes):
            errors.append(f"manifest sample_count {prim[0]['sample_count']} != {len(sizes)}")
        if prim[0]["total_size_bytes"] != total_bytes:
            errors.append(f"manifest total_size_bytes {prim[0]['total_size_bytes']} != {total_bytes}")
    if errors:
        for e in errors[:50]:
            print("ERROR:", e, file=sys.stderr)
        return 1
    print(f"verify ok: {len(sizes)} samples, {total_vals} values, {total_bytes} bytes, median {median} values, "
          f"{len(drops)} dropped days")
    return 0


if __name__ == "__main__":
    sys.exit(main())
