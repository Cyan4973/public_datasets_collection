#!/usr/bin/env python3
"""Independent verification of the UltraVISTA Ks raw chip-1 int32 samples.

Does NOT import vircam_fits.py or build.py. For every pinned frame it:
  * re-reads the downloaded byte prefix, checks its size and SHA-256 against
    the download plan and the header SHA-256 / DATASUM / ZDATASUM against
    sources.tsv;
  * walks the FITS headers with its own card reader and re-checks the regime
    (VIRCAM, SCIENCE, Ks, DIT 10, NDIT 6, UltraVISTA programme, EXTNAME
    DET1.CHIP1, RICE_1, ZBITPIX 32, BYTEPIX 4, ZTILE 2048x1, no
    BZERO/BSCALE/BLANK/ZQUANTIZ);
  * recomputes DATASUM of the compressed table and the ext1 CHECKSUM;
  * decodes every tile with a byte-wise integer port of CFITSIO fits_rdecomp
    and requires the result to be byte-identical to the emitted sample;
  * recomputes ZDATASUM from the emitted little-endian sample itself;
  * recomputes the sample statistics from the stored int32 values and
    compares them with the index; rejects constant/degenerate samples with the
    same fixed thresholds as build.py; rejects duplicates.
Finally it checks the index schema and the manifest sample_count/total_size.
"""

from __future__ import annotations

import concurrent.futures
import hashlib
import json
import os
import sys
import tomllib
from array import array
from pathlib import Path

DATASET_ID = "eso_vista_vircam_ultravista_ks_raw_ndit_sum_counts_i32"
SERIES_ID = "vircam_chip1_ks_ndit6_sum_counts_i32"
N = 2048
NPIX = N * N
M32 = 0xFFFFFFFF
MIN_DISTINCT = 10000
MAX_MODE_SHARE = 0.05
MIN_MEDIAN = 1000


class Bad(Exception):
    pass


def cards_of(blob: bytes, pos: int):
    out = {}
    while True:
        if pos + 2880 > len(blob):
            raise Bad("truncated header")
        for i in range(pos, pos + 2880, 80):
            c = blob[i:i + 80].decode("ascii")
            if c.startswith("END") and not c[3:].strip():
                return out, pos + 2880
            if c.startswith("HIERARCH ") and "=" in c:
                k, v = c[9:].split("=", 1)
                k = " ".join(k.split())
            elif c[8:10] == "= ":
                k, v = c[:8].strip(), c[10:]
            else:
                continue
            v = v.strip()
            if v.startswith("'"):
                v = v[1:].split("'", 1)[0].rstrip()
            else:
                v = v.split("/", 1)[0].strip()
            out.setdefault(k, v)
        pos += 2880


def csum(buf: bytes) -> int:
    w = array("I", buf)
    if sys.byteorder == "little":
        w.byteswap()
    s = sum(w)
    while s >> 32:
        s = (s & M32) + (s >> 32)
    return s


def rdecomp(c: bytes, nx: int, nblock: int = 32) -> list[int]:
    """Byte-wise port of CFITSIO fits_rdecomp (int, BYTEPIX 4); returns unsigned 32-bit words."""
    fsbits, fsmax, bbits = 5, 25, 32
    if len(c) < 5:
        raise Bad("tile too short")
    try:
        lastpix = (c[0] << 24) | (c[1] << 16) | (c[2] << 8) | c[3]
        ci = 4
        b = c[ci]
        ci += 1
        nbits = 8
        out: list[int] = []
        i = 0
        while i < nx:
            nbits -= fsbits
            while nbits < 0:
                b = (b << 8) | c[ci]
                ci += 1
                nbits += 8
            fs = (b >> nbits) - 1
            b &= (1 << nbits) - 1
            imax = min(i + nblock, nx)
            if fs < 0:
                out.extend([lastpix] * (imax - i))
            elif fs == fsmax:
                for _ in range(i, imax):
                    k = bbits - nbits
                    diff = (b << k) & M32
                    k -= 8
                    while k >= 0:
                        b = c[ci]
                        ci += 1
                        diff |= b << k
                        k -= 8
                    if nbits > 0:
                        b = c[ci]
                        ci += 1
                        diff |= b >> (-k)
                        b &= (1 << nbits) - 1
                    else:
                        b = 0
                    lastpix = (lastpix + (~(diff >> 1) if diff & 1 else diff >> 1)) & M32
                    out.append(lastpix)
            elif fs > fsmax:
                raise Bad("fs above fsmax")
            else:
                for _ in range(i, imax):
                    while b == 0:
                        nbits += 8
                        b = c[ci]
                        ci += 1
                    nzero = nbits - b.bit_length()
                    nbits -= nzero + 1
                    b ^= 1 << nbits
                    nbits -= fs
                    while nbits < 0:
                        b = (b << 8) | c[ci]
                        ci += 1
                        nbits += 8
                    diff = (nzero << fs) | (b >> nbits)
                    b &= (1 << nbits) - 1
                    lastpix = (lastpix + (~(diff >> 1) if diff & 1 else diff >> 1)) & M32
                    out.append(lastpix)
            i = imax
    except IndexError as exc:
        raise Bad("tile ended early") from exc
    if ci != len(c):
        raise Bad(f"tile has {len(c) - ci} unused bytes")
    return out


