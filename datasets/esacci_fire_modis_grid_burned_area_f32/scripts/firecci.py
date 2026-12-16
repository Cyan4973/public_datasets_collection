#!/usr/bin/env python3
"""ESA Fire_cci MODIS v5.1 grid burned_area recipe helper (pure stdlib).

Subcommands
  inventory      (author) build scripts/inventory.tsv from CEDA JSON listings + 32 KiB heads
  plan-heads     (download) write a curl config for missing/invalid 32 KiB heads
  check-heads    (download) validate every head against the pinned inventory
  plan-ranges    (download) print "url start end part_path" lines for missing burned_area ranges
  finalize       (download) validate downloaded burned_area ranges, promote .part -> .be
  build          decode ranges, write little-endian float32 samples + index
  verify         independent re-derivation and checks of samples, index and manifest

Selection rule (pinned): all 12 months of the ten even years 2002, 2004, ..., 2020
(120 monthly files).  Only the burned_area variable is fetched (HTTP range).
"""

import argparse
import array
import hashlib
import json
import math
import os
import re
import struct
import sys
import tomllib

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import nc3  # noqa: E402

DATASET_ID = "esacci_fire_modis_grid_burned_area_f32"
SERIES_ID = "firecci51_monthly_burned_area_f32"
YEARS = list(range(2002, 2021, 2))
MONTHS = list(range(1, 13))
NLAT, NLON = 720, 1440
NVAL = NLAT * NLON
VSIZE = NVAL * 4
HEAD_BYTES = 32768
EXPECTED_FILE_SIZES = {95419576, 95419592, 95419596}
VAR = "burned_area"
FORBIDDEN_ATTS = ("_FillValue", "missing_value", "scale_factor", "add_offset", "valid_min", "valid_max", "valid_range")
MIN_NONZERO = 1000
MIN_DISTINCT_NONZERO = 100
# Largest possible 0.25-degree cell area is ~7.73e8 m2 (equator); burned area cannot exceed it.
MAX_CELL_AREA_M2 = 7.8e8
# SHA-256 of scripts/inventory.tsv (resolved by discover.sh at authoring; the
# ba_sha256 column was filled from the first verified full download in the
# build phase, 2026-12-16, and is now mandatory for every month).
INVENTORY_SHA256 = "62d004e26320df40724f2142c60da18d30858536ecbe4af65e9abf65cea7d5b5"
INVENTORY_COLUMNS = ["yyyymm", "name", "size_bytes", "md5", "head_sha256", "ba_begin", "ba_vsize", "ba_sha256"]
HERE = os.path.dirname(os.path.abspath(__file__))
INVENTORY_PATH = os.path.join(HERE, "inventory.tsv")


QUIET = False  # set by the self-test, whose expected failures would clutter logs


def die(msg):
    if not QUIET:
        print("FATAL: " + msg, file=sys.stderr)
    sys.exit(1)


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def selected_months():
    return ["%04d%02d" % (y, m) for y in YEARS for m in MONTHS]


def file_name(yyyymm):
    return "%s01-ESACCI-L4_FIRE-BA-MODIS-fv5.1.nc" % yyyymm


def load_inventory(check_pin=True):
    if check_pin:
        got = sha256_file(INVENTORY_PATH)
        if got != INVENTORY_SHA256:
            die("inventory.tsv sha256 %s != pinned %s" % (got, INVENTORY_SHA256))
    rows = []
    with open(INVENTORY_PATH, encoding="utf-8") as f:
        header = f.readline().rstrip("\n").split("\t")
        if header != INVENTORY_COLUMNS:
            die("inventory header mismatch: %r" % header)
        for line in f:
            parts = line.rstrip("\n").split("\t")
            if len(parts) != len(INVENTORY_COLUMNS):
                die("bad inventory line: %r" % line)
            r = dict(zip(INVENTORY_COLUMNS, parts))
            for k in ("size_bytes", "ba_begin", "ba_vsize"):
                r[k] = int(r[k])
            rows.append(r)
    if [r["yyyymm"] for r in rows] != selected_months():
        die("inventory months do not match the pinned selection rule")
    for r in rows:
        if r["name"] != file_name(r["yyyymm"]):
            die("inventory name mismatch for %s" % r["yyyymm"])
        if r["size_bytes"] not in EXPECTED_FILE_SIZES or r["ba_vsize"] != VSIZE:
            die("inventory size/vsize unexpected for %s" % r["yyyymm"])
        if r["ba_begin"] + VSIZE > r["size_bytes"]:
            die("inventory burned_area range past EOF for %s" % r["yyyymm"])
        if check_pin and not re.fullmatch(r"[0-9a-f]{64}", r["ba_sha256"]):
            die("inventory ba_sha256 not pinned for %s: %r" % (r["yyyymm"], r["ba_sha256"]))
    return rows


