#!/usr/bin/env python3
"""Polar VIS Earth Camera (po_earth-camera-full_vis) native 8-bit compressed
image counts: license checks, payload validation and build. All local-only;
download.sh does the curl I/O.

Subcommands:
  check-license DATACITE_E0 DATACITE_KP NASA_HTML
                     DataCite records of DOIs 10.48322/ma2e-tm75 (Earth Camera
                     calibrated E0) and 10.48322/acg3-wk97 (Earth Camera key
                     parameters) must carry rightsIdentifier cc0-1.0; the NASA
                     Science Data license page must state CC0 for NASA-led
                     mission data.
  inventory          open every pinned file, run all identity/layout checks,
                     decode every Image_Counts record, apply the frame policy,
                     write download_inventory.json
  build              emit samples, index and ingest stats

One sample = one Earth-camera exposure: the 256 x 256 CDF_UINT1 Image_Counts
record exactly as stored (CDF column-major with dims [image_column,
image_row], so the column index varies fastest: 256 consecutive bytes are one
image row, rows 1..256 in order), unchanged quasi-logarithmic on-board codes.

Frame policy (identical in scripts/verify_samples.py):
  file:  Sensor (non-record-varying) must be 0 (Earth camera); ExpandedCount
         must equal the pinned quasi-log table (one compression encoding).
  frame, in this order:
    Filter number != 0 (UV)                      -> dropped_filter
    D_Qual != 0 (frame sync error bit 0, frame counters error bit 1, image
      data fill frame bit 2, or D_Qual FILLVAL)  -> dropped_quality
    more than 2,048 pixels at code 255 (FILLVAL / overflow code)
                                                 -> dropped_fill_block
    one code >= 80% of pixels, or < 32 distinct codes
                                                 -> dropped_flat
  The remaining candidates of a day, in record order, are thinned to at most
  160 evenly spaced frames: if n <= 160 all, else indexes
  floor((2j+1)*n/320) for j = 0..159.
"""
from __future__ import annotations

import argparse
import datetime
import hashlib
import html
import json
import re
import struct
import sys
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))

from cdfrange import CDF, CPR_GZIP, BytesSource, CDFError  # noqa: E402

DATASET_ID = "spdf_polar_vis_earth_camera_compressed_counts_u8"
SERIES_ID = "polar_vis_earth_camera_uv_image_counts_u8"
BASE_URL = "https://gov-nasa-hdrl-data1.s3.amazonaws.com/"
KEY_PREFIX = "spdf/cdaweb/data/polar/vis/vis_earth-camera-full/"
SOURCES_SHA256 = "40d77d422c689eb19e83fd900876f791ec5994431e1855b7d21197a1f7a1bbbd"
SOURCES_COUNT = 12

VAR = "Image_Counts"
SIDE = 256
FRAME = SIDE * SIDE
FILL = 255
MAX_FILL_PIXELS = 2048
MAX_MODE_FRACTION = 0.80
MIN_DISTINCT = 32
PER_DAY = 160
PER_RECORD = {"Epoch": (31, []), "D_Qual": (4, []), "Filter": (4, [2]), "Int_Time_Half": (22, [])}

DOIS = {"10.48322/ma2e-tm75": "Polar Visible Imaging System (VIS) Earth Camera Images",
        "10.48322/acg3-wk97": "Polar Visible Imaging System Earth Camera Key Parameters"}
NASA_LICENSE_SENTENCE = (
    "Unless the data file is marked with a restrictive notice or license, data that is "
    "provided from a NASA-led mission including observations, engineering, calibration, "
    "and auxiliary data are licensed as Creative Commons Zero"
)

if sys.byteorder != "little":
    raise SystemExit("this recipe assumes a little-endian host")


# --------------------------------------------------------------------- sources
def load_sources(recipe_dir: Path) -> list[dict]:
    raw = (recipe_dir / "sources.tsv").read_bytes()
    got = hashlib.sha256(raw).hexdigest()
    if got != SOURCES_SHA256:
        raise SystemExit(f"sources.tsv SHA-256 {got} != pinned {SOURCES_SHA256}")
    lines = raw.decode().splitlines()
    if lines[0].split("\t") != ["year", "date", "key", "size_bytes", "md5_etag", "last_modified"]:
        raise SystemExit("sources.tsv header changed")
    out = []
    for ln in lines[1:]:
        year, date, key, size, md5, lm = ln.split("\t")
        m = re.fullmatch(re.escape(KEY_PREFIX) + r"(\d{4})/po_earth-camera-full_vis_(\d{8})_v(\d\d)\.cdf", key)
        if not m or m.group(1) != year or m.group(2) != date or not re.fullmatch(r"[0-9a-f]{32}", md5):
            raise SystemExit(f"bad sources.tsv row {ln!r}")
        out.append({"year": year, "date": date, "key": key, "size": int(size), "md5": md5,
                    "last_modified": lm, "name": key.rsplit("/", 1)[1]})
    if len(out) != SOURCES_COUNT:
        raise SystemExit(f"sources.tsv has {len(out)} rows, expected {SOURCES_COUNT}")
    return out


