#!/usr/bin/env python3
"""MOSAiC ASFS Level-1 'fast' netCDF-4 -> metek_z (20 Hz vertical wind) float64.

Subcommands (all pure stdlib; network I/O is done by download.sh with curl):
  check-eml      --eml FILE --station NN
  check-listing  --days days.tsv --listing FILE --station NN
  check-file     --days days.tsv --downloads DIR --file-name NAME
  build          --days days.tsv --downloads DIR --samples-dir DIR --index FILE --stats FILE --data-root DIR
  verify         --days days.tsv --downloads DIR --samples-dir DIR --index FILE --data-root DIR --manifest FILE
"""

import argparse
import hashlib
import json
import math
import os
import re
import struct
import sys
import tomllib
import zlib

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from hdf5lite import HDF5Error, HDF5File, SparseReader, decode_chunk  # noqa: E402

DATASET_ID = "arcticdata_mosaic_asfs_metek_sonic_vertical_wind_f64"
SERIES_ID = "asfs_metek_z_20hz_f64"
PACKAGES = [("30", "doi:10.18739/A20C4SM1J"), ("40", "doi:10.18739/A2CJ87M7G"), ("50", "doi:10.18739/A2445HD46")]
DAYS_COLUMNS = ["station", "file_name", "object_id", "file_size", "file_sha256", "sonic_height", "value_count", "n_chunks",
                "chunk_bytes", "chunk_index_sha256", "small_chunk_share", "range_bytes", "ranges"]
CC0_SENTENCE = ("This work is dedicated to the public domain under the Creative Commons Universal 1.0 "
                "Public Domain Dedication.")
CHUNK = 512
ELEM = 8
FILL = -9999.0
FILL_BITS = struct.pack("<d", FILL)
MAX_FILL_FRACTION = 0.05     # per station-day
PLAUSIBLE_ABS = 30.0         # |w| (m/s) beyond which a non-fill value is counted as a glitch
MAX_GLITCH_FRACTION = 0.01   # per station-day
MIN_DISTINCT = 1000
EXPECTED_SAMPLES = 48


class LayoutError(Exception):
    pass


def fast_name_ok(name, station):
    return re.fullmatch(r"mosasfs%sfast\.level1\.\d{8}\.000000\.nc" % station, name) is not None


def chunk_index_digest(idx):
    h = hashlib.sha256()
    for (off,), addr, size, mask in idx:
        h.update(b"%d %d %d %d\n" % (off, addr, size, mask))
    return h.hexdigest()


def resolve_metek_z(f, file_size):
    """Resolve root-group link 'metek_z' by name and check the expected layout.

    Returns dict(value_count, info, chunks). Raises LayoutError on any deviation.
    """
    try:
        if f.sb_version != 0:
            raise LayoutError("superblock version %d" % f.sb_version)
        if f.eof != file_size:
            raise LayoutError("superblock EOF %d != object size %d" % (f.eof, file_size))
        links, method = f.group_links(f.root_oh)
        if method != "dense":
            raise LayoutError("root group link storage %s" % method)
        for need in ("metek_z", "time", "metek_x", "metek_y"):
            if need not in links:
                raise LayoutError("root group lacks %r" % need)
        info = f.dataset_info(links["metek_z"])
        tinfo = f.dataset_info(links["time"])
    except HDF5Error as e:
        raise LayoutError("HDF5 parse: %s" % e)
    dims = info.get("dims")
    if not dims or len(dims) != 1 or dims[0] <= 0:
        raise LayoutError("metek_z dims %r" % dims)
    if tinfo.get("dims") != dims:
        raise LayoutError("metek_z dims %r != time dims %r" % (dims, tinfo.get("dims")))
    dt = info["dtype"]
    if not (dt["class"] == 1 and dt["size"] == 8 and dt["little_endian"]):
        raise LayoutError("metek_z datatype %r" % dt)
    lay = info.get("layout", {})
    if lay.get("class") != "chunked" or lay.get("chunk") != [CHUNK] or lay.get("elem") != ELEM:
        raise LayoutError("metek_z layout %r" % lay)
    flt = info.get("filters") or []
    if [x[0] for x in flt] != [2, 1] or flt[0][2] != (ELEM,):
        raise LayoutError("metek_z filters %r" % flt)
    at = info["attrs"]
    want = {"long_name": "wind velocity in z", "units": "m/s"}
    for k, v in want.items():
        if at.get(k) != v:
            raise LayoutError("metek_z attribute %s=%r" % (k, at.get(k)))
    # the mast height of the sonic changed during the deployment (e.g. 3.3 m, 3.8 m)
    hm = re.fullmatch(r"(\d+(?:\.\d+)?) m", str(at.get("height", "")))
    if not hm or not (2.0 <= float(hm.group(1)) <= 5.0):
        raise LayoutError("metek_z attribute height=%r" % at.get("height"))
    if at.get("missing_value") != (FILL,):
        raise LayoutError("metek_z missing_value %r" % (at.get("missing_value"),))
    if "Metek" not in str(at.get("instrument", "")):
        raise LayoutError("metek_z instrument %r" % at.get("instrument"))
    try:
        idx = f.chunk_index(lay["btree"], 1)
    except HDF5Error as e:
        raise LayoutError("chunk B-tree: %s" % e)
    n = dims[0]
    nch = (n + CHUNK - 1) // CHUNK
    if len(idx) != nch:
        raise LayoutError("chunk count %d != %d" % (len(idx), nch))
    for k, ((off,), addr, size, mask) in enumerate(idx):
        if off != k * CHUNK or mask != 0 or size <= 0 or addr + size > file_size:
            raise LayoutError("bad chunk entry %d: off=%d mask=%d size=%d" % (k, off, mask, size))
    return {"value_count": n, "info": info, "chunks": idx, "height": at["height"]}