def url_for(base_url, yyyymm):
    return "%s/%s/%s" % (base_url.rstrip("/"), yyyymm[:4], file_name(yyyymm))


# ---------------------------------------------------------------- header checks

def _char_att(atts, name):
    if name not in atts or atts[name][0] != "char":
        die("missing char attribute %s" % name)
    return atts[name][1]


def check_header(head, yyyymm, expected_size=None):
    """Parse and validate a head buffer; return (header, ba_var)."""
    try:
        h = nc3.parse_header(head)
    except nc3.NC3Error as e:
        die("%s: netCDF-3 header parse failed: %s" % (yyyymm, e))
    if h["version"] != 1:
        die("%s: expected CDF-1 classic format" % yyyymm)
    if h["numrecs"] != 1:
        die("%s: expected numrecs 1, got %d" % (yyyymm, h["numrecs"]))
    dims = dict(h["dims"])
    if dims.get("lat") != NLAT or dims.get("lon") != NLON or dims.get("time") != 0:
        die("%s: unexpected dimensions %r" % (yyyymm, h["dims"]))
    g = h["gatts"]
    if _char_att(g, "id") != file_name(yyyymm):
        die("%s: global id mismatch" % yyyymm)
    if _char_att(g, "product_version") != "v5.1":
        die("%s: product_version mismatch" % yyyymm)
    if _char_att(g, "time_coverage_start") != "%s01T000000Z" % yyyymm:
        die("%s: time_coverage_start mismatch" % yyyymm)
    if _char_att(g, "spatial_resolution") != "0.25 degrees":
        die("%s: spatial_resolution mismatch" % yyyymm)
    if _char_att(g, "sensor") != "MODIS" or _char_att(g, "platform") != "Terra":
        die("%s: sensor/platform mismatch" % yyyymm)
    if "free and open access" not in _char_att(g, "license"):
        die("%s: license attribute changed" % yyyymm)
    v = nc3.find_var(h, VAR)
    if v["dims"] != ["time", "lat", "lon"] or v["type"] != "float":
        die("%s: burned_area dims/type %r %s" % (yyyymm, v["dims"], v["type"]))
    if v["vsize"] != VSIZE:
        die("%s: burned_area vsize %d != %d" % (yyyymm, v["vsize"], VSIZE))
    if _char_att(v["atts"], "units") != "m2" or _char_att(v["atts"], "standard_name") != "burned_area":
        die("%s: burned_area units/standard_name mismatch" % yyyymm)
    for a in FORBIDDEN_ATTS:
        if a in v["atts"]:
            die("%s: burned_area declares %s; recipe assumes no fill/packing" % (yyyymm, a))
    if v["begin"] < h["header_end"]:
        die("%s: burned_area begin inside header" % yyyymm)
    # The record section: every record variable shares numrecs=1, so the
    # burned_area slab is the contiguous byte range [begin, begin+vsize).
    if expected_size is not None:
        last = max(x["begin"] + x["vsize"] for x in h["vars"])
        if last != expected_size:
            die("%s: header implies file size %d, expected %d" % (yyyymm, last, expected_size))
    return h, v