# --------------------------------------------------------------------- license
def cmd_check_license(dc_e0: Path, dc_kp: Path, nasa: Path) -> None:
    for path, (doi, title) in zip((dc_e0, dc_kp), DOIS.items()):
        d = json.loads(path.read_text())["data"]
        attrs = d["attributes"]
        if d.get("id", "").lower() != doi:
            raise SystemExit(f"DataCite record id {d.get('id')} != {doi}")
        rights = attrs.get("rightsList") or []
        if not any((r.get("rightsIdentifier") or "").lower() == "cc0-1.0" for r in rights):
            raise SystemExit(f"DataCite {doi} rightsList lacks cc0-1.0: {rights}")
        titles = " ".join(t.get("title", "") for t in attrs.get("titles", []))
        if title not in titles:
            raise SystemExit(f"DataCite {doi} title unexpected: {titles}")
        if attrs.get("publisher") not in ("Space Physics Data Facility", {"name": "Space Physics Data Facility"}):
            raise SystemExit(f"DataCite {doi} publisher unexpected: {attrs.get('publisher')}")
    n = nasa.read_text(encoding="utf-8", errors="replace")
    n = re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", n)))
    if NASA_LICENSE_SENTENCE not in n or "There are no restrictions on the usage of these data" not in n:
        raise SystemExit("NASA Science Data license page no longer states CC0 for NASA-led missions")
    print(f"license ok: DataCite {', '.join(DOIS)} cc0-1.0, NASA CC0 policy")


# --------------------------------------------------------------------- decode
def open_cdf(path: Path, src: dict) -> CDF:
    data = path.read_bytes()
    if len(data) != src["size"]:
        raise CDFError(f"{path.name}: size {len(data)} != pinned {src['size']}")
    return CDF(BytesSource(data), len(data))


def epoch_utc(ms: float) -> datetime.datetime:
    return datetime.datetime(1, 1, 1) + datetime.timedelta(milliseconds=ms - 366 * 86400000)


def expanded_count_table() -> list[float]:
    """Mean uncompressed count per code of the VIS quasi-log compression:
    codes 0-63 exact; then octaves of 32 codes whose step doubles (2, 4, ...
    64), i.e. code 64+32k+j covers [64*2^k + j*2^(k+1), +2^(k+1))."""
    out = []
    for c in range(256):
        if c < 64:
            out.append(float(c))
        else:
            k, j = divmod(c - 64, 32)
            w = 2 ** (k + 1)
            out.append(64 * 2 ** k + j * w + (w - 1) / 2)
    return out


def check_identity(c: CDF, src: dict) -> None:
    name = src["name"]
    g = {k: (v[0] if v else None) for k, v in c.global_attrs.items()}
    want = {"Logical_source": "po_earth-camera-full_vis", "Logical_file_id": name[:-4],
            "Source_name": "POLAR>Polar Plasma Laboratory", "Descriptor": "VIS>Visible Imaging System"}
    for k, v in want.items():
        if g.get(k) != v:
            raise CDFError(f"{name}: global {k} = {g.get(k)!r}, expected {v!r}")
    if c.encoding != 1 or c.row_major:
        raise CDFError(f"{name}: encoding {c.encoding} / row_major {c.row_major}; expected NETWORK column-major")
    v = c.zvars.get(VAR)
    if v is None or v.data_type != 11 or v.dims != [SIDE, SIDE] or v.dim_varys != [True, True] \
            or v.num_elems != 1 or not (v.flags & 1):
        raise CDFError(f"{name}: Image_Counts is not a record-varying CDF_UINT1 [256,256]")
    if c.compression(VAR)[0] not in (0, CPR_GZIP):
        raise CDFError(f"{name}: Image_Counts compression {c.compression(VAR)} is neither none nor GZIP")
    a = c.var_attrs[VAR]
    for k, want_v in (("FILLVAL", [FILL]), ("UNITS", "Counts"), ("DEPEND_1", "image_column"),
                      ("DEPEND_2", "image_row")):
        if a.get(k) != want_v:
            raise CDFError(f"{name}: Image_Counts:{k} = {a.get(k)!r}, expected {want_v!r}")
    if "quasi-logarithmically compressed" not in str(a.get("CATDESC", "")):
        raise CDFError(f"{name}: Image_Counts CATDESC lacks 'quasi-logarithmically compressed'")
    nrec = v.max_rec + 1
    if not 1 <= nrec <= 5000:
        raise CDFError(f"{name}: implausible record count {nrec}")
    for pname, (dt, dims) in PER_RECORD.items():
        pv = c.zvars.get(pname)
        if pv is None or pv.data_type != dt or pv.dims != dims or pv.max_rec != v.max_rec or not (pv.flags & 1):
            raise CDFError(f"{name}: per-record variable {pname} missing or inconsistent")
    e = c.zvars.get("ExpandedCount")
    if e is None or e.data_type != 21 or e.dims != [256] or (e.flags & 1):
        raise CDFError(f"{name}: ExpandedCount is not a non-record-varying CDF_REAL4 [256]")
    if list(struct.unpack(">256f", c.read_raw("ExpandedCount"))) != expanded_count_table():
        raise CDFError(f"{name}: ExpandedCount differs from the pinned quasi-log table (other encoding)")
    s = c.zvars.get("Sensor")
    if s is None or s.data_type != 11 or s.dims != [] or (s.flags & 1):
        raise CDFError(f"{name}: Sensor is not a non-record-varying CDF_UINT1 scalar")


