#!/usr/bin/env python3
"""Independently re-derive and check the MaStR solar Bruttoleistung samples.

Independent of build_mastr_solar.py: it has its own ZIP walk (local headers only, sizes
and CRC32 from the pinned central directory re-parsed here), works on raw UTF-16LE bytes
without text decoding, parses kW text with integer arithmetic instead of Decimal, and
then compares every sample byte-for-byte, plus index rows, manifest scope and the
non-degeneracy rules. Same missing-value policy as the build (see README).
"""
from __future__ import annotations

import argparse
import collections
import hashlib
import json
import re
import struct
import sys
import tomllib
import zlib
from array import array
from pathlib import Path

DATASET_ID = "mastr_einheiten_solar_bruttoleistung_w_u32"
SERIES_ID = "solar_bruttoleistung_w_u32"
CD_SHA256 = "7f2fa3f2aa8689b0189fed295f0d77ddb12c8c7feadf936a758c54ca05641f2d"
SOLAR_START = 673_446_492
SOLAR_LEN = 1_098_733_261
MIN_YEAR_UNITS = 1000
MAX_MALFORMED_FRACTION = 1e-4


def u(s: str) -> bytes:
    return s.encode("utf-16-le")


DIG = rb"(?:[0-9]\x00)"
B_OPEN, B_CLOSE = u("<Bruttoleistung>"), u("</Bruttoleistung>")
D_OPEN = u("<Inbetriebnahmedatum>")
RE_B = re.compile(re.escape(B_OPEN) + rb"(" + DIG + rb"+)\.\x00(" + DIG + rb"{3})" + re.escape(B_CLOSE))
RE_D = re.compile(re.escape(D_OPEN) + rb"(" + DIG + rb"{4})-\x00" + DIG + rb"{2}-\x00" + DIG + rb"{2}"
                  + re.escape(u("</Inbetriebnahmedatum>")))
E_OPEN, E_CLOSE = u("<EinheitSolar>"), u("</EinheitSolar>")


def solar_entries(cd: bytes) -> list[tuple]:
    if hashlib.sha256(cd).hexdigest() != CD_SHA256:
        raise SystemExit("central directory tail hash mismatch")
    nt = struct.unpack("<H", cd[-12:-10])[0]
    p, out = 0, []
    for _ in range(nt):
        crc, csize, usize, fnl, exl, cml = struct.unpack("<IIIHHH", cd[p + 16:p + 34])
        lho = struct.unpack("<I", cd[p + 42:p + 46])[0]
        name = cd[p + 46:p + 46 + fnl].decode("ascii")
        m = re.fullmatch(r"EinheitenSolar_(\d+)\.xml", name)
        if m:
            out.append((int(m.group(1)), name, lho, crc, csize, usize))
        p += 46 + fnl + exl + cml
    out.sort()
    if [e[0] for e in out] != list(range(1, 67)):
        raise SystemExit("unexpected EinheitenSolar member set")
    return out


def iter_member_bytes(fh, ent, chunk=8 << 20):
    _, name, lho, crc, csize, usize = ent
    fh.seek(lho - SOLAR_START)
    h = fh.read(30)
    if h[:4] != b"PK\x03\x04":
        raise SystemExit(f"{name}: bad local header")
    fnl, exl = struct.unpack("<HH", h[26:30])
    if fh.read(fnl).decode("ascii") != name:
        raise SystemExit(f"{name}: local name mismatch")
    fh.seek(exl, 1)
    d = zlib.decompressobj(-15)
    left, c, n = csize, 0, 0
    while left:
        comp = fh.read(min(chunk, left))
        left -= len(comp)
        raw = d.decompress(comp)
        c, n = zlib.crc32(raw, c), n + len(raw)
        yield raw
    raw = d.flush()
    c, n = zlib.crc32(raw, c), n + len(raw)
    if raw:
        yield raw
    if c != crc or n != usize:
        raise SystemExit(f"{name}: CRC/size mismatch")


