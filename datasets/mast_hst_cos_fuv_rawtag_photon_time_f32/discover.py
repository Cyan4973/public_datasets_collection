#!/usr/bin/env python3
"""Resolve the pinned COS FUV segment-A rawtag selection (writes sources.tsv).

Documents how the 144 files in sources.tsv were chosen; download.sh does not run it.
Network I/O goes through curl (the MAST API and download endpoints), Python only parses.

1. Mast.Caom.Filtered: obs_collection=HST, instrument_name=COS/FUV, intentType=science,
   dataRights=PUBLIC, dataproduct_type=spectrum; keep association records (obs_id ending '0').
2. Per proposal take two associations: the longest t_exptime one and the middle one in
   (t_exptime desc, obs_id) order.  Mast.Caom.Products (100 obsids per call) lists their
   members' products; keep RAWTAG_A products with dataRights=PUBLIC and
   1,000,000 <= size <= 20,000,000 bytes (>= ~105k events; no single giant exposure).
3. A proposal's year is the association start year (t_min) of its median-size candidate.
   For each year 2009..2026, sort its proposals by proposal id, and visit them starting at
   evenly spaced positions until PER_YEAR proposals have yielded one file each.  Within a
   proposal candidates are tried median-size first, then alternately smaller/larger.
4. Each candidate is header-probed (range GET of the first 57,600 bytes, widened if the
   EVENTS header END is not reached) and tail-probed (the last <=2,000 event rows plus the
   GTI HDU).  It must pass cos_rawtag.check_primary/check_events (COS, FUV, FUVA, TIME-TAG,
   SCI, EXPFLAG=NORMAL, TIME column 1E in seconds), have NAXIS2 >= 100,000, a GTI BINTABLE
   ending exactly at the file size, and TIME rows in both probes non-decreasing, on the
   32 ms lattice and with the last TIME <= EXPTIME + 1 s (cos_rawtag.END_SLACK).
"""
from __future__ import annotations

import argparse
import collections
import json
import struct
import subprocess
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / "scripts"))
import cos_rawtag as C  # noqa: E402

API = "https://mast.stsci.edu/api/v0/invoke"
DL = "https://mast.stsci.edu/api/v0.1/Download/file?uri=mast:HST/product/{}"
UA = "openzl-public-datasets-cos-rawtag/1.0"
PER_YEAR = 8
YEARS = range(2009, 2027)
MIN_SIZE, MAX_SIZE = 1_000_000, 20_000_000


def curl(args: list[str], max_time: int = 300) -> bytes:
    cmd = ["curl", "-sS", "-f", "-L", "--retry", "5", "--retry-delay", "3", "--retry-all-errors",
           "--max-time", str(max_time), "-A", UA] + args
    return subprocess.run(cmd, check=True, capture_output=True).stdout


def mast(req: dict) -> dict:
    with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as fh:
        json.dump(req, fh)
        path = fh.name
    out = json.loads(curl(["-X", "POST", API, "--data-urlencode", f"request@{path}"]))
    Path(path).unlink()
    if out.get("status") != "COMPLETE":
        raise SystemExit(f"MAST request failed: {out.get('status')} {out.get('msg')}")
    return out


def range_get(url: str, start: int, end: int) -> tuple[bytes, dict]:
    with tempfile.NamedTemporaryFile(delete=False) as fh:
        hdr = fh.name
    body = curl(["-r", f"{start}-{end}", "-D", hdr, url], max_time=120)
    heads = {}
    for line in Path(hdr).read_text(errors="replace").splitlines():
        if ":" in line:
            k, v = line.split(":", 1)
            heads[k.strip().lower()] = v.strip()
    Path(hdr).unlink()
    return body, heads


def year_of(mjd: float) -> int:
    # MJD 51544 = 2000-01-01; exact enough for year bucketing away from Dec 31 boundaries
    import datetime
    return (datetime.date(1858, 11, 17) + datetime.timedelta(days=int(mjd))).year


def f32s(buf: bytes, off: int, rowlen: int, toff: int, n: int) -> list[float]:
    return [struct.unpack_from(">f", buf, off + i * rowlen + toff)[0] for i in range(n)]