def check_axes(head, h, yyyymm):
    """lat must be 89.875 - 0.25*i and lon -179.875 + 0.25*j (big-endian float32)."""
    for name, n, start, step in (("lat", NLAT, 89.875, -0.25), ("lon", NLON, -179.875, 0.25)):
        v = nc3.find_var(h, name)
        if v["type"] != "float" or v["shape"] != [n] or v["begin"] + 4 * n > len(head):
            die("%s: %s axis not in head" % (yyyymm, name))
        vals = struct.unpack_from(">%df" % n, head, v["begin"])
        for i, x in enumerate(vals):
            if x != start + step * i:
                die("%s: %s[%d]=%r != %r" % (yyyymm, name, i, x, start + step * i))


# ---------------------------------------------------------------- author: inventory

def cmd_inventory(a):
    rows = []
    listings = {}
    for yyyymm in selected_months():
        y = yyyymm[:4]
        if y not in listings:
            with open(os.path.join(a.listing_dir, "y%s.json" % y), encoding="utf-8") as f:
                listings[y] = {it["name"]: it for it in json.load(f)["items"] if it["type"] == "file"}
            if len(listings[y]) != 12:
                die("year %s listing has %d files" % (y, len(listings[y])))
        it = listings[y].get(file_name(yyyymm))
        if it is None:
            die("listing lacks %s" % file_name(yyyymm))
        head_path = os.path.join(a.heads_dir, "%s.head" % yyyymm)
        with open(head_path, "rb") as f:
            head = f.read()
        if len(head) != HEAD_BYTES:
            die("%s head size %d" % (yyyymm, len(head)))
        h, v = check_header(head, yyyymm, int(it["size"]))
        check_axes(head, h, yyyymm)
        rows.append([yyyymm, file_name(yyyymm), str(it["size"]), it["md5"],
                     hashlib.sha256(head).hexdigest(), str(v["begin"]), str(v["vsize"]),
                     a.ba_sha256.get(yyyymm, "PENDING") if hasattr(a, "ba_sha256") else "PENDING"])
    with open(a.out, "w", encoding="utf-8") as f:
        f.write("\t".join(INVENTORY_COLUMNS) + "\n")
        for r in rows:
            f.write("\t".join(r) + "\n")
    print("wrote %d rows to %s sha256=%s" % (len(rows), a.out, sha256_file(a.out)))


# ---------------------------------------------------------------- download helpers

def head_path(downloads, yyyymm):
    return os.path.join(downloads, "heads", "%s.head" % yyyymm)


def range_path(downloads, yyyymm):
    return os.path.join(downloads, "burned_area_be", "%s.burned_area.be.f32" % yyyymm)


def head_ok(downloads, r):
    p = head_path(downloads, r["yyyymm"])
    if not os.path.exists(p) or os.path.getsize(p) != HEAD_BYTES:
        return False
    return sha256_file(p) == r["head_sha256"]


def cmd_plan_heads(a):
    rows = load_inventory()
    os.makedirs(os.path.join(a.downloads, "heads"), exist_ok=True)
    with open(a.out, "w", encoding="utf-8") as f:
        for r in rows:
            if head_ok(a.downloads, r):
                continue
            f.write("%s %s\n" % (url_for(a.base_url, r["yyyymm"]), head_path(a.downloads, r["yyyymm"])))


def cmd_check_heads(a):
    rows = load_inventory()
    bad = 0
    for r in rows:
        p = head_path(a.downloads, r["yyyymm"])
        part = p + ".part"
        if os.path.exists(part):
            # Validate the Content-Range total (pins the full file size) then promote.
            hdr = open(p + ".hdr", encoding="latin-1").read() if os.path.exists(p + ".hdr") else ""
            m = re.findall(r"(?im)^content-range:\s*bytes\s+0-%d/(\d+)\s*$" % (HEAD_BYTES - 1), hdr)
            if not m or int(m[-1]) != r["size_bytes"]:
                print("%s: Content-Range total %r != pinned %d" % (r["yyyymm"], m, r["size_bytes"]), file=sys.stderr)
                os.remove(part)
                bad += 1
                continue
            os.replace(part, p)
        if not head_ok(a.downloads, r):
            print("%s: head missing or sha256 mismatch" % r["yyyymm"], file=sys.stderr)
            if os.path.exists(p):
                os.remove(p)
            bad += 1
            continue
        head = open(p, "rb").read()
        h, v = check_header(head, r["yyyymm"], r["size_bytes"])
        check_axes(head, h, r["yyyymm"])
        if v["begin"] != r["ba_begin"] or v["vsize"] != r["ba_vsize"]:
            die("%s: burned_area begin/vsize %d/%d != pinned %d/%d"
                % (r["yyyymm"], v["begin"], v["vsize"], r["ba_begin"], r["ba_vsize"]))
    if bad:
        die("%d heads invalid" % bad)
    print("all %d heads valid" % len(rows))