def derive(dl: Path):
    cd = (dl / "central_directory_tail.bin").read_bytes()
    entries = solar_entries(cd)
    rp = dl / "einheiten_solar_range.bin"
    if rp.stat().st_size != SOLAR_LEN:
        raise SystemExit("range file size mismatch")
    years: dict[int, array] = collections.defaultdict(lambda: array("I"))
    units = nodate = malformed = 0
    with open(rp, "rb") as fh:
        for ent in entries:
            buf = b""
            consumed = 0  # absolute byte offset of buf[0] within the member stream
            for raw in iter_member_bytes(fh, ent):
                buf += raw
                s = 0
                while True:
                    e = buf.find(E_CLOSE, s)
                    if e < 0:
                        break
                    if (consumed + e) % 2:
                        raise SystemExit(f"{ent[1]}: odd-aligned element close tag")
                    blk = buf[s:e]
                    o = blk.rfind(E_OPEN)
                    if o < 0 or (consumed + s + o) % 2:
                        raise SystemExit(f"{ent[1]}: element open tag not found/aligned")
                    blk = blk[o:]
                    s = e + len(E_CLOSE)
                    units += 1
                    bm = RE_B.findall(blk)
                    if blk.count(B_OPEN) != 1 or len(bm) != 1:
                        malformed += 1
                        continue
                    nd = blk.count(D_OPEN)
                    dm = RE_D.findall(blk)
                    if nd > 1 or len(dm) != nd:
                        malformed += 1
                        continue
                    if nd == 0:
                        nodate += 1
                        continue
                    kw_int, kw_frac = bm[0][0][::2], bm[0][1][::2]
                    watts = int(kw_int) * 1000 + int(kw_frac)
                    if watts > 0xFFFFFFFF:
                        raise SystemExit("value exceeds uint32")
                    years[int(dm[0][::2])].append(watts)
                consumed += s
                buf = buf[s:]
    if malformed > MAX_MALFORMED_FRACTION * units:
        raise SystemExit(f"malformed elements {malformed} of {units}")
    return years, units, nodate, malformed


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-root", required=True)
    ap.add_argument("--manifest", required=True)
    args = ap.parse_args()
    root = Path(args.data_root)
    years, units, nodate, malformed = derive(root / "downloads" / DATASET_ID)
    kept = sorted(y for y, a in years.items() if len(a) >= MIN_YEAR_UNITS)
    sparse = sum(len(a) for y, a in years.items() if len(a) < MIN_YEAR_UNITS)

    rows = [json.loads(line) for line in open(root / "index" / DATASET_ID / "samples.jsonl")]
    if [r["commissioning_year"] for r in rows] != kept:
        raise SystemExit(f"index years {[r['commissioning_year'] for r in rows]} != derived {kept}")
    hashes = set()
    total_bytes = total_values = 0
    for r, y in zip(rows, kept):
        exp = years[y]
        if exp.itemsize != 4:
            raise SystemExit("array('I') is not 4 bytes on this platform")
        exp_le = array("I", exp)
        if sys.byteorder != "little":
            exp_le.byteswap()
        exp_bytes = exp_le.tobytes()
        path = root / r["sample_path"]
        got = path.read_bytes()
        if got != exp_bytes:
            raise SystemExit(f"sample {r['sample_path']} differs from re-derived values")
        want = {"dataset_id": DATASET_ID, "series_id": SERIES_ID, "numeric_kind": "uint",
                "bit_width": 32, "endianness": "little", "element_size_bytes": 4,
                "sample_size_bytes": len(got), "value_count": len(exp),
                "min": min(exp), "max": max(exp), "distinct_values": len(set(exp)),
                "sha256": hashlib.sha256(got).hexdigest()}
        for k, v in want.items():
            if r.get(k) != v:
                raise SystemExit(f"index field {k} mismatch for year {y}: {r.get(k)} != {v}")
        frac = round(sum(1 for v in exp if v > 65535) / len(exp), 6)
        if abs(r["fraction_gt_65535"] - frac) > 1e-9:
            raise SystemExit(f"fraction_gt_65535 mismatch for year {y}")
        if len(set(exp)) < 50:
            raise SystemExit(f"year {y}: degenerate sample ({len(set(exp))} distinct values)")
        top = collections.Counter(exp).most_common(1)[0][1]
        if top / len(exp) >= 0.8:
            raise SystemExit(f"year {y}: one value fills >= 80% of the sample")
        if r["sha256"] in hashes:
            raise SystemExit("duplicate sample content")
        hashes.add(r["sha256"])
        total_bytes += len(got)
        total_values += len(exp)
        print(f"ok year={y} values={len(exp)} min={min(exp)} max={max(exp)} distinct={len(set(exp))} "
              f"frac_gt_65535={frac}")

    on_disk = sorted(p.name for p in (root / "samples" / DATASET_ID / SERIES_ID).iterdir())
    if on_disk != sorted(Path(r["sample_path"]).name for r in rows):
        raise SystemExit("sample directory contains files not in the index")

    man = tomllib.loads(Path(args.manifest).read_text())
    (ser,) = [s for s in man["series"] if s["id"] == SERIES_ID]
    if ser["sample_count"] != len(rows) or ser["total_size_bytes"] != total_bytes:
        raise SystemExit(f"manifest scope mismatch: samples={len(rows)} bytes={total_bytes}")
    if total_values < 10_000 or sorted(r["value_count"] for r in rows)[len(rows) // 2] < 1000:
        raise SystemExit("below acceptance floor")
    stats = json.loads((root / "filtered" / DATASET_ID / "ingest_stats.json").read_text())
    if (stats["units_total"], stats["units_emitted"], sum(stats["malformed_excluded"].values()),
            sum(stats["units_without_commissioning_date_by_betriebsstatus"].values()),
            sum(stats["units_in_sparse_years_excluded"].values())) != (units, total_values, malformed, nodate, sparse):
        raise SystemExit("ingest_stats.json disagrees with independent re-derivation")
    print(f"verify ok samples={len(rows)} values={total_values} bytes={total_bytes} units={units} "
          f"nodate_excluded={nodate} sparse_year_excluded={sparse} malformed_excluded={malformed}")


if __name__ == "__main__":
    main()