def per_record(c: CDF, name: str) -> list:
    raw = c.read_raw(name)
    ch, size = {4: ("i", 4), 22: ("d", 8), 31: ("d", 8)}[c.zvars[name].data_type]
    vals = struct.unpack(f">{len(raw) // size}{ch}", raw)
    k = c.zvars[name].record_values
    return [vals[i] if k == 1 else vals[i * k:(i + 1) * k] for i in range(len(vals) // k)]


def frame_stats(f: bytes) -> dict:
    hist = [f.count(bytes([v])) for v in range(256)]
    nz = [v for v in range(256) if hist[v]]
    mode = max(range(256), key=lambda v: (hist[v], -v))
    return {"distinct_values": len(nz), "min": nz[0], "max": nz[-1], "mode_value": mode,
            "mode_fraction": round(hist[mode] / len(f), 6), "count_255": hist[FILL], "hist": hist}


def select(n: int) -> list[int]:
    if n <= PER_DAY:
        return list(range(n))
    return [((2 * j + 1) * n) // (2 * PER_DAY) for j in range(PER_DAY)]


def extract(c: CDF, src: dict) -> tuple[list[dict], dict]:
    """Return (selected frames [{record, bytes, meta}], per-file stats)."""
    check_identity(c, src)
    sensor = c.read_raw("Sensor")
    if sensor != b"\x00":
        raise CDFError(f"{src['name']}: Sensor = {sensor!r}, expected 0 (Earth camera)")
    nrec = c.zvars[VAR].max_rec + 1
    meta = {n: per_record(c, n) for n in PER_RECORD}
    data = c.read_raw(VAR)
    if len(data) != nrec * FRAME:
        raise CDFError(f"{src['name']}: Image_Counts decoded to {len(data)} bytes")
    day0 = datetime.datetime.strptime(src["date"], "%Y%m%d")
    st = {"source_records": nrec, "dropped_filter": 0, "dropped_quality": 0, "dropped_fill_block": 0,
          "dropped_flat": 0, "candidates": 0, "selected": 0}
    cands = []
    for r in range(nrec):
        filt = meta["Filter"][r]
        if filt[0] != 0:
            st["dropped_filter"] += 1
            continue
        if meta["D_Qual"][r] != 0:
            st["dropped_quality"] += 1
            continue
        f = data[r * FRAME:(r + 1) * FRAME]
        fs = frame_stats(f)
        if fs["count_255"] > MAX_FILL_PIXELS:
            st["dropped_fill_block"] += 1
            continue
        if fs["mode_fraction"] >= MAX_MODE_FRACTION or fs["distinct_values"] < MIN_DISTINCT:
            st["dropped_flat"] += 1
            continue
        t = epoch_utc(meta["Epoch"][r])
        if not day0 <= t < day0 + datetime.timedelta(days=1):
            raise CDFError(f"{src['name']}: record {r} Epoch {t} outside the file day")
        fs.pop("hist")
        cands.append({"record": r, "bytes": f, "epoch_utc": t.strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z",
                      "int_time_half_ms": meta["Int_Time_Half"][r], "filter_wavelength_angstrom": filt[1],
                      **fs})
    st["candidates"] = len(cands)
    chosen = [cands[i] for i in select(len(cands))]
    st["selected"] = len(chosen)
    return chosen, st


def sample_rel(src: dict, fr: dict) -> str:
    hms = fr["epoch_utc"][11:19].replace(":", "")
    return (f"samples/{DATASET_ID}/{SERIES_ID}/{src['year']}/"
            f"po_vis_earth_{src['date']}_{hms}_r{fr['record']:04d}.bin")


# --------------------------------------------------------------------- commands
def cmd_inventory(downloads: Path, recipe_dir: Path) -> None:
    inv = []
    for s in load_sources(recipe_dir):
        c = open_cdf(downloads / "cdf" / s["name"], s)
        chosen, st = extract(c, s)
        st.update({"file": s["name"], "cdf_version": list(c.version), "leaves": len(c.leaves(VAR))})
        inv.append(st)
        print(f"{s['name']}: {st}")
        if not chosen:
            raise SystemExit(f"{s['name']}: no frame passes the policy")
    (downloads / "download_inventory.json").write_text(json.dumps(inv, indent=1) + "\n")
    print(f"inventory ok: {len(inv)} files, {sum(x['selected'] for x in inv)} selected frames")


def cmd_build(downloads: Path, recipe_dir: Path, data_root: Path) -> None:
    sample_root = data_root / "samples" / DATASET_ID
    index_dir = data_root / "index" / DATASET_ID
    filt_dir = data_root / "filtered" / DATASET_ID
    for d in (sample_root, index_dir, filt_dir):
        d.mkdir(parents=True, exist_ok=True)
    for old in sample_root.rglob("*.bin"):
        old.unlink()
    rows, per_file, totals = [], [], {}
    pooled = [0] * 256
    for s in load_sources(recipe_dir):
        c = open_cdf(downloads / "cdf" / s["name"], s)
        chosen, st = extract(c, s)
        for k, v in st.items():
            totals[k] = totals.get(k, 0) + v
        per_file.append({"file": s["name"], **st})
        for fr in chosen:
            b = fr.pop("bytes")
            for v in range(256):
                pooled[v] += b.count(bytes([v]))
            rel = sample_rel(s, fr)
            out = data_root / rel
            out.parent.mkdir(parents=True, exist_ok=True)
            tmp = out.with_suffix(".bin.part")
            tmp.write_bytes(b)
            tmp.replace(out)
            rows.append({
                "dataset_id": DATASET_ID, "series_id": SERIES_ID, "sample_path": rel,
                "numeric_kind": "uint", "bit_width": 8, "endianness": "little",
                "element_size_bytes": 1, "sample_size_bytes": len(b), "value_count": len(b),
                "sample_shape": [SIDE, SIDE], "sample_axes": ["image_row", "image_column"],
                "year": int(s["year"]), "date": s["date"], "source_key": s["key"], "source_variable": VAR,
                **fr, "sha256": hashlib.sha256(b).hexdigest(),
            })
        print(f"{s['name']}: {st}")
    with open(index_dir / "samples.jsonl", "w") as f:
        for r in rows:
            f.write(json.dumps(r, sort_keys=True) + "\n")
    tot = sum(pooled)
    top = sorted(range(256), key=lambda v: -pooled[v])[:8]
    stats = {"samples": len(rows), "values": sum(r["value_count"] for r in rows),
             "bytes": sum(r["sample_size_bytes"] for r in rows), "per_file": per_file, "totals": totals,
             "pooled_top_codes": [[v, pooled[v], round(pooled[v] / tot, 6)] for v in top] if tot else []}
    (filt_dir / "ingest_stats.json").write_text(json.dumps(stats, indent=1) + "\n")
    print(f"build: {stats['samples']} samples, {stats['bytes']} bytes; totals {totals}; "
          f"pooled top codes {stats['pooled_top_codes'][:4]}")
    if not rows:
        raise SystemExit("no samples emitted")


def main() -> int:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    lic = sub.add_parser("check-license")
    lic.add_argument("datacite_e0", type=Path)
    lic.add_argument("datacite_kp", type=Path)
    lic.add_argument("nasa", type=Path)
    for name in ("inventory", "build"):
        p = sub.add_parser(name)
        p.add_argument("--downloads", type=Path, required=True)
        p.add_argument("--recipe-dir", type=Path, required=True)
        if name == "build":
            p.add_argument("--data-root", type=Path, required=True)
    a = ap.parse_args()
    try:
        if a.cmd == "check-license":
            cmd_check_license(a.datacite_e0, a.datacite_kp, a.nasa)
        elif a.cmd == "inventory":
            cmd_inventory(a.downloads, a.recipe_dir)
        else:
            cmd_build(a.downloads, a.recipe_dir, a.data_root)
    except CDFError as exc:
        raise SystemExit(f"CDF error: {exc}") from None
    return 0


if __name__ == "__main__":
    sys.exit(main())