def probe(fname: str, size: int) -> dict:
    url = DL.format(fname)
    head, heads = range_get(url, 0, 57599)
    try:
        prim, off = C.parse_header(head, 0)
        ev, data_off = C.parse_header(head, off)
    except C.RawtagError:
        head, heads = range_get(url, 0, 172799)
        prim, off = C.parse_header(head, 0)
        ev, data_off = C.parse_header(head, off)
    C.check_primary(prim, fname)
    rowlen, toff = C.check_events(ev)
    nrows = int(ev["NAXIS2"])
    if nrows < C.MIN_EVENTS:
        raise C.RawtagError(f"NAXIS2={nrows} < {C.MIN_EVENTS}")
    ev_pad_end = data_off + C.padded(rowlen * nrows)
    if ev_pad_end >= size:
        raise C.RawtagError("no room for GTI HDU after EVENTS")
    nhead = min(nrows, (len(head) - data_off) // rowlen)
    tail_first = max(0, nrows - 2000)
    tstart = data_off + rowlen * tail_first
    tail, _ = range_get(url, tstart, size - 1)
    if len(tail) != size - tstart:
        raise C.RawtagError(f"tail probe returned {len(tail)} bytes, expected {size - tstart}")
    gti, gti_data = C.parse_header(tail, ev_pad_end - tstart, base=tstart)
    if gti.get("XTENSION") != "BINTABLE" or str(gti.get("EXTNAME", "")).strip() != "GTI":
        raise C.RawtagError(f"HDU after EVENTS is {gti.get('XTENSION')}/{gti.get('EXTNAME')}")
    if tstart + gti_data + C.padded(C.data_size(gti)) != size:
        raise C.RawtagError("GTI HDU does not end at the file size")
    exptime = float(ev["EXPTIME"])
    vals_head = f32s(head, data_off, rowlen, toff, nhead)
    vals_tail = f32s(tail, 0, rowlen, toff, nrows - tail_first)
    C.lattice_stats(vals_head, exptime)
    st = C.lattice_stats(vals_tail, exptime)
    return {
        "nevents": nrows, "exptime_s": exptime, "rawtime_s": ev.get("RAWTIME"),
        "first_time": vals_head[0], "last_time": st["last"], "end_overshoot_s": st["end_overshoot_s"],
        "expend_mjd": ev.get("EXPEND"),
        "last_time_f32_hex": struct.pack(">f", st["last"]).hex(),
        "first_time_f32_hex": struct.pack(">f", vals_head[0]).hex(),
        "expstart_mjd": ev.get("EXPSTART"), "date_obs": ev.get("DATE-OBS"),
        "proposid": prim.get("PROPOSID"), "targname": str(prim.get("TARGNAME", "")).strip(),
        "opt_elem": str(prim.get("OPT_ELEM", "")).strip(), "cenwave": prim.get("CENWAVE"),
        "life_adj": prim.get("LIFE_ADJ"), "rootname": str(ev.get("ROOTNAME", "")).strip(),
        "data_offset": data_off, "etag": heads.get("etag", ""), "last_modified": heads.get("last-modified", ""),
    }


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=str(Path(__file__).resolve().parent / "sources.tsv"))
    ap.add_argument("--cache", default="/tmp/autocollect/mast_hst_cos_fuv_rawtag_photon_time_f32/discover_cache.json")
    args = ap.parse_args()
    cache_p = Path(args.cache)
    cache = json.loads(cache_p.read_text()) if cache_p.exists() else {}

    if "obs" not in cache:
        req = {"service": "Mast.Caom.Filtered", "format": "json", "pagesize": 50000, "page": 1,
               "params": {"columns": "obsid,obs_id,proposal_id,t_min,t_exptime,target_name,filters,dataRights,dataproduct_type",
                          "filters": [{"paramName": "obs_collection", "values": ["HST"]},
                                      {"paramName": "instrument_name", "values": ["COS/FUV"]},
                                      {"paramName": "intentType", "values": ["science"]},
                                      {"paramName": "dataRights", "values": ["PUBLIC"]},
                                      {"paramName": "dataproduct_type", "values": ["spectrum"]}]}}
        cache["obs"] = mast(req)["data"]
        cache_p.parent.mkdir(parents=True, exist_ok=True)
        cache_p.write_text(json.dumps(cache))
    assoc = [o for o in cache["obs"] if o["obs_id"].endswith("0")]
    by_obsid = {o["obsid"]: o for o in assoc}
    byprop = collections.defaultdict(list)
    for o in assoc:
        byprop[o["proposal_id"]].append(o)
    picked = []
    for p in sorted(byprop):
        xs = sorted(byprop[p], key=lambda o: (-(o["t_exptime"] or 0), o["obs_id"]))
        picked.append(xs[0])
        if len(xs) > 2:
            picked.append(xs[len(xs) // 2])
    print(f"associations={len(assoc)} proposals={len(byprop)} picked_associations={len(picked)}", file=sys.stderr)

    if "products" not in cache:
        prods = []
        for i in range(0, len(picked), 100):
            ids = ",".join(str(o["obsid"]) for o in picked[i:i + 100])
            d = mast({"service": "Mast.Caom.Products", "format": "json", "pagesize": 100000, "page": 1,
                      "params": {"obsid": ids}})
            prods += [r for r in d["data"] if r["productSubGroupDescription"] == "RAWTAG_A"]
        cache["products"] = prods
        cache_p.write_text(json.dumps(cache))
    cands = collections.defaultdict(dict)
    for r in cache["products"]:
        size = int(r["size"])
        fn = r["productFilename"]
        if r["dataRights"] != "PUBLIC" or not fn.endswith("_rawtag_a.fits") or not MIN_SIZE <= size <= MAX_SIZE:
            continue
        o = by_obsid.get(int(r["parent_obsid"]))
        if o is None:
            continue
        cands[o["proposal_id"]][fn] = {"filename": fn, "size": size, "uri": r["dataURI"], "assoc": o["obs_id"],
                                       "t_min": o["t_min"]}
    per_year = collections.defaultdict(list)
    order = {}
    for p, d in cands.items():
        xs = sorted(d.values(), key=lambda c: (c["size"], c["filename"]))
        m = len(xs) // 2
        seq = [xs[m]]
        for k in range(1, len(xs)):
            for j in (m - k, m + k):
                if 0 <= j < len(xs):
                    seq.append(xs[j])
        order[p] = seq
        per_year[year_of(xs[m]["t_min"])].append(p)
    print(f"eligible_proposals={len(cands)} eligible_files={sum(len(v) for v in cands.values())}", file=sys.stderr)

    probes = cache.setdefault("probes", {})
    rows = []
    rejected = collections.Counter()
    for y in YEARS:
        props = sorted(per_year.get(y, []), key=lambda p: int(p))
        if not props:
            continue
        n = len(props)
        want = min(PER_YEAR, n)
        starts = [int(i * n / want) for i in range(want)]
        used = set()
        for s in starts:
            for step in range(n):
                p = props[(s + step) % n]
                if p in used:
                    continue
                used.add(p)
                got = None
                for c in order[p][:4]:
                    key = c["filename"]
                    if key not in probes:
                        try:
                            probes[key] = {"ok": True, **probe(key, c["size"])}
                        except (C.RawtagError, subprocess.CalledProcessError, KeyError, ValueError) as exc:
                            probes[key] = {"ok": False, "error": str(exc)[:200]}
                        cache_p.write_text(json.dumps(cache))
                    if probes[key]["ok"]:
                        got = {**c, **probes[key]}
                        break
                    rejected[probes[key]["error"].split(" ")[0]] += 1
                    print(f"reject {key}: {probes[key]['error']}", file=sys.stderr)
                if got:
                    got["year"] = y
                    got["proposal_id"] = p
                    rows.append(got)
                    print(f"pick {y} {p} {got['filename']} n={got['nevents']} size={got['size']}", file=sys.stderr)
                    break
    rows.sort(key=lambda r: r["filename"])
    cols = ["filename", "url", "size_bytes", "nevents", "data_offset", "first_time_f32_hex", "last_time_f32_hex",
            "exptime_s", "year", "date_obs", "proposal_id", "association", "targname", "opt_elem", "cenwave",
            "life_adj", "etag", "last_modified"]
    with open(args.out, "w") as fh:
        fh.write("\t".join(cols) + "\n")
        for r in rows:
            vals = [r["filename"], DL.format(r["filename"]), r["size"], r["nevents"], r["data_offset"],
                    r["first_time_f32_hex"], r["last_time_f32_hex"], repr(r["exptime_s"]), r["year"], r["date_obs"],
                    r["proposal_id"], r["assoc"], r["targname"].replace("\t", " "), r["opt_elem"], r["cenwave"],
                    r["life_adj"], r["etag"], r["last_modified"]]
            fh.write("\t".join(str(v) for v in vals) + "\n")
    print(f"selected={len(rows)} bytes={sum(r['size'] for r in rows)} events={sum(r['nevents'] for r in rows)} "
          f"rejected={dict(rejected)}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