def cmd_plan_ranges(a):
    rows = load_inventory()
    os.makedirs(os.path.join(a.downloads, "burned_area_be"), exist_ok=True)
    with open(a.out, "w", encoding="utf-8") as f:
        for r in rows:
            p = range_path(a.downloads, r["yyyymm"])
            if os.path.exists(p) and os.path.getsize(p) == VSIZE:
                continue
            part = p + ".part"
            have = os.path.getsize(part) if os.path.exists(part) else 0
            if have > VSIZE:
                os.remove(part)
                have = 0
            if have == VSIZE:
                continue
            f.write("%s %d %d %s\n" % (url_for(a.base_url, r["yyyymm"]), r["ba_begin"] + have,
                                         r["ba_begin"] + VSIZE - 1, part))


def decode_be(raw):
    """Big-endian float32 bytes -> array('f') of native values."""
    vals = array.array("f")
    vals.frombytes(raw)
    if sys.byteorder == "little":
        vals.byteswap()
    return vals


def value_stats(vals, label):
    nonzero = 0
    vmin = math.inf
    vmax = 0.0
    distinct = set()
    for x in vals:
        if x != 0.0:
            if not (x > 0.0) or x > MAX_CELL_AREA_M2:  # NaN, negative, inf or impossible
                die("%s: invalid burned_area value %r" % (label, x))
            nonzero += 1
            if x < vmin:
                vmin = x
            if x > vmax:
                vmax = x
            if len(distinct) <= MIN_DISTINCT_NONZERO:
                distinct.add(x)
    if nonzero < MIN_NONZERO:
        die("%s: only %d non-zero cells" % (label, nonzero))
    if len(distinct) <= MIN_DISTINCT_NONZERO:
        die("%s: only %d distinct non-zero values" % (label, len(distinct)))
    return nonzero, vmin, vmax


def cmd_finalize(a):
    rows = load_inventory()
    bad = 0
    observed = []
    for r in rows:
        p = range_path(a.downloads, r["yyyymm"])
        part = p + ".part"
        if not os.path.exists(p):
            if not os.path.exists(part) or os.path.getsize(part) != VSIZE:
                print("%s: burned_area range incomplete" % r["yyyymm"], file=sys.stderr)
                bad += 1
                continue
            src = part
        else:
            src = p
        if os.path.getsize(src) != VSIZE:
            os.remove(src)
            bad += 1
            continue
        digest = sha256_file(src)
        if r["ba_sha256"] != "PENDING" and digest != r["ba_sha256"]:
            print("%s: burned_area sha256 %s != pinned %s" % (r["yyyymm"], digest, r["ba_sha256"]), file=sys.stderr)
            os.remove(src)
            bad += 1
            continue
        with open(src, "rb") as f:
            vals = decode_be(f.read())
        value_stats(vals, r["yyyymm"])
        if src == part:
            os.replace(part, p)
        observed.append((r["yyyymm"], digest, r["ba_sha256"] != "PENDING"))
    if bad:
        die("%d burned_area ranges invalid or incomplete" % bad)
    with open(os.path.join(a.downloads, "burned_area_sha256.tsv"), "w", encoding="utf-8") as f:
        f.write("yyyymm\tsha256\tpinned\n")
        for ym, d, pinned in observed:
            f.write("%s\t%s\t%s\n" % (ym, d, "yes" if pinned else "no"))
    npinned = sum(1 for o in observed if o[2])
    print("all %d burned_area ranges valid (%d sha256-pinned, %d checked semantically only)"
          % (len(observed), npinned, len(observed) - npinned))


