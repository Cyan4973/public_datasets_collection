#!/usr/bin/env python3
"""NOAA/NESDIS STAR GOES-R ABI flood detection daily composites (ABI-Flood-DCOM
v1r1): pinned inventory, download planning, pure-stdlib GeoTIFF decode, build
and independent verify of the native uint8 WaterDetection rasters.

Subcommands:
  prefixes                       print the ListObjectsV2 day prefixes (discover.sh)
  inventory --listings D --out F build scripts/inventory.tsv from listing XMLs
  plan --downloads D --base-url-18 U --base-url-19 U --config F
                                 write a curl config for missing/invalid files
  check-downloads --downloads D  decode and validate every downloaded file
  build --downloads D --data-root R --manifest M
  verify --downloads D --data-root R --manifest M
  selftest                       synthetic TIFF round trip for both decoders
"""
import argparse
import collections
import hashlib
import html
import json
import os
import re
import struct
import sys
import tomllib

DATASET_ID = "noaa_goes_abi_flood_dcom_water_detection_u8"
SERIES_ID = "abi_flood_dcom_water_detection_u8"
HERE = os.path.dirname(os.path.abspath(__file__))
INVENTORY = os.path.join(HERE, "inventory.tsv")
# Pinned by discover.sh (sha256 over inventory.tsv bytes, sum of size_bytes).
INVENTORY_SHA256 = "f0a01920497fd63d57c5d9a8d090564d1ec843170ace8c39f1e6716243e3ba17"
INVENTORY_BYTES = 603701268

# 15th of every month for one full seasonal cycle.
DATES = [
    "20250915", "20251015", "20251115", "20251215",
    "20260115", "20260215", "20260315", "20260415",
    "20260515", "20260615", "20260715", "20260815",
]

# Fixed 0.01-degree lat/lon grids of the four STAR ABI flood AOIs.
AOIS = {
    "AOI001": dict(sat="g18", bucket="noaa-goes18", platform="G18", width=1900, height=2800,
                   lon_min=-125.0, lon_max=-106.0, lat_min=22.5, lat_max=50.5),
    "AOI002": dict(sat="g19", bucket="noaa-goes19", platform="G19", width=4100, height=3600,
                   lon_min=-106.0, lon_max=-65.0, lat_min=14.5, lat_max=50.5),
    "AOI003": dict(sat="g19", bucket="noaa-goes19", platform="G19", width=4350, height=1450,
                   lon_min=-92.5, lon_max=-49.0, lat_min=0.0, lat_max=14.5),
    "AOI004": dict(sat="g19", bucket="noaa-goes19", platform="G19", width=4700, height=5050,
                   lon_min=-81.5, lon_max=-34.5, lat_min=-50.5, lat_max=0.0),
}

CLASS_CODES = (1, 15, 16, 17, 20, 27, 30, 38, 50, 99)
RAMP = range(100, 201)
ALLOWED = frozenset(CLASS_CODES) | frozenset(RAMP)
FILL_CODE = 1
MODE_FRACTION_LIMIT = 0.80
MIN_DISTINCT_CODES = 8

TYPE_STR = "{1,15,16,17,20,27,30,38,50,99,100}"
TYPE_DESCRIPTION = ("1: no_valid_data; 15: Floodwater without fraction retrieval; 16: Bareland; "
                    "17: Vegetation; 20: Snow_ice; 27: River/lake ice; 30: Cloud; 38: Supar-snow/ice "
                    "water or mixed ice&water or melting ice; 50: Shadow; 99: NormalWater; "
                    "100-200: Water Fractions")

KEY_RE = re.compile(
    r"^ABI-Flood-Day-TIF/(\d{4})/(\d{2})/(\d{2})/"
    r"(ABI-Flood-DCOM-(AOI00[1-4])_v1r1_(g1[89])_s(\d{15})_e(\d{15})_c(\d{15})\.tif)$")
ANY_DCOM_RE = re.compile(r"ABI-Flood-DCOM-(AOI\d+)_(v\d+r\d+)_(g\d+)_")


def die(msg):
    print("FATAL: " + msg, file=sys.stderr)
    sys.exit(1)


# --------------------------------------------------------------------------
# Inventory
# --------------------------------------------------------------------------

def cmd_prefixes(_args):
    for date in DATES:
        for bucket in ("noaa-goes18", "noaa-goes19"):
            print(bucket, "ABI-Flood-Day-TIF/%s/%s/%s/" % (date[:4], date[4:6], date[6:]))