# ---------------------------------------------------------------------------
# days table / local ranges
# ---------------------------------------------------------------------------
def load_days(path):
    rows = []
    with open(path) as fh:
        head = fh.readline().rstrip("\n").split("\t")
        if head != DAYS_COLUMNS:
            raise SystemExit("days.tsv header mismatch")
        for line in fh:
            if not line.strip():
                continue
            r = dict(zip(DAYS_COLUMNS, line.rstrip("\n").split("\t")))
            for k in ("file_size", "value_count", "n_chunks", "chunk_bytes", "range_bytes"):
                r[k] = int(r[k])
            r["range_list"] = [tuple(int(x) for x in s.split("-")) for s in r["ranges"].split(";")]
            if sum(e - b for b, e in r["range_list"]) != r["range_bytes"]:
                raise SystemExit("range_bytes mismatch for %s" % r["file_name"])
            rows.append(r)
    return rows


def stem(row):
    return row["file_name"][:-len(".000000.nc")]


def range_path(downloads, row, b, e):
    return os.path.join(downloads, "ranges", stem(row), "%d-%d.bin" % (b, e))


def load_ranges(downloads, row):
    out = {}
    for b, e in row["range_list"]:
        p = range_path(downloads, row, b, e)
        if not os.path.isfile(p) or os.path.getsize(p) != e - b:
            raise SystemExit("missing or short range file %s" % p)
        with open(p, "rb") as fh:
            out[b] = fh.read()
    return out


def open_day(downloads, row):
    """Parse a station-day from its local byte ranges; check pins; return (reader, resolved)."""
    rdr = SparseReader(load_ranges(downloads, row))
    f = HDF5File(rdr)
    res = resolve_metek_z(f, row["file_size"])
    idx = res["chunks"]
    got = (res["value_count"], len(idx), sum(e[2] for e in idx), chunk_index_digest(idx), res["height"])
    want = (row["value_count"], row["n_chunks"], row["chunk_bytes"], row["chunk_index_sha256"], row["sonic_height"])
    if got != want:
        raise SystemExit("%s: parsed layout %r != pinned %r" % (row["file_name"], got, want))
    return rdr, res


def decode_day(rdr, res):
    flt = res["info"]["filters"]
    out = bytearray()
    for (off,), addr, size, mask in res["chunks"]:
        out += decode_chunk(rdr.read(addr, size), flt, mask, CHUNK * ELEM, ELEM)
    n = res["value_count"]
    tail = bytes(out[n * ELEM:])
    return bytes(out[:n * ELEM]), tail