# ---------------------------------------------------------------- build

def load_manifest(path):
    with open(path, "rb") as f:
        m = tomllib.load(f)
    s = [x for x in m["series"] if x["id"] == SERIES_ID]
    if len(s) != 1:
        die("manifest lacks series %s" % SERIES_ID)
    return m, s[0]


def sample_rel(yyyymm):
    return "samples/%s/%s/%s.burned_area.f32" % (DATASET_ID, SERIES_ID, yyyymm)


def cmd_build(a):
    rows = load_inventory()
    out_dir = os.path.join(a.data_root, "samples", DATASET_ID, SERIES_ID)
    idx_dir = os.path.join(a.data_root, "index", DATASET_ID)
    filt_dir = os.path.join(a.data_root, "filtered", DATASET_ID)
    for d in (out_dir, idx_dir, filt_dir):
        os.makedirs(d, exist_ok=True)
    for name in os.listdir(out_dir):
        os.remove(os.path.join(out_dir, name))
    index = []
    tot_vals = tot_nz = 0
    for r in rows:
        ym = r["yyyymm"]
        head = open(head_path(a.downloads, ym), "rb").read()
        if hashlib.sha256(head).hexdigest() != r["head_sha256"]:
            die("%s: head sha256 mismatch" % ym)
        h, v = check_header(head, ym, r["size_bytes"])
        check_axes(head, h, ym)
        if v["begin"] != r["ba_begin"]:
            die("%s: burned_area begin moved" % ym)
        raw = open(range_path(a.downloads, ym), "rb").read()
        if len(raw) != VSIZE:
            die("%s: range size %d" % (ym, len(raw)))
        if r["ba_sha256"] != "PENDING" and hashlib.sha256(raw).hexdigest() != r["ba_sha256"]:
            die("%s: burned_area sha256 mismatch" % ym)
        vals = decode_be(raw)
        nz, vmin, vmax = value_stats(vals, ym)
        if sys.byteorder != "little":
            vals.byteswap()
        out = vals.tobytes()
        rel = sample_rel(ym)
        with open(os.path.join(a.data_root, rel), "wb") as f:
            f.write(out)
        index.append({
            "dataset_id": DATASET_ID, "series_id": SERIES_ID, "sample_path": rel,
            "numeric_kind": "float", "bit_width": 32, "float_format": "ieee754",
            "endianness": "little", "element_size_bytes": 4,
            "sample_size_bytes": len(out), "value_count": NVAL,
            "yyyymm": ym, "source_file": r["name"], "source_byte_range": [r["ba_begin"], r["ba_begin"] + VSIZE - 1],
            "nonzero_count": nz, "zero_fraction": round(1 - nz / NVAL, 6),
            "min_nonzero": vmin, "max": vmax,
            "sha256": hashlib.sha256(out).hexdigest(),
        })
        tot_vals += NVAL
        tot_nz += nz
        print("%s nonzero=%d zero_frac=%.4f min_nz=%.0f max=%.0f" % (ym, nz, 1 - nz / NVAL, vmin, vmax))
    with open(os.path.join(idx_dir, "samples.jsonl"), "w", encoding="utf-8") as f:
        for row in index:
            f.write(json.dumps(row, sort_keys=True) + "\n")
    nzs = sorted(x["nonzero_count"] for x in index)
    stats = {"samples": len(index), "values": tot_vals, "bytes": tot_vals * 4, "nonzero": tot_nz,
             "zero_fraction": tot_nz and round(1 - tot_nz / tot_vals, 6),
             "nonzero_per_sample_min": nzs[0], "nonzero_per_sample_median": nzs[len(nzs) // 2],
             "nonzero_per_sample_max": nzs[-1]}
    with open(os.path.join(filt_dir, "build_stats.json"), "w", encoding="utf-8") as f:
        json.dump(stats, f, indent=1, sort_keys=True)
    print("build stats: " + json.dumps(stats, sort_keys=True))
    _, s = load_manifest(a.manifest)
    if s["sample_count"] != len(index) or s["total_size_bytes"] != tot_vals * 4:
        die("manifest sample_count/total_size_bytes (%s/%s) != realized (%d/%d)"
            % (s["sample_count"], s["total_size_bytes"], len(index), tot_vals * 4))


# ---------------------------------------------------------------- verify (independent path)

def raw_scan_burned_area(head, label):
    """Independent of nc3: locate the burned_area variable descriptor by its
    raw name record (length-prefixed, padded, followed by ndims=3) and walk
    its attribute list.  Returns (attribute names, nc_type, vsize, begin)."""
    if head[:4] != b"CDF\x01":
        die("%s: bad magic" % label)
    key = struct.pack(">I", len(VAR)) + VAR.encode() + b"\x00" * ((-len(VAR)) % 4) + struct.pack(">I", 3)
    pos = head.find(key)
    if pos < 0 or head.find(key, pos + 1) >= 0:
        die("%s: burned_area descriptor not uniquely found" % label)
    p = pos + len(key) + 12  # three dimids
    tag, natt = struct.unpack_from(">II", head, p)
    if tag != 0x0C:
        die("%s: burned_area attribute tag" % label)
    p += 8
    sizes = {1: 1, 2: 1, 3: 2, 4: 4, 5: 4, 6: 8}
    att_names = []
    for _ in range(natt):
        (nlen,) = struct.unpack_from(">I", head, p)
        att_names.append(head[p + 4:p + 4 + nlen].decode())
        p += 4 + nlen + ((-nlen) % 4)
        t, ne = struct.unpack_from(">II", head, p)
        p += 8 + ne * sizes[t] + ((-(ne * sizes[t])) % 4)
    nc_type, vsize, begin = struct.unpack_from(">III", head, p)
    return att_names, nc_type, vsize, begin


def cmd_verify(a):
    rows = load_inventory()
    _, s = load_manifest(a.manifest)
    idx_path = os.path.join(a.data_root, "index", DATASET_ID, "samples.jsonl")
    with open(idx_path, encoding="utf-8") as f:
        index = [json.loads(line) for line in f if line.strip()]
    if len(index) != len(rows):
        die("index has %d rows, inventory %d" % (len(index), len(rows)))
    out_dir = os.path.join(a.data_root, "samples", DATASET_ID, SERIES_ID)
    expected_files = {os.path.basename(sample_rel(r["yyyymm"])) for r in rows}
    if set(os.listdir(out_dir)) != expected_files:
        die("sample directory contents differ from the inventory")
    unpack_be = struct.Struct(">%df" % NVAL).unpack
    pack_le = struct.Struct("<%df" % NVAL).pack
    tot_bytes = 0
    digests = set()
    for r, row in zip(rows, index):
        ym = r["yyyymm"]
        rel = sample_rel(ym)
        want = {"dataset_id": DATASET_ID, "series_id": SERIES_ID, "sample_path": rel, "numeric_kind": "float",
                "bit_width": 32, "float_format": "ieee754", "endianness": "little", "element_size_bytes": 4,
                "sample_size_bytes": VSIZE, "value_count": NVAL, "yyyymm": ym}
        for k, v in want.items():
            if row.get(k) != v:
                die("%s: index field %s=%r, expected %r" % (ym, k, row.get(k), v))
        head = open(head_path(a.downloads, ym), "rb").read()
        if hashlib.sha256(head).hexdigest() != r["head_sha256"]:
            die("%s: head sha256 mismatch" % ym)
        att_names, nc_type, vsize, begin = raw_scan_burned_area(head, ym)
        if set(att_names) & set(FORBIDDEN_ATTS):
            die("%s: fill/packing attribute present: %r" % (ym, att_names))
        if (nc_type, vsize, begin) != (5, VSIZE, r["ba_begin"]):
            die("%s: descriptor (%d,%d,%d) != pinned" % (ym, nc_type, vsize, begin))
        raw = open(range_path(a.downloads, ym), "rb").read()
        if len(raw) != VSIZE:
            die("%s: source range size" % ym)
        if r["ba_sha256"] != "PENDING" and hashlib.sha256(raw).hexdigest() != r["ba_sha256"]:
            die("%s: burned_area sha256 mismatch" % ym)
        vals = unpack_be(raw)
        expect = pack_le(*vals)
        got = open(os.path.join(a.data_root, rel), "rb").read()
        if got != expect:
            die("%s: sample bytes differ from independent decode" % ym)
        # Missing-value policy: no fill exists; zeros kept; NaN/inf/negative fatal.
        # Classify by bit pattern on the stored little-endian words.
        words = struct.unpack("<%dI" % NVAL, got)
        nz = 0
        bmin = None
        bmax = 0
        for w in words:
            if w == 0:
                continue
            if w & 0x80000000 or (w & 0x7F800000) == 0x7F800000:
                die("%s: negative/NaN/inf bit pattern 0x%08x" % (ym, w))
            nz += 1
            # positive IEEE floats order like their bit patterns
            if bmin is None or w < bmin:
                bmin = w
            if w > bmax:
                bmax = w
        fmin = struct.unpack("<f", struct.pack("<I", bmin))[0] if bmin is not None else 0.0
        fmax = struct.unpack("<f", struct.pack("<I", bmax))[0]
        if nz < MIN_NONZERO or fmax > MAX_CELL_AREA_M2:
            die("%s: degenerate (nonzero=%d max=%r)" % (ym, nz, fmax))
        if len(set(words)) <= MIN_DISTINCT_NONZERO:
            die("%s: too few distinct values" % ym)
        if row.get("nonzero_count") != nz or row.get("min_nonzero") != fmin or row.get("max") != fmax:
            die("%s: index stats (%r,%r,%r) != recomputed (%d,%r,%r)"
                % (ym, row.get("nonzero_count"), row.get("min_nonzero"), row.get("max"), nz, fmin, fmax))
        if row.get("sha256") != hashlib.sha256(got).hexdigest():
            die("%s: index sha256 mismatch" % ym)
        digests.add(row["sha256"])
        tot_bytes += len(got)
    if len(digests) != len(rows):
        die("duplicate samples detected")
    if s["sample_count"] != len(rows) or s["total_size_bytes"] != tot_bytes:
        die("manifest totals (%s, %s) != realized (%d, %d)" % (s["sample_count"], s["total_size_bytes"], len(rows), tot_bytes))
    if tot_bytes > 1_000_000_000:
        die("primary output exceeds 1 GB")
    print("verify ok: %d samples, %d bytes" % (len(rows), tot_bytes))


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("inventory")
    p.add_argument("--listing-dir", required=True)
    p.add_argument("--heads-dir", required=True)
    p.add_argument("--out", required=True)
    p = sub.add_parser("plan-heads")
    p.add_argument("--downloads", required=True)
    p.add_argument("--base-url", required=True)
    p.add_argument("--out", required=True)
    p = sub.add_parser("check-heads")
    p.add_argument("--downloads", required=True)
    p = sub.add_parser("plan-ranges")
    p.add_argument("--downloads", required=True)
    p.add_argument("--base-url", required=True)
    p.add_argument("--out", required=True)
    p = sub.add_parser("finalize")
    p.add_argument("--downloads", required=True)
    for name in ("build", "verify"):
        p = sub.add_parser(name)
        p.add_argument("--downloads", required=True)
        p.add_argument("--data-root", required=True)
        p.add_argument("--manifest", required=True)
    a = ap.parse_args()
    {"inventory": cmd_inventory, "plan-heads": cmd_plan_heads, "check-heads": cmd_check_heads,
     "plan-ranges": cmd_plan_ranges, "finalize": cmd_finalize, "build": cmd_build,
     "verify": cmd_verify}[a.cmd](a)


if __name__ == "__main__":
    main()