def cmd_inventory(args):
    rows = []
    for date in DATES:
        found = {}
        for bucket in ("noaa-goes18", "noaa-goes19"):
            path = os.path.join(args.listings, "%s_%s.xml" % (bucket, date))
            text = open(path, encoding="utf-8").read()
            if "<IsTruncated>false</IsTruncated>" not in text:
                die("listing %s truncated or malformed" % path)
            for m in re.finditer(r"<Contents>(.*?)</Contents>", text, re.S):
                c = m.group(1)
                key = re.search(r"<Key>(.*?)</Key>", c).group(1)
                etag = html.unescape(re.search(r"<ETag>(.*?)</ETag>", c).group(1)).strip('"')
                size = int(re.search(r"<Size>(\d+)</Size>", c).group(1))
                km = KEY_RE.match(key)
                if not km:
                    am = ANY_DCOM_RE.search(key)
                    print("ignored non-v1r1/non-DCOM key: %s (%s)" % (key, am.groups() if am else "?"))
                    continue
                y, mo, d, name, aoi, sat, s, e, cr = km.groups()
                if y + mo + d != date or s[:8] != date:
                    die("key date mismatch: %s" % key)
                spec = AOIS[aoi]
                if sat != spec["sat"] or bucket != spec["bucket"]:
                    die("unexpected satellite/bucket for %s: %s" % (aoi, key))
                if not re.fullmatch(r"[0-9a-f]{32}", etag):
                    die("non single-part ETag for %s: %s" % (key, etag))
                if aoi in found:
                    die("duplicate %s files on %s: %s / %s" % (aoi, date, found[aoi][3], key))
                found[aoi] = (date, aoi, bucket, key, size, etag)
        missing = sorted(set(AOIS) - set(found))
        if missing:
            die("missing AOIs on %s: %s" % (date, missing))
        rows.extend(found[a] for a in sorted(found))
    lines = ["date\taoi\tbucket\tkey\tsize_bytes\tmd5"]
    lines += ["%s\t%s\t%s\t%s\t%d\t%s" % r for r in rows]
    data = ("\n".join(lines) + "\n").encode()
    with open(args.out, "wb") as f:
        f.write(data)
    print("rows=%d bytes=%d sha256=%s" % (len(rows), sum(r[4] for r in rows), hashlib.sha256(data).hexdigest()))


def load_inventory():
    data = open(INVENTORY, "rb").read()
    digest = hashlib.sha256(data).hexdigest()
    if digest != INVENTORY_SHA256:
        die("inventory sha256 %s != pinned %s" % (digest, INVENTORY_SHA256))
    lines = data.decode().splitlines()
    if lines[0] != "date\taoi\tbucket\tkey\tsize_bytes\tmd5":
        die("inventory header mismatch")
    rows = []
    for line in lines[1:]:
        date, aoi, bucket, key, size, md5 = line.split("\t")
        km = KEY_RE.match(key)
        if not km or km.group(5) != aoi or AOIS[aoi]["bucket"] != bucket or date not in DATES:
            die("bad inventory row: " + line)
        rows.append(dict(date=date, aoi=aoi, bucket=bucket, key=key, name=km.group(4),
                         size=int(size), md5=md5))
    if len(rows) != len(DATES) * len(AOIS):
        die("inventory has %d rows, expected %d" % (len(rows), len(DATES) * len(AOIS)))
    if {(r["date"], r["aoi"]) for r in rows} != {(d, a) for d in DATES for a in AOIS}:
        die("inventory does not cover every (date, AOI) exactly once")
    if sum(r["size"] for r in rows) != INVENTORY_BYTES:
        die("inventory byte total mismatch")
    return rows


def local_path(downloads, row):
    return os.path.join(downloads, row["date"], row["name"])


def md5_file(path):
    h = hashlib.md5()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 22), b""):
            h.update(chunk)
    return h.hexdigest()


def read_valid(downloads, row):
    path = local_path(downloads, row)
    if not os.path.isfile(path):
        die("missing download " + path)
    data = open(path, "rb").read()
    if len(data) != row["size"]:
        die("size mismatch %s: %d != %d" % (path, len(data), row["size"]))
    if hashlib.md5(data).hexdigest() != row["md5"]:
        die("md5 mismatch " + path)
    return data


def cmd_plan(args):
    rows = load_inventory()
    base = {"noaa-goes18": args.base_url_18.rstrip("/"), "noaa-goes19": args.base_url_19.rstrip("/")}
    pending = []
    for row in rows:
        path = local_path(args.downloads, row)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        if os.path.isfile(path):
            size = os.path.getsize(path)
            if size == row["size"]:
                if md5_file(path) == row["md5"]:
                    continue
                print("md5 mismatch, refetching " + path)
                os.remove(path)
            elif size > row["size"]:
                print("oversized, refetching " + path)
                os.remove(path)
        pending.append(row)
    with open(args.config, "w") as f:
        for row in pending:
            f.write('url = "%s/%s"\n' % (base[row["bucket"]], row["key"]))
            f.write('output = "%s"\n' % local_path(args.downloads, row))
    print("planned=%d of %d" % (len(pending), len(rows)))