def stats(payload):
    n = len(payload) // 8
    v = struct.unpack("<%dd" % n, payload)
    fill = 0
    run = best = 0
    nonfinite = 0
    glitch = 0
    vmin = math.inf
    vmax = -math.inf
    s = s2 = 0.0
    k = 0
    distinct = set()
    for x in v:
        if x == FILL:
            fill += 1
            run += 1
            if run > best:
                best = run
            continue
        run = 0
        if x != x or x in (math.inf, -math.inf):
            nonfinite += 1
            continue
        if x < vmin:
            vmin = x
        if x > vmax:
            vmax = x
        if abs(x) > PLAUSIBLE_ABS:
            glitch += 1
            continue
        s += x
        s2 += x * x
        k += 1
        if len(distinct) <= 200000:
            distinct.add(x)
    mean = s / k if k else 0.0
    std = math.sqrt(max(0.0, s2 / k - mean * mean)) if k else 0.0
    f32 = sum(1 for x in v[:200000] if x != FILL and x == x and struct.unpack("<f", struct.pack("<f", x))[0] == x)
    return {
        "value_count": n,
        "fill_count": fill,
        "fill_fraction": round(fill / n, 6),
        "fill_max_run": best,
        "nonfinite_count": nonfinite,
        "glitch_count": glitch,
        "glitch_fraction": round(glitch / n, 6),
        "min": vmin,
        "max": vmax,
        "plausible_mean": round(mean, 6),
        "plausible_std": round(std, 6),
        "plausible_distinct": len(distinct),
        "float32_exact_share_first200k": round(f32 / max(1, min(n, 200000) - 0), 6),
    }


def check_stats(name, st):
    if st["fill_fraction"] > MAX_FILL_FRACTION:
        raise SystemExit("%s: fill fraction %.4f > %.2f" % (name, st["fill_fraction"], MAX_FILL_FRACTION))
    if st["glitch_fraction"] > MAX_GLITCH_FRACTION or st["nonfinite_count"] > MAX_GLITCH_FRACTION * st["value_count"]:
        raise SystemExit("%s: too many implausible values %r" % (name, st))
    if st["plausible_distinct"] < MIN_DISTINCT or st["plausible_std"] < 0.01:
        raise SystemExit("%s: degenerate series %r" % (name, st))
    if not (-2.0 < st["plausible_mean"] < 2.0):
        raise SystemExit("%s: implausible mean vertical wind %r" % (name, st["plausible_mean"]))


# ---------------------------------------------------------------------------
# commands
# ---------------------------------------------------------------------------
def cmd_check_eml(a):
    t = open(a.eml, encoding="utf-8").read()
    m = re.search(r"<intellectualRights>(.*?)</intellectualRights>", t, re.S)
    if not m:
        raise SystemExit("EML lacks intellectualRights")
    norm = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", m.group(1)))
    if CC0_SENTENCE not in norm:
        raise SystemExit("EML intellectualRights lacks the CC0 dedication")
    title = "Atmospheric Surface Flux Station #%s measurements (Level 1 Raw)" % a.station
    if title not in t:
        raise SystemExit("EML title mismatch (want %r)" % title)
    if "metek_z" not in t or "wind velocity in z" not in t:
        raise SystemExit("EML does not document metek_z")
    print("eml_ok station=%s license=CC0-1.0" % a.station)


def cmd_check_listing(a):
    docs = json.load(open(a.listing))["response"]["docs"]
    by_name = {}
    for d in docs:
        by_name.setdefault(d.get("fileName", ""), []).append(d)
    fast = [d for d in docs if fast_name_ok(d.get("fileName", ""), a.station)]
    if len(fast) < 100:
        raise SystemExit("listing for station %s has only %d fast files" % (a.station, len(fast)))
    n = 0
    for r in load_days(a.days):
        if r["station"] != a.station:
            continue
        cands = by_name.get(r["file_name"], [])
        if len(cands) != 1:
            raise SystemExit("%s: %d listing entries" % (r["file_name"], len(cands)))
        d = cands[0]
        if d.get("identifier") != r["object_id"] or int(d.get("size", -1)) != r["file_size"] \
                or d.get("checksum") != r["file_sha256"]:
            raise SystemExit("%s: listing id/size/checksum differ from pins" % r["file_name"])
        if d.get("obsoletedBy"):
            raise SystemExit("%s: object is obsoleted by %s" % (r["file_name"], d["obsoletedBy"]))
        n += 1
    print("listing_ok station=%s fast_files=%d pinned_days=%d" % (a.station, len(fast), n))