def regime(p: dict, t: dict, dp_id: str) -> None:
    want_p = {"SIMPLE": "T", "BITPIX": "8", "NAXIS": "0", "INSTRUME": "VIRCAM", "ESO DET NDIT": "6",
              "ESO INS FILT1 NAME": "Ks", "ESO DPR CATG": "SCIENCE", "ARCFILE": dp_id + ".fits"}
    want_t = {"XTENSION": "BINTABLE", "NAXIS1": "8", "NAXIS2": str(N), "TFIELDS": "1", "ZIMAGE": "T",
              "ZBITPIX": "32", "ZNAXIS": "2", "ZNAXIS1": str(N), "ZNAXIS2": str(N), "ZTILE1": str(N),
              "ZTILE2": "1", "ZCMPTYPE": "RICE_1", "ZVAL1": "32", "ZVAL2": "4", "EXTNAME": "DET1.CHIP1",
              "ESO DET CHIP NO": "1", "ESO DET NDIT": "6"}
    for k, v in want_p.items():
        if p.get(k) != v:
            raise Bad(f"primary {k}={p.get(k)!r}")
    for k, v in want_t.items():
        if t.get(k) != v:
            raise Bad(f"ext1 {k}={t.get(k)!r}")
    for h in (p, t):
        if abs(float(h.get("ESO DET DIT", "nan")) - 10.0) > 1e-6:
            raise Bad("DIT != 10")
    if not p.get("ESO OBS PROG ID", "").startswith(("179.A-2005", "198.A-2003")):
        raise Bad(f"programme {p.get('ESO OBS PROG ID')!r}")
    for k in ("BZERO", "BSCALE", "BLANK", "ZQUANTIZ", "ZSCALE", "ZZERO", "ZBLANK", "THEAP", "ZNAME3"):
        if k in t:
            raise Bad(f"ext1 has {k}")