# --------------------------------------------------------------------------
# GDAL metadata (tag 42112) validation, shared by both decode paths
# --------------------------------------------------------------------------

def parse_gdal_metadata(xml):
    items = {}
    for m in re.finditer(r'<Item name="([^"]+)"([^>]*)>(.*?)</Item>', xml, re.S):
        name, attrs, value = m.groups()
        if "sample=" in attrs:
            name = "band1#" + name
        items[name] = html.unescape(html.unescape(value))
    return items


def check_metadata(xml, nodata, row):
    spec = AOIS[row["aoi"]]
    it = parse_gdal_metadata(xml)

    def need(key, want):
        got = it.get(key)
        if got != want:
            die("%s: metadata %s=%r, expected %r" % (row["name"], key, got, want))

    def need_float(key, want):
        try:
            got = float(it.get(key))
        except (TypeError, ValueError):
            die("%s: metadata %s missing" % (row["name"], key))
        if abs(got - want) > 1e-6:
            die("%s: metadata %s=%r, expected %r" % (row["name"], key, got, want))

    need("NC_GLOBAL#title", "ABI_Flood_Detection")
    need("NC_GLOBAL#summary", "ABI 1-km flood water fraction product")
    need("NC_GLOBAL#history", "ABI Flood Detection Version: v1r1")
    need("NC_GLOBAL#instrument", "ABI")
    need("NC_GLOBAL#platform", spec["platform"])
    need("NC_GLOBAL#production_environment", "prod")
    need("WaterDetection#long_name", "WaterDetection")
    need("WaterDetection#_FillValue", "1")
    need("WaterDetection#scale_factor", "1")
    need("WaterDetection#add_offset", "0")
    need("WaterDetection#units", "none")
    need("WaterDetection#Type", TYPE_STR)
    need("WaterDetection#TypeDescription", TYPE_DESCRIPTION)
    need("band1#NETCDF_VARNAME", "WaterDetection")
    need_float("NC_GLOBAL#geospatial_lat_min", spec["lat_min"])
    need_float("NC_GLOBAL#geospatial_lat_max", spec["lat_max"])
    need_float("NC_GLOBAL#geospatial_lon_min", spec["lon_min"])
    need_float("NC_GLOBAL#geospatial_lon_max", spec["lon_max"])
    need_float("NC_GLOBAL#geospatial_lat_resolution", 0.01)
    tcs = it.get("NC_GLOBAL#time_coverage_start", "")
    if tcs[:10].replace("-", "") != row["date"]:
        die("%s: time_coverage_start %r does not match date %s" % (row["name"], tcs, row["date"]))
    ident = it.get("NC_GLOBAL#id", "")
    stem = row["name"].split("_e")[0]
    if not ident.startswith(stem + "_e"):
        die("%s: NC_GLOBAL#id %r does not match file name" % (row["name"], ident))
    if nodata.rstrip("\x00").strip() != "1":
        die("%s: GDAL_NODATA %r != '1'" % (row["name"], nodata))
    out = {}
    for k in ("fillvalue_pixel_percent", "flood_pixel_count", "flood_pixel_percent",
              "Observingdate", "time_coverage_start", "time_coverage_end"):
        out[k] = it.get("NC_GLOBAL#" + k)
    return out


# --------------------------------------------------------------------------
# Decoder A (build): struct-based IFD reader, strips concatenated in order
# --------------------------------------------------------------------------

TYPE_SIZE = {1: 1, 2: 1, 3: 2, 4: 4, 6: 1, 7: 1, 8: 2, 9: 4, 11: 4, 12: 8, 16: 8}
TYPE_CHAR = {1: "B", 3: "H", 4: "I", 6: "b", 8: "h", 9: "i", 11: "f", 12: "d", 16: "Q"}