def find_day(days, name):
    for r in days:
        if r["file_name"] == name:
            return r
    raise SystemExit("unknown file %s" % name)


def cmd_check_file(a):
    row = find_day(load_days(a.days), a.file_name)
    rdr, res = open_day(a.downloads, row)
    payload, _ = decode_day(rdr, res)
    st = stats(payload)
    check_stats(row["file_name"], st)
    print("file_ok %s values=%d fill=%.4f glitch=%d" % (row["file_name"], st["value_count"], st["fill_fraction"],
                                                       st["glitch_count"]))


def sample_rel(row):
    return os.path.join("samples", DATASET_ID, SERIES_ID, stem(row) + ".metek_z.f64le.bin")


def cmd_build(a):
    days = load_days(a.days)
    if len(days) != EXPECTED_SAMPLES:
        raise SystemExit("expected %d days, got %d" % (EXPECTED_SAMPLES, len(days)))
    os.makedirs(os.path.join(a.samples_dir, SERIES_ID), exist_ok=True)
    os.makedirs(os.path.dirname(a.index), exist_ok=True)
    os.makedirs(os.path.dirname(a.stats), exist_ok=True)
    rows = []
    tot = {"samples": 0, "values": 0, "bytes": 0, "fill": 0, "glitch": 0, "nonfinite": 0}
    for r in days:
        rdr, res = open_day(a.downloads, r)
        payload, _ = decode_day(rdr, res)
        st = stats(payload)
        check_stats(r["file_name"], st)
        rel = sample_rel(r)
        out = os.path.join(a.data_root, rel)
        with open(out + ".tmp", "wb") as fh:
            fh.write(payload)
        os.replace(out + ".tmp", out)
        date = r["file_name"].split(".")[2]
        row = {
            "dataset_id": DATASET_ID, "series_id": SERIES_ID, "sample_path": rel,
            "numeric_kind": "float", "bit_width": 64, "float_format": "ieee754", "endianness": "little",
            "element_size_bytes": 8, "sample_size_bytes": len(payload),
            "station": "asfs" + r["station"], "date": "%s-%s-%s" % (date[:4], date[4:6], date[6:]),
            "source_file": r["file_name"], "object_id": r["object_id"], "source_field": "metek_z",
            "fill_value": FILL, "sample_sha256": hashlib.sha256(payload).hexdigest(),
            "sonic_height": r["sonic_height"],
        }
        row.update(st)
        rows.append(row)
        tot["samples"] += 1
        tot["values"] += st["value_count"]
        tot["bytes"] += len(payload)
        tot["fill"] += st["fill_count"]
        tot["glitch"] += st["glitch_count"]
        tot["nonfinite"] += st["nonfinite_count"]
        print("built %s values=%d fill=%.4f glitch=%d min=%r max=%r" % (
            rel, st["value_count"], st["fill_fraction"], st["glitch_count"], st["min"], st["max"]), flush=True)
    with open(a.index + ".tmp", "w") as fh:
        for row in rows:
            fh.write(json.dumps(row, sort_keys=True) + "\n")
    os.replace(a.index + ".tmp", a.index)
    tot["fill_fraction"] = round(tot["fill"] / tot["values"], 6)
    with open(a.stats, "w") as fh:
        fh.write(json.dumps(tot, indent=2) + "\n")
    print("build_totals " + json.dumps(tot))


def independent_decode(rdr, res):
    """Second decode path: streaming zlib + per-element byte gather (no slice unshuffle)."""
    out = bytearray()
    for (off,), addr, size, mask in res["chunks"]:
        d = zlib.decompressobj()
        raw = d.decompress(rdr.read(addr, size)) + d.flush()
        if len(raw) != CHUNK * ELEM or not d.eof:
            raise SystemExit("independent decode: bad chunk at %d" % addr)
        for i in range(CHUNK):
            out += bytes(raw[j * CHUNK + i] for j in range(ELEM))
    return bytes(out[:res["value_count"] * ELEM])


