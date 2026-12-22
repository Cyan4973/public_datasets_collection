#!/usr/bin/env python3
"""Tile selection and payload validation for geobasis_nrw_3dm_als_fullwave_echo_pulse_width_u8.

Subcommands
  select          print the deterministic tile selection derived from the
                  opengeodata.nrw.de XML folder listing and 3dm_nw.csv
                  (inside 3dm_meta.zip)
  make-sources    join the selection with LAS header prefixes (range GETs made
                  by discover.sh) and write sources.tsv
  check-selection check that every pinned tile is still listed with its pinned
                  size, timestamp and Aktualitaet (fatal otherwise) and report
                  whether a fresh selection would differ (warning only: the
                  listing and the CSV are republished weekly)
  check-tile      validate one downloaded LAZ tile and print its sha256
  check-all       run check-tile over every pinned tile
  self-test       exercise the parsers and the selection rule on synthetic input

Selection rule (also documented in README.md and the manifest):
  1. tiles of 3dm_nw.csv whose Aktualitaet (acquisition date) lies in
     2022-01-01 .. 2024-03-31. This keeps the leaf-off campaigns of early
     2022, winter 2022/23 and winter 2023/24 and excludes (a) 2020-2021 tiles,
     some of which carry a coarse 0-18 or constant User Data alphabet, and
     (b) the whole winter 2024/25 campaign (Aktualitaet 2024-11-30 ..
     2025-02-22), in which several flight blocks carry an offset pulse-width
     scale (single-return ground echoes around 51 instead of 2-8);
  2. the tile is listed in the XML folder listing with a size in
     [50,000,000, 100,000,000) bytes (bounds pure-Python decode time and drops
     clipped border tiles);
  3. stratify by calendar year of Aktualitaet (2022, 2023, 2024); inside each
     stratum sort by tile name and keep the K=8 tiles at ranks
     floor((2i+1)*m/(2K)), i = 0..K-1.
The rule never looks at the User Data values.

Only the Python standard library is used.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import io
import re
import struct
import sys
import tempfile
import zipfile
from pathlib import Path

DATASET_ID = "geobasis_nrw_3dm_als_fullwave_echo_pulse_width_u8"
URL_PREFIX = "https://www.opengeodata.nrw.de/produkte/geobasis/hm/3dm_l_las/3dm_l_las/"
DATE_LO = "2022-01-01"
DATE_HI = "2024-03-31"
SIZE_LO = 50_000_000  # inclusive
SIZE_HI = 100_000_000  # exclusive
YEARS = ("2022", "2023", "2024")
K = 8
MIN_LISTED_TILES = 35_000

EXPECT_SYSTEM_ID = "Geobasis NRW"
EXPECT_SOFTWARE_PREFIX = "LAStools"
EXPECT_POINT_FORMAT_RAW = 0x81  # PDRF 1 with the LASzip compression bit
EXPECT_RECORD_LENGTH = 28
EXPECT_SCALE = (0.01, 0.01, 0.01)
LASZIP_USER_ID = b"laszip encoded"
LASZIP_RECORD_ID = 22204
EXPECT_ITEMS = [(6, 20, 2), (7, 8, 2)]  # POINT10 v2, GPSTIME11 v2
EXPECT_CHUNK = 50000

SOURCES_FIELDS = [
    "year", "rank", "tile", "aktualitaet", "file_name", "size_bytes", "listing_timestamp",
    "point_count", "points_by_return", "creation", "laszip_version", "sha256", "url",
]

LISTING_RE = re.compile(r'<file name="([^"]+)" size="(\d+)" timestamp="([^"]+)"\s*/>')


def cstr(raw: bytes) -> str:
    return raw.split(b"\0", 1)[0].decode("ascii", "replace").strip()


# ---------------------------------------------------------------- parsing

def parse_listing_text(text: str) -> dict:
    if "<opengeodata>" not in text or 'name="3dm_kacheln"' not in text:
        raise SystemExit("listing is not the opengeodata.nrw.de 3dm_l_las XML folder listing")
    out = {}
    for m in LISTING_RE.finditer(text):
        out[m.group(1)] = (int(m.group(2)), m.group(3))
    return out


def parse_meta_csv_text(text: str) -> dict:
    lines = text.splitlines()
    try:
        h = next(i for i, l in enumerate(lines) if l.startswith("Kachelname;"))
    except StopIteration:
        raise SystemExit("3dm_nw.csv has no Kachelname header line")
    cols = lines[h].split(";")
    if cols[:2] != ["Kachelname", "Aktualitaet"]:
        raise SystemExit(f"3dm_nw.csv: unexpected columns {cols[:4]}")
    out = {}
    for l in lines[h + 1:]:
        if not l.strip():
            continue
        f = l.split(";")
        if not re.fullmatch(r"3dm_32_\d{3}_\d{4}_1_nw", f[0]) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", f[1]):
            raise SystemExit(f"3dm_nw.csv: malformed row {l[:80]!r}")
        out[f[0]] = f[1]
    return out


def load_meta(path: Path) -> dict:
    with zipfile.ZipFile(path) as z:
        if "3dm_nw.csv" not in z.namelist():
            raise SystemExit(f"{path}: 3dm_nw.csv missing")
        return parse_meta_csv_text(z.read("3dm_nw.csv").decode("latin-1"))


def load_listing(path: Path) -> dict:
    return parse_listing_text(path.read_text(encoding="utf-8"))


def select(listing: dict, meta: dict) -> tuple:
    strata = {y: [] for y in YEARS}
    for tile, date in meta.items():
        if not DATE_LO <= date <= DATE_HI:
            continue
        name = tile + ".laz"
        if name not in listing:
            continue
        size, ts = listing[name]
        if not SIZE_LO <= size < SIZE_HI:
            continue
        strata[date[:4]].append({"tile": tile, "aktualitaet": date, "file_name": name,
                                 "size_bytes": size, "listing_timestamp": ts, "url": URL_PREFIX + name})
    chosen = []
    sizes = {}
    for y in YEARS:
        t = sorted(strata[y], key=lambda r: r["tile"])
        m = len(t)
        sizes[y] = m
        if m < K:
            raise SystemExit(f"stratum {y}: only {m} qualifying tiles")
        for i in range(K):
            r = dict(t[(2 * i + 1) * m // (2 * K)])
            r["year"] = y
            r["rank"] = i
            chosen.append(r)
    return chosen, sizes


# ---------------------------------------------------------------- LAS header

def parse_las_header(raw: bytes) -> dict:
    if len(raw) < 227 or raw[:4] != b"LASF":
        raise ValueError("missing LASF signature or short header")
    vmaj, vmin = raw[24], raw[25]
    day, year, header_size, offset_points, num_vlrs, fmt_raw, rec_len, legacy = struct.unpack_from("<HHHIIBHI", raw, 90)
    pbr = list(struct.unpack_from("<5I", raw, 111))
    scale = struct.unpack_from("<3d", raw, 131)
    offset = struct.unpack_from("<3d", raw, 155)
    maxx, minx, maxy, miny, maxz, minz = struct.unpack_from("<6d", raw, 179)
    hdr = {
        "version": (vmaj, vmin), "system_id": cstr(raw[26:58]), "software": cstr(raw[58:90]),
        "creation": (year, day), "header_size": header_size, "offset_to_points": offset_points,
        "num_vlrs": num_vlrs, "format_raw": fmt_raw, "record_length": rec_len, "point_count": legacy,
        "points_by_return": pbr, "scale": scale, "offset": offset,
        "bbox": (minx, miny, maxx, maxy), "laszip": None,
    }
    pos = header_size
    for _ in range(num_vlrs):
        if pos + 54 > len(raw):
            raise ValueError("VLRs extend past the probed prefix")
        user_id = raw[pos + 2:pos + 18].split(b"\0", 1)[0]
        record_id, rlen = struct.unpack_from("<HH", raw, pos + 18)
        body = raw[pos + 54:pos + 54 + rlen]
        if user_id == LASZIP_USER_ID and record_id == LASZIP_RECORD_ID:
            comp, coder, vma, vmi, rev, opts, chunk = struct.unpack_from("<HHBBHII", body, 0)
            n_items = struct.unpack_from("<H", body, 32)[0]
            items = [struct.unpack_from("<HHH", body, 34 + 6 * i) for i in range(n_items)]
            hdr["laszip"] = {"compressor": comp, "coder": coder, "version": f"{vma}.{vmi}r{rev}",
                             "chunk_size": chunk, "items": [tuple(i) for i in items]}
        pos += 54 + rlen
    return hdr


def header_problems(hdr: dict) -> list:
    p = []
    if hdr["version"] != (1, 2):
        p.append(f"LAS version {hdr['version']}")
    if hdr["system_id"] != EXPECT_SYSTEM_ID:
        p.append(f"system id {hdr['system_id']!r}")
    if not hdr["software"].startswith(EXPECT_SOFTWARE_PREFIX):
        p.append(f"software {hdr['software']!r}")
    if hdr["format_raw"] != EXPECT_POINT_FORMAT_RAW:
        p.append(f"point format byte 0x{hdr['format_raw']:02x}")
    if hdr["record_length"] != EXPECT_RECORD_LENGTH:
        p.append(f"record length {hdr['record_length']}")
    if tuple(round(s, 6) for s in hdr["scale"]) != EXPECT_SCALE:
        p.append(f"scale {hdr['scale']}")
    # LAS 1.2 legacy points-by-return has 5 slots (returns 1..5). NRW tiles
    # also hold synthetic fill points with return number 0 and real returns
    # 6/7, which the header does not count, so the sum is at most the count.
    if sum(hdr["points_by_return"]) > hdr["point_count"]:
        p.append(f"points-by-return sum {sum(hdr['points_by_return'])} > point count {hdr['point_count']}")
    lz = hdr["laszip"]
    if lz is None:
        p.append("no LASzip VLR")
    else:
        if lz["compressor"] != 2 or lz["coder"] != 0:
            p.append(f"LASzip compressor/coder {lz['compressor']}/{lz['coder']}")
        if lz["items"] != EXPECT_ITEMS:
            p.append(f"LASzip items {lz['items']}")
        if lz["chunk_size"] != EXPECT_CHUNK:
            p.append(f"LASzip chunk size {lz['chunk_size']}")
    return p


# ---------------------------------------------------------------- sources

def load_sources(path: Path) -> list:
    with path.open(encoding="utf-8", newline="") as fh:
        rows = list(csv.DictReader(fh, delimiter="\t"))
    if not rows or list(rows[0].keys()) != SOURCES_FIELDS:
        raise SystemExit(f"{path}: unexpected sources.tsv columns")
    for r in rows:
        r["rank"] = int(r["rank"])
        r["size_bytes"] = int(r["size_bytes"])
        r["point_count"] = int(r["point_count"])
        r["points_by_return"] = [int(v) for v in r["points_by_return"].split(",")]
        if len(r["points_by_return"]) != 5 or r["url"] != URL_PREFIX + r["file_name"]:
            raise SystemExit(f"{path}: malformed row for {r['tile']}")
    return rows


def check_tile_file(row: dict, path: Path, want_sha: bool = True) -> str:
    size = path.stat().st_size
    if size != row["size_bytes"]:
        raise SystemExit(f"{path.name}: size {size} != pinned {row['size_bytes']}")
    with path.open("rb") as fh:
        raw = fh.read(65536)
    hdr = parse_las_header(raw)
    probs = header_problems(hdr)
    if hdr["point_count"] != row["point_count"]:
        probs.append(f"point count {hdr['point_count']} != pinned {row['point_count']}")
    if hdr["points_by_return"] != row["points_by_return"]:
        probs.append("points-by-return differ from pinned")
    if f"{hdr['creation'][0]}-{hdr['creation'][1]:03d}" != row["creation"]:
        probs.append(f"creation {hdr['creation']} != pinned {row['creation']}")
    if hdr["laszip"] and hdr["laszip"]["version"] != row["laszip_version"]:
        probs.append(f"LASzip version {hdr['laszip']['version']} != pinned {row['laszip_version']}")
    tile = row["tile"]
    e, n = int(tile.split("_")[2]), int(tile.split("_")[3])
    minx, miny, maxx, maxy = hdr["bbox"]
    if not (e * 1000 <= minx and maxx < e * 1000 + 1000 and n * 1000 <= miny and maxy < n * 1000 + 1000):
        probs.append(f"bbox {hdr['bbox']} outside tile {tile}")
    if probs:
        raise SystemExit(f"{path.name}: " + "; ".join(probs))
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for block in iter(lambda: fh.read(1 << 22), b""):
            h.update(block)
    digest = h.hexdigest()
    if want_sha and row["sha256"] and digest != row["sha256"]:
        raise SystemExit(f"{path.name}: sha256 {digest} != pinned {row['sha256']}")
    # the file must end after the LASzip chunk table: its offset is stored at
    # offset_to_points and must lie inside the file
    with path.open("rb") as fh:
        fh.seek(hdr["offset_to_points"])
        (table_offset,) = struct.unpack("<q", fh.read(8))
    if not hdr["offset_to_points"] < table_offset < size:
        raise SystemExit(f"{path.name}: chunk table offset {table_offset} outside the file")
    return digest


# ---------------------------------------------------------------- commands

def cmd_select(a):
    chosen, sizes = select(load_listing(Path(a.listing)), load_meta(Path(a.meta)))
    print("strata " + " ".join(f"{y}={m}" for y, m in sizes.items()))
    for r in chosen:
        print(r["year"], r["rank"], r["tile"], r["aktualitaet"], r["size_bytes"], r["listing_timestamp"], sep="\t")


def cmd_make_sources(a):
    chosen, _ = select(load_listing(Path(a.listing)), load_meta(Path(a.meta)))
    out = []
    for r in chosen:
        raw = (Path(a.probe_dir) / r["file_name"]).read_bytes()
        hdr = parse_las_header(raw)
        probs = header_problems(hdr)
        if probs:
            raise SystemExit(f"{r['file_name']}: " + "; ".join(probs))
        r = dict(r)
        r["point_count"] = hdr["point_count"]
        r["points_by_return"] = ",".join(map(str, hdr["points_by_return"]))
        r["creation"] = f"{hdr['creation'][0]}-{hdr['creation'][1]:03d}"
        r["laszip_version"] = hdr["laszip"]["version"]
        r["sha256"] = ""
        out.append(r)
    with open(a.out, "w", encoding="utf-8", newline="") as fh:
        w = csv.DictWriter(fh, SOURCES_FIELDS, delimiter="\t", lineterminator="\n", extrasaction="ignore")
        w.writeheader()
        w.writerows(out)
    print(f"wrote {len(out)} rows, {sum(r['size_bytes'] for r in out)} bytes, "
          f"{sum(r['point_count'] for r in out)} points")


def cmd_check_selection(a):
    listing = load_listing(Path(a.listing))
    meta = load_meta(Path(a.meta))
    if len(listing) < MIN_LISTED_TILES:
        raise SystemExit(f"listing has only {len(listing)} tiles")
    rows = load_sources(Path(a.sources))
    bad = []
    for r in rows:
        got = listing.get(r["file_name"])
        if got is None:
            bad.append(f"{r['file_name']} no longer listed")
        elif got != (r["size_bytes"], r["listing_timestamp"]):
            bad.append(f"{r['file_name']} listed as {got}, pinned {(r['size_bytes'], r['listing_timestamp'])}")
        if meta.get(r["tile"]) != r["aktualitaet"]:
            bad.append(f"{r['tile']} Aktualitaet {meta.get(r['tile'])} != pinned {r['aktualitaet']}")
        if not (DATE_LO <= r["aktualitaet"] <= DATE_HI and r["aktualitaet"][:4] == r["year"]):
            bad.append(f"{r['tile']} pinned outside the selection window")
    if bad:
        raise SystemExit("pinned tiles changed upstream:\n  " + "\n  ".join(bad))
    chosen, sizes = select(listing, meta)
    fresh = [(r["year"], r["tile"]) for r in chosen]
    pinned = [(r["year"], r["tile"]) for r in rows]
    if fresh != pinned:
        print("WARNING: a fresh selection from today's listing/CSV differs from sources.tsv "
              f"(strata {sizes}); the pinned tiles are unchanged and are used")
    else:
        print(f"selection=ok strata={sizes}")


def cmd_check_tile(a):
    rows = {r["file_name"]: r for r in load_sources(Path(a.sources))}
    if a.name not in rows:
        raise SystemExit(f"{a.name} is not pinned")
    print(check_tile_file(rows[a.name], Path(a.file)))


def cmd_check_all(a):
    rows = load_sources(Path(a.sources))
    total = 0
    for r in rows:
        check_tile_file(r, Path(a.download_dir) / "laz" / r["file_name"])
        total += r["size_bytes"]
    print(f"check-all=ok tiles={len(rows)} bytes={total}")


def _synthetic_header(points=1000, pbr=(900, 100, 0, 0, 0), sysid=b"Geobasis NRW") -> bytes:
    hdr = bytearray(227)
    hdr[0:4] = b"LASF"
    hdr[24], hdr[25] = 1, 2
    hdr[26:26 + len(sysid)] = sysid
    sw = b"LAStools (c) rapidlasso GmbH"
    hdr[58:58 + len(sw)] = sw
    vlr_body = struct.pack("<HHBBHIIqqH", 2, 0, 3, 4, 3, 0, 50000, -1, -1, 2) + struct.pack("<HHHHHH", 6, 20, 2, 7, 8, 2)
    vlr = struct.pack("<H16sHH32s", 0, LASZIP_USER_ID, LASZIP_RECORD_ID, len(vlr_body), b"lz") + vlr_body
    struct.pack_into("<HHHIIBHI", hdr, 90, 200, 2023, 227, 227 + len(vlr), 1, 0x81, 28, points)
    struct.pack_into("<5I", hdr, 111, *pbr)
    struct.pack_into("<3d", hdr, 131, 0.01, 0.01, 0.01)
    struct.pack_into("<3d", hdr, 155, 0.0, 5000000.0, 0.0)
    struct.pack_into("<6d", hdr, 179, 300999.0, 300000.0, 5600999.0, 5600000.0, 100.0, 50.0)
    return bytes(hdr) + vlr


def cmd_self_test(_a):
    h = parse_las_header(_synthetic_header())
    assert header_problems(h) == [], header_problems(h)
    assert h["laszip"]["version"] == "3.4r3" and h["point_count"] == 1000
    assert header_problems(parse_las_header(_synthetic_header(pbr=(900, 100, 1, 0, 0))))
    assert not header_problems(parse_las_header(_synthetic_header(pbr=(800, 100, 50, 0, 0))))
    assert header_problems(parse_las_header(_synthetic_header(sysid=b"OTHER")))
    # selection rule on a synthetic listing / CSV
    tiles = []
    for i in range(40):
        for y, d in (("2021", "2021-03-02"), ("2022", "2022-02-12"), ("2023", "2023-02-08"),
                     ("2024", "2024-03-14"), ("2024", "2024-11-30"), ("2025", "2025-02-21")):
            tiles.append((f"3dm_32_{300 + i:03d}_{5600 + len(tiles):04d}_1_nw", d))
    xml = ['<opengeodata><datasets><dataset name="3dm_kacheln" title="x"><files>']
    for j, (t, _) in enumerate(tiles):
        size = 40_000_000 if j % 7 == 0 else 60_000_000
        xml.append(f'<file name="{t}.laz" size="{size}" timestamp="2024-01-01T00:00:00" />')
    xml.append("</files></dataset></datasets></opengeodata>")
    listing = parse_listing_text("\n".join(xml))
    meta = parse_meta_csv_text("head\nKachelname;Aktualitaet;x\n" + "\n".join(f"{t};{d};5020" for t, d in tiles))
    chosen, sizes = select(listing, meta)
    assert len(chosen) == K * len(YEARS)
    assert all(DATE_LO <= r["aktualitaet"] <= DATE_HI for r in chosen)
    assert all(r["aktualitaet"] != "2024-11-30" for r in chosen)
    assert all(SIZE_LO <= r["size_bytes"] < SIZE_HI for r in chosen)
    assert sizes["2024"] == sum(1 for j, (t, d) in enumerate(tiles) if d == "2024-03-14" and j % 7)
    # check_tile_file on a synthetic file (header + chunk-table offset + padding)
    with tempfile.TemporaryDirectory() as td:
        raw = _synthetic_header()
        body = bytearray(raw) + struct.pack("<q", len(raw) + 100) + bytes(200)
        p = Path(td) / "3dm_32_300_5600_1_nw.laz"
        p.write_bytes(body)
        row = {"tile": "3dm_32_300_5600_1_nw", "size_bytes": len(body), "point_count": 1000,
               "points_by_return": [900, 100, 0, 0, 0], "creation": "2023-200", "laszip_version": "3.4r3",
               "sha256": ""}
        digest = check_tile_file(row, p)
        assert digest == hashlib.sha256(body).hexdigest()
        row["sha256"] = "0" * 64
        try:
            check_tile_file(row, p)
            raise AssertionError("sha mismatch not detected")
        except SystemExit:
            pass
    print("self-test=ok")


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("select"); s.add_argument("--listing", required=True); s.add_argument("--meta", required=True)
    s = sub.add_parser("make-sources"); s.add_argument("--listing", required=True); s.add_argument("--meta", required=True)
    s.add_argument("--probe-dir", required=True); s.add_argument("--out", required=True)
    s = sub.add_parser("check-selection"); s.add_argument("--listing", required=True); s.add_argument("--meta", required=True)
    s.add_argument("--sources", required=True)
    s = sub.add_parser("check-tile"); s.add_argument("--sources", required=True); s.add_argument("--name", required=True)
    s.add_argument("--file", required=True)
    s = sub.add_parser("check-all"); s.add_argument("--sources", required=True); s.add_argument("--download-dir", required=True)
    sub.add_parser("self-test")
    a = ap.parse_args()
    {"select": cmd_select, "make-sources": cmd_make_sources, "check-selection": cmd_check_selection,
     "check-tile": cmd_check_tile, "check-all": cmd_check_all, "self-test": cmd_self_test}[a.cmd](a)


if __name__ == "__main__":
    main()