def decode_a(data):
    if data[:4] != b"II*\x00":
        raise ValueError("not a little-endian classic TIFF")
    (ifd,) = struct.unpack_from("<I", data, 4)
    if ifd < 8 or ifd + 2 > len(data):
        raise ValueError("IFD offset out of range")
    (n,) = struct.unpack_from("<H", data, ifd)
    tags = {}
    for i in range(n):
        tag, typ, cnt, val = struct.unpack_from("<HHI4s", data, ifd + 2 + 12 * i)
        if typ not in TYPE_SIZE:
            raise ValueError("unsupported TIFF type %d in tag %d" % (typ, tag))
        size = TYPE_SIZE[typ] * cnt
        if size <= 4:
            raw = val[:size]
        else:
            (off,) = struct.unpack("<I", val)
            if off + size > len(data):
                raise ValueError("tag %d data out of range" % tag)
            raw = data[off:off + size]
        if typ in (2, 7):
            tags[tag] = raw.decode("latin-1") if typ == 2 else raw
        else:
            tags[tag] = struct.unpack("<%d%s" % (cnt, TYPE_CHAR[typ]), raw)
    (nxt,) = struct.unpack_from("<I", data, ifd + 2 + 12 * n)
    if nxt != 0:
        raise ValueError("multi-image TIFF")

    def one(tag, default=None):
        v = tags.get(tag)
        if v is None:
            if default is None:
                raise ValueError("missing tag %d" % tag)
            return default
        if len(v) != 1:
            raise ValueError("tag %d is not scalar" % tag)
        return v[0]

    width, height = one(256), one(257)
    if one(258) != 8 or one(259) != 1 or one(277) != 1:
        raise ValueError("need BitsPerSample=8, Compression=1, SamplesPerPixel=1")
    if one(262) != 3:
        raise ValueError("need PhotometricInterpretation=3 (palette)")
    if one(284, 1) != 1 or one(339, 1) != 1:
        raise ValueError("need PlanarConfiguration=1, SampleFormat=1 (uint)")
    if 322 in tags or 324 in tags:
        raise ValueError("tiled TIFF not supported")
    rps = one(278)
    offsets, counts = tags[273], tags[279]
    nstrips = (height + rps - 1) // rps
    if len(offsets) != nstrips or len(counts) != nstrips:
        raise ValueError("strip count mismatch")
    parts = []
    for i, (off, cnt) in enumerate(zip(offsets, counts)):
        rows = min(rps, height - i * rps)
        if cnt != rows * width:
            raise ValueError("strip %d byte count %d != %d" % (i, cnt, rows * width))
        if off + cnt > len(data):
            raise ValueError("strip %d out of range" % i)
        parts.append(data[off:off + cnt])
    pixels = b"".join(parts)
    meta = dict(width=width, height=height, rows_per_strip=rps, strips=nstrips,
                pixel_scale=tags.get(33550), tiepoint=tags.get(33922),
                gdal_metadata=tags.get(42112, ""), nodata=tags.get(42113, ""))
    return pixels, meta


# --------------------------------------------------------------------------
# Decoder B (verify): memoryview/int.from_bytes IFD walk, single contiguous
# pixel block (strip layout must be gap-free and ordered)
# --------------------------------------------------------------------------

def _u(mv, off, n):
    return int.from_bytes(mv[off:off + n], "little")


def decode_b(data):
    mv = memoryview(data)
    if bytes(mv[0:2]) != b"II" or _u(mv, 2, 2) != 42:
        raise ValueError("bad TIFF header")
    ifd = _u(mv, 4, 4)
    count = _u(mv, ifd, 2)
    ent = {}
    for k in range(count):
        base = ifd + 2 + 12 * k
        tag, typ, cnt = _u(mv, base, 2), _u(mv, base + 2, 2), _u(mv, base + 4, 4)
        ent[tag] = (typ, cnt, base + 8)

    def ints(tag):
        typ, cnt, vpos = ent[tag]
        w = {3: 2, 4: 4}[typ]
        pos = vpos if w * cnt <= 4 else _u(mv, vpos, 4)
        return [_u(mv, pos + w * j, w) for j in range(cnt)]

    def ascii_(tag):
        if tag not in ent:
            return ""
        typ, cnt, vpos = ent[tag]
        pos = vpos if cnt <= 4 else _u(mv, vpos, 4)
        return bytes(mv[pos:pos + cnt]).decode("latin-1")

    def doubles(tag):
        if tag not in ent:
            return None
        typ, cnt, vpos = ent[tag]
        if typ != 12:
            raise ValueError("tag %d not double" % tag)
        pos = _u(mv, vpos, 4)
        return tuple(struct.unpack("<d", mv[pos + 8 * j:pos + 8 * j + 8])[0] for j in range(cnt))

    (w,), (h,) = ints(256), ints(257)
    checks = {258: 8, 259: 1, 262: 3, 277: 1}
    for tag, want in checks.items():
        if ints(tag) != [want]:
            raise ValueError("tag %d != %d" % (tag, want))
    for tag in (284, 339):
        if tag in ent and ints(tag) != [1]:
            raise ValueError("tag %d != 1" % tag)
    offs, cnts = ints(273), ints(279)
    if sum(cnts) != w * h:
        raise ValueError("strip bytes %d != %d" % (sum(cnts), w * h))
    pos = offs[0]
    for o, c in zip(offs, cnts):
        if o != pos:
            raise ValueError("strips not contiguous")
        pos += c
    if pos > len(data):
        raise ValueError("pixel block out of range")
    pixels = bytes(mv[offs[0]:offs[0] + w * h])
    meta = dict(width=w, height=h, pixel_scale=doubles(33550), tiepoint=doubles(33922),
                gdal_metadata=ascii_(42112), nodata=ascii_(42113), pixel_offset=offs[0])
    return pixels, meta