def check_one(job: dict) -> dict:
    src, raw_path, sample_path, plan = job["src"], Path(job["raw"]), Path(job["sample"]), job["plan"]
    dp = src["dp_id"]
    blob = raw_path.read_bytes()
    if len(blob) != int(src["extent_bytes"]) or str(len(blob)) != plan["extent_bytes"]:
        raise Bad(f"{dp}: payload size {len(blob)}")
    if hashlib.sha256(blob).hexdigest() != plan["sha256"]:
        raise Bad(f"{dp}: payload sha256 differs from download plan")
    p, d0 = cards_of(blob, 0)
    t, d1 = cards_of(blob, d0)
    if d1 != int(src["header_bytes"]) or hashlib.sha256(blob[:d1]).hexdigest() != src["header_sha256"]:
        raise Bad(f"{dp}: headers differ from pin")
    regime(p, t, dp)
    pcount = int(t["PCOUNT"])
    tb = 8 * N
    if d1 + (tb + pcount + 2879) // 2880 * 2880 != len(blob):
        raise Bad(f"{dp}: extent mismatch")
    if str(csum(blob[d1:])) != t["DATASUM"] or t["DATASUM"] != src["datasum"]:
        raise Bad(f"{dp}: DATASUM")
    if csum(blob[d0:]) != M32:
        raise Bad(f"{dp}: ext1 CHECKSUM")
    heap = d1 + tb
    stored = sample_path.read_bytes()
    if len(stored) != 4 * NPIX:
        raise Bad(f"{dp}: sample size {len(stored)}")
    sample = array("i", stored)
    if sys.byteorder != "little":
        sample.byteswap()
    pos = heap
    for row in range(N):
        nelem = int.from_bytes(blob[d1 + 8 * row:d1 + 8 * row + 4], "big", signed=True)
        off = int.from_bytes(blob[d1 + 8 * row + 4:d1 + 8 * row + 8], "big", signed=True)
        if heap + off != pos:
            raise Bad(f"{dp}: row {row} heap order")
        words = rdecomp(blob[pos:pos + nelem], N)
        pos += nelem
        got = array("I", words)
        want = array("I")
        want.frombytes(sample[row * N:(row + 1) * N].tobytes())
        if got != want:
            raise Bad(f"{dp}: row {row} decode differs from sample")
    if pos != heap + pcount:
        raise Bad(f"{dp}: heap not fully consumed")
    be = array("i", sample)
    if sys.byteorder == "little":
        be.byteswap()
    if str(csum(be.tobytes())) != t["ZDATASUM"] or t["ZDATASUM"] != src["zdatasum"]:
        raise Bad(f"{dp}: ZDATASUM of the emitted sample does not match the header")
    vals = sorted(sample)
    counts: dict[int, int] = {}
    for v in sample:
        counts[v] = counts.get(v, 0) + 1
    mode = max(counts.values())
    return {
        "dp_id": dp, "sha256": hashlib.sha256(stored).hexdigest(), "min": vals[0], "max": vals[-1],
        "median": vals[NPIX // 2], "n_negative": sum(1 for v in sample if v < 0),
        "n_above_65535": sum(1 for v in sample if v > 65535), "distinct": len(counts),
        "mode_share": round(mode / NPIX, 6), "bytes": len(stored),
    }


def main() -> None:
    data_root, recipe = Path(sys.argv[1]), Path(sys.argv[2])
    manifest = tomllib.loads((recipe / "manifest.toml").read_text(encoding="utf-8"))
    series = [s for s in manifest["series"] if s.get("role") == "primary"]
    if len(series) != 1 or series[0]["id"] != SERIES_ID:
        raise SystemExit("verify: manifest must declare exactly one primary series " + SERIES_ID)
    lines = (recipe / "sources.tsv").read_text(encoding="utf-8").splitlines()
    head = lines[0].split("\t")
    sources = [dict(zip(head, line.split("\t"))) for line in lines[1:] if line]
    plan_lines = (data_root / "downloads" / DATASET_ID / "download_plan.tsv").read_text().splitlines()
    ph = plan_lines[0].split("\t")
    plan = {r["dp_id"]: r for r in (dict(zip(ph, line.split("\t"))) for line in plan_lines[1:] if line)}
    index_path = data_root / "index" / DATASET_ID / "samples.jsonl"
    rows = [json.loads(line) for line in index_path.read_text(encoding="utf-8").splitlines() if line.strip()]
    if len(rows) != len(sources) or len({r["dp_id"] for r in rows}) != len(rows):
        raise SystemExit(f"verify: index has {len(rows)} rows for {len(sources)} pinned frames")
    by_dp = {r["dp_id"]: r for r in rows}
    jobs = []
    for s in sources:
        r = by_dp.get(s["dp_id"])
        if r is None or s["dp_id"] not in plan:
            raise SystemExit(f"verify: {s['dp_id']} missing from index or plan")
        want = {"dataset_id": DATASET_ID, "series_id": SERIES_ID, "numeric_kind": "int", "bit_width": 32,
                "endianness": "little", "element_size_bytes": 4, "sample_size_bytes": 4 * NPIX,
                "value_count": NPIX}
        for k, v in want.items():
            if r.get(k) != v:
                raise SystemExit(f"verify: index {s['dp_id']} {k}={r.get(k)!r}")
        exp_path = f"samples/{DATASET_ID}/{SERIES_ID}/{s['dp_id'].replace(':', '-')}.i32"
        if r["sample_path"] != exp_path:
            raise SystemExit(f"verify: index sample_path {r['sample_path']!r}")
        jobs.append({"src": s, "plan": plan[s["dp_id"]], "sample": str(data_root / r["sample_path"]),
                     "raw": str(data_root / "downloads" / DATASET_ID / "raw" / f"{s['dp_id']}.det1chip1.fits.fz")})
    sample_dir = data_root / "samples" / DATASET_ID / SERIES_ID
    on_disk = sorted(p.name for p in sample_dir.iterdir())
    if on_disk != sorted(Path(j["sample"]).name for j in jobs):
        raise SystemExit("verify: sample directory holds files not in the index (or misses some)")
    workers = max(1, min(int(os.environ.get("VERIFY_JOBS", "8")), os.cpu_count() or 1))
    total = 0
    hashes = set()
    with concurrent.futures.ProcessPoolExecutor(workers) as pool:
        for res in pool.map(check_one, jobs):
            r = by_dp[res["dp_id"]]
            for k in ("min", "max", "median", "n_negative", "n_above_65535", "distinct", "sha256"):
                if r.get(k) != res[k]:
                    raise SystemExit(f"verify: {res['dp_id']} index {k}={r.get(k)!r} recomputed {res[k]!r}")
            if res["distinct"] < MIN_DISTINCT or res["mode_share"] > MAX_MODE_SHARE or res["median"] < MIN_MEDIAN \
                    or res["max"] - res["min"] < 1000:
                raise SystemExit(f"verify: degenerate sample {res}")
            if res["sha256"] in hashes:
                raise SystemExit(f"verify: duplicate sample {res['dp_id']}")
            hashes.add(res["sha256"])
            total += res["bytes"]
            print(f"ok {res['dp_id']} median={res['median']} min={res['min']} max={res['max']} "
                  f"neg={res['n_negative']} above65535={res['n_above_65535'] / NPIX:.4f} distinct={res['distinct']}",
                  flush=True)
    s = series[0]
    if s["sample_count"] != len(jobs) or s["total_size_bytes"] != total:
        raise SystemExit(f"verify: manifest sample_count/total_size {s['sample_count']}/{s['total_size_bytes']} "
                         f"!= realized {len(jobs)}/{total}")
    print(f"verify ok samples={len(jobs)} bytes={total} values={len(jobs) * NPIX}")


if __name__ == "__main__":
    main()