def cmd_verify(a):
    days = load_days(a.days)
    man = tomllib.loads(open(a.manifest, encoding="utf-8").read())
    series = [s for s in man["series"] if s["id"] == SERIES_ID]
    if len(series) != 1:
        raise SystemExit("manifest series missing")
    s = series[0]
    idx = [json.loads(l) for l in open(a.index) if l.strip()]
    if len(idx) != len(days) or len(idx) != s["sample_count"] or len(idx) != EXPECTED_SAMPLES:
        raise SystemExit("sample count mismatch: index=%d days=%d manifest=%d" % (len(idx), len(days), s["sample_count"]))
    on_disk = sorted(os.listdir(os.path.join(a.samples_dir, SERIES_ID)))
    if len(on_disk) != len(days):
        raise SystemExit("unexpected files in sample directory: %d" % len(on_disk))
    total = 0
    values = 0
    digests = set()
    for r, ix in zip(days, idx):
        rel = sample_rel(r)
        for k, want in (("dataset_id", DATASET_ID), ("series_id", SERIES_ID), ("numeric_kind", "float"),
                        ("bit_width", 64), ("endianness", "little"), ("element_size_bytes", 8),
                        ("float_format", "ieee754"), ("sample_path", rel), ("source_file", r["file_name"])):
            if ix.get(k) != want:
                raise SystemExit("%s: index %s=%r want %r" % (r["file_name"], k, ix.get(k), want))
        p = os.path.join(a.data_root, rel)
        data = open(p, "rb").read()
        if len(data) != ix["sample_size_bytes"] or len(data) != 8 * ix["value_count"] \
                or ix["value_count"] != r["value_count"]:
            raise SystemExit("%s: size mismatch" % rel)
        rdr, res = open_day(a.downloads, r)
        ref = independent_decode(rdr, res)
        if ref != data:
            raise SystemExit("%s: sample bytes differ from independent re-decode" % rel)
        st = stats(data)
        for k, v in st.items():
            if ix.get(k) != v:
                raise SystemExit("%s: index %s=%r recomputed %r" % (rel, k, ix.get(k), v))
        check_stats(rel, st)
        dg = hashlib.sha256(data).hexdigest()
        if dg != ix["sample_sha256"] or dg in digests:
            raise SystemExit("%s: digest mismatch or duplicate sample" % rel)
        digests.add(dg)
        total += len(data)
        values += st["value_count"]
        print("verified %s values=%d fill=%.4f glitch=%d" % (rel, st["value_count"], st["fill_fraction"],
                                                            st["glitch_count"]), flush=True)
    if total != s["total_size_bytes"]:
        raise SystemExit("total bytes %d != manifest %d" % (total, s["total_size_bytes"]))
    if total > 1_000_000_000:
        raise SystemExit("primary output exceeds 1 GB")
    stations = {ix["station"] for ix in idx}
    if stations != {"asfs30", "asfs40", "asfs50"}:
        raise SystemExit("station coverage %r" % stations)
    print("verify_ok samples=%d values=%d bytes=%d" % (len(idx), values, total))


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("check-eml"); p.add_argument("--eml", required=True); p.add_argument("--station", required=True)
    p = sub.add_parser("check-listing"); p.add_argument("--days", required=True); p.add_argument("--listing", required=True)
    p.add_argument("--station", required=True)
    p = sub.add_parser("check-file"); p.add_argument("--days", required=True); p.add_argument("--downloads", required=True)
    p.add_argument("--file-name", required=True)
    for name in ("build", "verify"):
        p = sub.add_parser(name)
        p.add_argument("--days", required=True); p.add_argument("--downloads", required=True)
        p.add_argument("--samples-dir", required=True); p.add_argument("--index", required=True)
        p.add_argument("--data-root", required=True)
        if name == "build":
            p.add_argument("--stats", required=True)
        else:
            p.add_argument("--manifest", required=True)
    a = ap.parse_args()
    {"check-eml": cmd_check_eml, "check-listing": cmd_check_listing, "check-file": cmd_check_file,
     "build": cmd_build, "verify": cmd_verify}[a.cmd](a)


if __name__ == "__main__":
    main()