def check_geo(meta, row):
    spec = AOIS[row["aoi"]]
    if (meta["width"], meta["height"]) != (spec["width"], spec["height"]):
        die("%s: raster %dx%d, expected %dx%d" % (row["name"], meta["width"], meta["height"],
                                                   spec["width"], spec["height"]))
    ps, tp = meta["pixel_scale"], meta["tiepoint"]
    if not ps or abs(ps[0] - 0.01) > 1e-9 or abs(ps[1] - 0.01) > 1e-9:
        die("%s: pixel scale %r" % (row["name"], ps))
    if not tp or tp[:3] != (0.0, 0.0, 0.0) or abs(tp[3] - spec["lon_min"]) > 1e-9 \
            or abs(tp[4] - spec["lat_max"]) > 1e-9:
        die("%s: tiepoint %r" % (row["name"], tp))


# --------------------------------------------------------------------------
# Code-set policy
# --------------------------------------------------------------------------

DELETE_ALLOWED = bytes(sorted(ALLOWED))


def histogram_counter(pixels):
    return collections.Counter(pixels)


def histogram_count(pixels):
    # Independent histogram: per-code bytes.count over the documented set,
    # plus a translate() pass proving no other byte value occurs.
    leftover = pixels.translate(None, DELETE_ALLOWED)
    if leftover:
        bad = sorted(set(leftover))
        return None, bad
    hist = {}
    for code in sorted(ALLOWED):
        c = pixels.count(bytes([code]))
        if c:
            hist[code] = c
    return hist, []


def policy_stats(hist, n, name):
    bad = sorted(k for k in hist if k not in ALLOWED)
    if bad:
        die("%s: undocumented WaterDetection codes %s" % (name, bad[:20]))
    if sum(hist.values()) != n:
        die("%s: histogram total mismatch" % name)
    mode_code, mode_count = max(hist.items(), key=lambda kv: (kv[1], -kv[0]))
    stats = dict(
        fill_count=hist.get(FILL_CODE, 0),
        fill_fraction=round(hist.get(FILL_CODE, 0) / n, 6),
        mode_code=mode_code,
        mode_fraction=round(mode_count / n, 6),
        ramp_count=sum(c for k, c in hist.items() if 100 <= k <= 200),
        flood15_count=hist.get(15, 0),
        distinct_codes=len(hist),
        min=min(hist),
        max=max(hist),
    )
    if mode_count / n >= MODE_FRACTION_LIMIT:
        die("%s: code %d covers %.1f%% >= 80%% of pixels (degenerate)" % (name, mode_code, 100 * mode_count / n))
    if len(hist) < MIN_DISTINCT_CODES:
        die("%s: only %d distinct codes" % (name, len(hist)))
    return stats


# --------------------------------------------------------------------------
# Build / verify
# --------------------------------------------------------------------------

def sample_rel(row):
    return "samples/%s/%s/%s/%s_%s_%s_%s.bin" % (
        DATASET_ID, SERIES_ID, row["aoi"], SERIES_ID, row["aoi"], AOIS[row["aoi"]]["sat"], row["date"])


def manifest_series(path):
    with open(path, "rb") as f:
        man = tomllib.load(f)
    if man.get("dataset_id") != DATASET_ID:
        die("manifest dataset_id mismatch")
    series = [s for s in man.get("series", []) if s.get("id") == SERIES_ID]
    if len(series) != 1:
        die("manifest must declare series %s exactly once" % SERIES_ID)
    return series[0]


def decode_and_check(data, row, decoder):
    try:
        pixels, meta = decoder(data)
    except ValueError as exc:
        die("%s: %s" % (row["name"], exc))
    check_geo(meta, row)
    src_meta = check_metadata(meta["gdal_metadata"], meta["nodata"], row)
    return pixels, meta, src_meta


def cmd_check_downloads(args):
    rows = load_inventory()
    for row in rows:
        data = read_valid(args.downloads, row)
        pixels, meta, src = decode_and_check(data, row, decode_a)
        stats = policy_stats(histogram_counter(pixels), len(pixels), row["name"])
        print("ok %s %s %dx%d mode=%d:%.3f fill=%.4f ramp=%d" % (
            row["date"], row["aoi"], meta["width"], meta["height"], stats["mode_code"],
            stats["mode_fraction"], stats["fill_fraction"], stats["ramp_count"]))
    print("check-downloads ok files=%d" % len(rows))


def index_row(row, pixels, meta, stats, src):
    spec = AOIS[row["aoi"]]
    return dict(
        dataset_id=DATASET_ID, series_id=SERIES_ID, sample_path=sample_rel(row),
        numeric_kind="uint", bit_width=8, endianness="little", element_size_bytes=1,
        sample_size_bytes=len(pixels), value_count=len(pixels),
        aoi=row["aoi"], platform=spec["platform"], date=row["date"], source_key=row["key"],
        source_md5=row["md5"], width=meta["width"], height=meta["height"],
        sample_axes=["lat_row_north_to_south", "lon_col_west_to_east"],
        lon_min=spec["lon_min"], lat_max=spec["lat_max"], resolution_deg=0.01,
        sha256=hashlib.sha256(pixels).hexdigest(), **stats,
        source_fillvalue_pixel_percent=src["fillvalue_pixel_percent"],
        source_flood_pixel_percent=src["flood_pixel_percent"],
        time_coverage_start=src["time_coverage_start"], time_coverage_end=src["time_coverage_end"],
    )


def cmd_build(args):
    rows = load_inventory()
    series = manifest_series(args.manifest)
    root = args.data_root
    index_dir = os.path.join(root, "index", DATASET_ID)
    filt_dir = os.path.join(root, "filtered", DATASET_ID)
    os.makedirs(index_dir, exist_ok=True)
    os.makedirs(filt_dir, exist_ok=True)
    index_rows, agg = [], hashlib.sha256()
    total_hist = collections.Counter()
    for row in rows:
        data = read_valid(args.downloads, row)
        pixels, meta, src = decode_and_check(data, row, decode_a)
        hist = histogram_counter(pixels)
        stats = policy_stats(hist, len(pixels), row["name"])
        total_hist.update(hist)
        out = os.path.join(root, sample_rel(row))
        os.makedirs(os.path.dirname(out), exist_ok=True)
        tmp = out + ".tmp"
        with open(tmp, "wb") as f:
            f.write(pixels)
        os.replace(tmp, out)
        agg.update(pixels)
        ir = index_row(row, pixels, meta, stats, src)
        index_rows.append(ir)
        print("sample %s %s %dx%d mode=%d:%.3f fill=%.4f ramp=%d flood15=%d distinct=%d" % (
            row["date"], row["aoi"], meta["width"], meta["height"], stats["mode_code"],
            stats["mode_fraction"], stats["fill_fraction"], stats["ramp_count"],
            stats["flood15_count"], stats["distinct_codes"]))
    # Remove stale sample files from earlier layouts.
    keep = {os.path.normpath(os.path.join(root, r["sample_path"])) for r in index_rows}
    sdir = os.path.join(root, "samples", DATASET_ID)
    for dp, _dn, fns in os.walk(sdir):
        for fn in fns:
            p = os.path.normpath(os.path.join(dp, fn))
            if p not in keep:
                print("removing stale " + p)
                os.remove(p)
    with open(os.path.join(index_dir, "samples.jsonl"), "w") as f:
        for ir in index_rows:
            f.write(json.dumps(ir, sort_keys=True) + "\n")
    total = sum(r["sample_size_bytes"] for r in index_rows)
    sizes = sorted(r["value_count"] for r in index_rows)
    stats = dict(
        dataset_id=DATASET_ID, series_id=SERIES_ID, sample_count=len(index_rows),
        total_size_bytes=total, total_values=total, median_values=sizes[len(sizes) // 2],
        aggregate_sha256=agg.hexdigest(),
        code_histogram={str(k): v for k, v in sorted(total_hist.items())},
        ramp_fraction=round(sum(v for k, v in total_hist.items() if 100 <= k <= 200) / total, 6),
        fill_fraction=round(total_hist.get(FILL_CODE, 0) / total, 6),
        max_mode_fraction=max(r["mode_fraction"] for r in index_rows),
        dropped=[],
    )
    with open(os.path.join(filt_dir, "ingest_stats.json"), "w") as f:
        json.dump(stats, f, indent=1, sort_keys=True)
    print("realized samples=%d bytes=%d aggregate_sha256=%s ramp_fraction=%.5f fill_fraction=%.5f max_mode=%.4f" % (
        len(index_rows), total, stats["aggregate_sha256"], stats["ramp_fraction"],
        stats["fill_fraction"], stats["max_mode_fraction"]))
    if series["sample_count"] != len(index_rows) or series["total_size_bytes"] != total:
        die("manifest sample_count/total_size_bytes (%d/%d) != realized (%d/%d)" % (
            series["sample_count"], series["total_size_bytes"], len(index_rows), total))


def cmd_verify(args):
    rows = load_inventory()
    series = manifest_series(args.manifest)
    root = args.data_root
    idx_path = os.path.join(root, "index", DATASET_ID, "samples.jsonl")
    index = [json.loads(line) for line in open(idx_path)]
    by_path = {r["sample_path"]: r for r in index}
    if len(by_path) != len(index):
        die("duplicate sample paths in index")
    if len(index) != len(rows):
        die("index rows %d != inventory rows %d" % (len(index), len(rows)))
    agg = hashlib.sha256()
    total_hist = collections.Counter()
    total = 0
    for row in rows:
        data = read_valid(args.downloads, row)
        pixels, meta, src = decode_and_check(data, row, decode_b)
        hist, bad = histogram_count(pixels)
        if bad:
            die("%s: undocumented codes %s" % (row["name"], bad[:20]))
        stats = policy_stats(hist, len(pixels), row["name"])
        rel = sample_rel(row)
        ir = by_path.get(rel)
        if ir is None:
            die("index lacks " + rel)
        sample = open(os.path.join(root, rel), "rb").read()
        if sample != pixels:
            die("sample bytes differ from independent decode: " + rel)
        want = index_row(row, pixels, meta, stats, src)
        for k, v in want.items():
            if ir.get(k) != v:
                die("%s: index field %s=%r, expected %r" % (rel, k, ir.get(k), v))
        if ir["value_count"] != AOIS[row["aoi"]]["width"] * AOIS[row["aoi"]]["height"]:
            die("value_count mismatch " + rel)
        total_hist.update(hist)
        agg.update(pixels)
        total += len(pixels)
    # No stray sample files.
    sdir = os.path.join(root, "samples", DATASET_ID)
    on_disk = set()
    for dp, _dn, fns in os.walk(sdir):
        for fn in fns:
            on_disk.add(os.path.relpath(os.path.join(dp, fn), root))
    if on_disk != set(by_path):
        die("sample directory does not match index (%d files vs %d rows)" % (len(on_disk), len(by_path)))
    st = json.load(open(os.path.join(root, "filtered", DATASET_ID, "ingest_stats.json")))
    if st["aggregate_sha256"] != agg.hexdigest() or st["total_size_bytes"] != total \
            or st["sample_count"] != len(rows):
        die("ingest_stats.json disagrees with verify")
    if st["code_histogram"] != {str(k): v for k, v in sorted(total_hist.items())}:
        die("ingest_stats code histogram mismatch")
    ramp = sum(v for k, v in total_hist.items() if 100 <= k <= 200)
    if ramp == 0:
        die("no water-fraction (100-200) pixels in the whole collection")
    if series["sample_count"] != len(rows) or series["total_size_bytes"] != total:
        die("manifest totals mismatch")
    print("verify ok samples=%d bytes=%d aggregate_sha256=%s ramp_fraction=%.5f codes=%d" % (
        len(rows), total, agg.hexdigest(), ramp / total, len(total_hist)))


# --------------------------------------------------------------------------
# Synthetic self-test
# --------------------------------------------------------------------------

def make_tiff(width, height, rps, pixels, reverse_strips=False, compression=1, bits=8, meta_xml=""):
    nstrips = (height + rps - 1) // rps
    strips = [pixels[i * rps * width:min(height, (i + 1) * rps) * width] for i in range(nstrips)]
    body = bytearray(b"II*\x00\x00\x00\x00\x00")
    offsets = [0] * nstrips
    order = list(range(nstrips))[::-1] if reverse_strips else list(range(nstrips))
    for i in order:
        offsets[i] = len(body)
        body += strips[i]
    extra = []  # (tag, type, count, payload bytes)

    def add(tag, typ, values):
        if typ == 2:
            raw = values.encode("latin-1") + b"\x00"
            cnt = len(raw)
        else:
            raw = struct.pack("<%d%s" % (len(values), TYPE_CHAR[typ]), *values)
            cnt = len(values)
        extra.append((tag, typ, cnt, raw))

    add(256, 3, [width]); add(257, 3, [height]); add(258, 3, [bits]); add(259, 3, [compression])
    add(262, 3, [3]); add(273, 4, offsets); add(277, 3, [1]); add(278, 3, [rps])
    add(279, 3 if width * rps < 65536 else 4, [len(s) for s in strips]); add(284, 3, [1])
    add(320, 3, [0] * 768); add(339, 3, [1])
    add(33550, 12, [0.01, 0.01, 0.0]); add(33922, 12, [0.0, 0.0, 0.0, -125.0, 50.5, 0.0])
    add(42112, 2, meta_xml); add(42113, 2, "1")
    extra.sort()
    # Place out-of-line payloads, then the IFD at the end of the file.
    entries = []
    for tag, typ, cnt, raw in extra:
        if len(raw) <= 4:
            entries.append(struct.pack("<HHI", tag, typ, cnt) + raw.ljust(4, b"\x00"))
        else:
            if len(body) % 2:
                body += b"\x00"
            off = len(body)
            body += raw
            entries.append(struct.pack("<HHII", tag, typ, cnt, off))
    if len(body) % 2:
        body += b"\x00"
    ifd = len(body)
    body += struct.pack("<H", len(entries)) + b"".join(entries) + struct.pack("<I", 0)
    struct.pack_into("<I", body, 4, ifd)
    return bytes(body)


def cmd_selftest(_args):
    import random
    rnd = random.Random(1234)
    codes = sorted(ALLOWED)
    w, h, rps = 37, 23, 4  # last strip partial (3 rows)
    pix = bytes(rnd.choice(codes) for _ in range(w * h))
    xml = '<GDALMetadata>\n  <Item name="NC_GLOBAL#title">ABI_Flood_Detection</Item>\n</GDALMetadata>\n'
    t = make_tiff(w, h, rps, pix, meta_xml=xml)
    pa, ma = decode_a(t)
    pb, mb = decode_b(t)
    assert pa == pix and pb == pix, "decoders disagree with synthetic pixels"
    assert (ma["width"], ma["height"]) == (w, h) == (mb["width"], mb["height"])
    assert ma["tiepoint"] == mb["tiepoint"] == (0.0, 0.0, 0.0, -125.0, 50.5, 0.0)
    assert ma["gdal_metadata"].rstrip("\x00") == xml and mb["gdal_metadata"].rstrip("\x00") == xml
    assert ma["nodata"].rstrip("\x00") == "1" == mb["nodata"].rstrip("\x00")
    assert parse_gdal_metadata(xml)["NC_GLOBAL#title"] == "ABI_Flood_Detection"
    # One row per strip, like AOI002-004.
    t1 = make_tiff(w, h, 1, pix)
    assert decode_a(t1)[0] == pix == decode_b(t1)[0]
    # Out-of-order strips: decoder A follows offsets, decoder B refuses.
    tr = make_tiff(w, h, rps, pix, reverse_strips=True)
    assert decode_a(tr)[0] == pix
    try:
        decode_b(tr)
        raise AssertionError("decoder B accepted non-contiguous strips")
    except ValueError:
        pass
    for kw in (dict(compression=5), dict(bits=16)):
        bad = make_tiff(w, h, rps, pix, **kw)
        for dec in (decode_a, decode_b):
            try:
                dec(bad)
                raise AssertionError("accepted %r" % kw)
            except ValueError:
                pass
    # Histogram paths agree; undocumented codes are caught.
    hc, badc = histogram_count(pix)
    assert not badc and hc == dict(histogram_counter(pix))
    _, badc = histogram_count(pix + bytes([2, 201]))
    assert badc == [2, 201]
    # TypeDescription unescaping as found in the real files (double-escaped &).
    real = '<Item name="WaterDetection#TypeDescription">a ice&amp;amp;water b</Item>'
    assert parse_gdal_metadata(real)["WaterDetection#TypeDescription"] == "a ice&water b"
    print("selftest ok")


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("prefixes")
    p = sub.add_parser("inventory"); p.add_argument("--listings", required=True); p.add_argument("--out", required=True)
    p = sub.add_parser("plan"); p.add_argument("--downloads", required=True)
    p.add_argument("--base-url-18", required=True); p.add_argument("--base-url-19", required=True)
    p.add_argument("--config", required=True)
    p = sub.add_parser("check-downloads"); p.add_argument("--downloads", required=True)
    for name in ("build", "verify"):
        p = sub.add_parser(name)
        p.add_argument("--downloads", required=True)
        p.add_argument("--data-root", required=True)
        p.add_argument("--manifest", required=True)
    sub.add_parser("selftest")
    args = ap.parse_args()
    {"prefixes": cmd_prefixes, "inventory": cmd_inventory, "plan": cmd_plan,
     "check-downloads": cmd_check_downloads, "build": cmd_build, "verify": cmd_verify,
     "selftest": cmd_selftest}[args.cmd](args)


if __name__ == "__main__":
    main()
