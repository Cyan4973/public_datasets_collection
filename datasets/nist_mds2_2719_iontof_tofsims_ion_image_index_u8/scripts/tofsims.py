#!/usr/bin/env python3
"""Helper for the NIST mds2-2719 ToF-SIMS ion-image recipe (pure standard library).

Subcommands (used by download.sh and build.sh):
  check-readme  --file FILE
  check-rmm     --file FILE
  check-range   --headers FILE --file FILE --start N --end N
  locate        --tail FILE                -> "<cd_start> <cd_end_inclusive>"
  check-cd      --cd FILE                  -> one line per run: "k start end_excl count folder"
  check-run     --cd FILE --run K --file F (full member/TIFF/PackBits validation of one run)
  build         --cd FILE --runs DIR --samples DIR --index FILE --stats FILE --data-root DIR

The zip "ToF-SIMS-NMFk NIST Data Publication.zip" (5,734,378,271 B) is never
downloaded whole. Its channel TIFFs sit in five contiguous byte runs (one per
sample folder, 166,547,777 B in total); download.sh fetches exactly those runs.
"""
from __future__ import annotations

import argparse
import collections
import hashlib
import json
import os
import re
import struct
import sys
import zlib

DATASET_ID = "nist_mds2_2719_iontof_tofsims_ion_image_index_u8"
SERIES_ID = "tofsims_ion_image_index_u8"

# ------------------------------------------------------------------ pins
# From the 2026-12-25 probe of the zip (RMM sha256 95ae4a4a...531432, v1.0.0).
ZIP_TOTAL = 5_734_378_271
ZIP_SHA256 = "95ae4a4ad873e98e880fcfb8004faf0cf083f390834fe362d48028b683531432"
ZIP64_EOCD_OFFSET = 5_734_378_173
CD_OFFSET = 5_734_172_598
CD_SIZE = 205_575
CD_ENTRIES = 1_361
CD_SHA256 = "a797bdc7bf9bf561c19ea052ca983213042f165a40490297df3fac5bbfeabae2"
README_SHA256 = "8d269ee1753e3e75b0fc8abc5341c9e72fb015135b71f00be479ef37ff10174f"
README_SIZE = 12_223
LICENSE_URL = "https://www.nist.gov/open/license"

ROOT = "ToF-SIMS-NMFk NIST Data Publication/"
# folder -> (output key, pinned file-name prefix, raster side, channel count)
FOLDERS = {
    "Acetaminophen_Particles": ("acetaminophen_particles",
                                "acetaminophen vacuum impacted onto fresh nusil 40 sample_0", 512, 266),
    "IJP_Acetaminophen_Array_1": ("ijp_array1", "sample 4 array control run 2_1", 768, 115),
    "IJP_Acetaminophen_Array_2": ("ijp_array2", "sample7_1", 768, 237),
    "IJP_Acetaminophen_Array_3": ("ijp_array3", "Array 5", 768, 356),
    "Migraine_Medicine_Particles": ("migraine_particles", "positive secondaries_0", 256, 306),
}
# Contiguous byte runs [start, end_excl) of channel members, in zip order.
RUNS = [
    (90, 13_615_329, 266, "Acetaminophen_Particles"),
    (14_714_267, 46_597_949, 115, "IJP_Acetaminophen_Array_1"),
    (47_104_485, 83_916_603, 237, "IJP_Acetaminophen_Array_2"),
    (84_421_733, 162_857_048, 356, "IJP_Acetaminophen_Array_3"),
    (163_754_093, 169_555_516, 306, "Migraine_Medicine_Particles"),
]
RUN_BYTES = sum(e - s for s, e, _, _ in RUNS)          # 166,547,777
N_CHANNELS = sum(c for _, _, c, _ in RUNS)             # 1,280
CHANNEL_RE = re.compile(
    r"^ToF-SIMS-NMFk NIST Data Publication/"
    r"(Acetaminophen_Particles|IJP_Acetaminophen_Array_[123]|Migraine_Medicine_Particles)/"
    r"([^/]+) \((\d+)\) - (\d+\.\d+) u\.tif$")
# Excluded .tif members (not m/z channels): three "(0) - 0.0.tif" total-ion
# images (one per array folder; 248 levels, a sum over all masses) and three
# top-level "Mask ... u.tif" copies of array channels.
EXCLUDED_TIFS = [
    "IJP_Acetaminophen_Array_1/sample 4 array control run 2_1 (0) - 0.0.tif",
    "IJP_Acetaminophen_Array_2/sample7_1 (0) - 0.0.tif",
    "IJP_Acetaminophen_Array_3/Array 5 (0) - 0.0.tif",
    "Mask Array 5 (172) - 114.94 u.tif",
    "Mask sample 4 array control run 2_1 (80) - 114.94 u.tif",
    "Mask sample7_1 (112) - 114.93 u.tif",
]

# Degenerate-channel rule (fixed before the full download, applied to every
# folder alike): an image is dropped when it has fewer than 3 distinct index
# values (all-zero, or background plus a single count level), or when one
# value covers more than 95 % of its pixels (a near-empty channel). A later
# image whose decoded pixels are byte-identical to an earlier kept image is
# dropped as a duplicate export.
MIN_LEVELS = 3
MAX_MODE_SHARE = 0.95


class Bad(Exception):
    pass


# ------------------------------------------------------------------ ZIP
def parse_cd(data: bytes) -> list[dict]:
    out = []
    p = 0
    while p < len(data):
        if len(data) - p < 46:
            raise Bad(f"truncated central directory entry at {p}")
        (sig, _vm, _vn, flags, method, _mt, _md, crc, csize, usize, nlen, elen, clen,
         disk, _ia, _ea, loff) = struct.unpack("<IHHHHHHIIIHHHHHII", data[p:p + 46])
        if sig != 0x02014B50:
            raise Bad(f"bad central directory signature at {p}")
        name = data[p + 46:p + 46 + nlen].decode("utf-8" if flags & 0x800 else "cp437")
        extra = data[p + 46 + nlen:p + 46 + nlen + elen]
        q = 0
        while q + 4 <= len(extra):
            hid, hlen = struct.unpack("<HH", extra[q:q + 4])
            body = extra[q + 4:q + 4 + hlen]
            if hid == 0x0001:
                b = 0
                if usize == 0xFFFFFFFF:
                    usize = struct.unpack("<Q", body[b:b + 8])[0]; b += 8
                if csize == 0xFFFFFFFF:
                    csize = struct.unpack("<Q", body[b:b + 8])[0]; b += 8
                if loff == 0xFFFFFFFF:
                    loff = struct.unpack("<Q", body[b:b + 8])[0]; b += 8
                if disk == 0xFFFF:
                    disk = struct.unpack("<I", body[b:b + 4])[0]; b += 4
            q += 4 + hlen
        out.append({"name": name, "flags": flags, "method": method, "crc": crc,
                    "csize": csize, "usize": usize, "offset": loff, "disk": disk})
        p += 46 + nlen + elen + clen
    return out


def channel_entries(entries: list[dict], cd_offset: int, pinned: bool = True) -> list[dict]:
    """Annotate entries with byte spans and return the m/z channel members, zip order."""
    s = sorted(entries, key=lambda e: e["offset"])
    for i, e in enumerate(s):
        e["end"] = s[i + 1]["offset"] if i + 1 < len(s) else cd_offset
    chans, other_tifs = [], []
    for e in s:
        m = CHANNEL_RE.match(e["name"])
        if not m:
            if e["name"].lower().endswith(".tif"):
                other_tifs.append(e["name"][len(ROOT):])
            continue
        folder, prefix, peak, mz = m.group(1), m.group(2), int(m.group(3)), m.group(4)
        key, pref, side, _ = FOLDERS[folder]
        if prefix != pref:
            raise Bad(f"{e['name']}: unexpected file-name prefix {prefix!r}")
        if e["method"] != 8 or e["flags"] & 0x0009 or e["disk"] != 0:
            raise Bad(f"{e['name']}: method {e['method']} flags {e['flags']:#x} disk {e['disk']}")
        e.update(folder=folder, key=key, peak=peak, mz=mz, side=side)
        chans.append(e)
    if pinned and sorted(other_tifs) != sorted(EXCLUDED_TIFS):
        raise Bad(f"non-channel TIFF members {sorted(other_tifs)} != pinned exclusions")
    seen = set()
    for e in chans:
        k = (e["folder"], e["peak"])
        if k in seen:
            raise Bad(f"duplicate peak index {k}")
        seen.add(k)
    return chans


def derive_runs(chans: list[dict]) -> list[tuple[int, int, int, str]]:
    runs = []
    for e in chans:
        if runs and runs[-1][1] == e["offset"] and runs[-1][3] == e["folder"]:
            s, _, c, f = runs[-1]
            runs[-1] = (s, e["end"], c + 1, f)
        else:
            runs.append((e["offset"], e["end"], 1, e["folder"]))
    return runs


def load_cd(path: str) -> list[dict]:
    data = open(path, "rb").read()
    if len(data) != CD_SIZE:
        raise Bad(f"central directory size {len(data)} != {CD_SIZE}")
    sha = hashlib.sha256(data).hexdigest()
    if sha != CD_SHA256:
        raise Bad(f"central directory sha256 {sha} != pinned {CD_SHA256}")
    entries = parse_cd(data)
    if len(entries) != CD_ENTRIES:
        raise Bad(f"{len(entries)} central directory entries, expected {CD_ENTRIES}")
    chans = channel_entries(entries, CD_OFFSET)
    runs = derive_runs(chans)
    if runs != RUNS:
        raise Bad(f"derived runs {runs} != pinned {RUNS}")
    for e in chans:
        if FOLDERS[e["folder"]][3] <= 0:
            raise Bad("bad folder pin")
    counts = collections.Counter(e["folder"] for e in chans)
    for f, (_, _, _, n) in FOLDERS.items():
        if counts[f] != n:
            raise Bad(f"{f}: {counts[f]} channel members, expected {n}")
    return chans


def member_payload(blob: bytes, rel: int, ent: dict) -> bytes:
    """Return the inflated, CRC-checked member data from a span buffer."""
    if rel < 0 or rel + 30 > len(blob):
        raise Bad(f"{ent['name']}: local header outside span")
    (sig, _ver, flags, method, _mt, _md, crc, csize, usize, nlen, elen) = struct.unpack(
        "<IHHHHHIIIHH", blob[rel:rel + 30])
    if sig != 0x04034B50:
        raise Bad(f"{ent['name']}: bad local header signature")
    name = blob[rel + 30:rel + 30 + nlen].decode("cp437")
    if name != ent["name"]:
        raise Bad(f"local name {name!r} != central {ent['name']!r}")
    if method != 8 or flags & 0x0009:
        raise Bad(f"{name}: local method {method} flags {flags:#x}")
    if crc != ent["crc"] or csize != ent["csize"] or usize != ent["usize"]:
        raise Bad(f"{name}: local CRC/sizes differ from central directory")
    start = rel + 30 + nlen + elen
    end = start + ent["csize"]
    if end != ent["end"] - (ent["offset"] - rel):
        raise Bad(f"{name}: member data does not end at the next local header")
    if end > len(blob):
        raise Bad(f"{name}: truncated member data")
    d = zlib.decompressobj(-15)
    raw = d.decompress(blob[start:end]) + d.flush()
    if not d.eof or d.unused_data:
        raise Bad(f"{name}: deflate stream not cleanly terminated")
    if len(raw) != ent["usize"]:
        raise Bad(f"{name}: inflated {len(raw)} bytes != {ent['usize']}")
    if zlib.crc32(raw) & 0xFFFFFFFF != ent["crc"]:
        raise Bad(f"{name}: CRC-32 mismatch after inflate")
    return raw


# ------------------------------------------------------------------ TIFF
_TSIZE = {1: 1, 2: 1, 3: 2, 4: 4, 5: 8}
_TFMT = {1: "B", 2: "B", 3: "H", 4: "I", 5: "I"}
REQUIRED_TAGS = {256, 257, 258, 259, 262, 273, 277, 278, 279, 320}
ALLOWED_TAGS = REQUIRED_TAGS | {282, 283, 296}


def tiff_tags(raw: bytes) -> dict[int, tuple]:
    if raw[:4] != b"II*\x00":
        raise Bad("not a little-endian classic TIFF")
    off = struct.unpack("<I", raw[4:8])[0]
    if off + 2 > len(raw):
        raise Bad("IFD offset out of range")
    n = struct.unpack("<H", raw[off:off + 2])[0]
    tags = {}
    for i in range(n):
        tag, typ, cnt, val = struct.unpack("<HHI4s", raw[off + 2 + 12 * i:off + 14 + 12 * i])
        if typ not in _TSIZE:
            raise Bad(f"tag {tag}: unsupported type {typ}")
        size = _TSIZE[typ] * cnt
        if size <= 4:
            data = val[:size]
        else:
            p = struct.unpack("<I", val)[0]
            if p + size > len(raw):
                raise Bad(f"tag {tag}: data out of range")
            data = raw[p:p + size]
        k = cnt * (2 if typ == 5 else 1)
        tags[tag] = struct.unpack("<%d%s" % (k, _TFMT[typ]), data)
    nxt = struct.unpack("<I", raw[off + 2 + 12 * n:off + 6 + 12 * n])[0]
    if nxt != 0:
        raise Bad("more than one IFD")
    return tags


def packbits_decode(src: bytes, n: int) -> bytes:
    """Decode one PackBits-compressed strip that must expand to exactly n bytes
    and consume exactly len(src) bytes. 0x80 (-128) is a no-op header."""
    out = bytearray()
    i = 0
    ls = len(src)
    while i < ls:
        b = src[i]
        i += 1
        if b < 128:                      # literal run of b+1 bytes
            k = b + 1
            if i + k > ls:
                raise Bad("PackBits literal run past end of strip")
            out += src[i:i + k]
            i += k
        elif b > 128:                    # replicate next byte 257-b times
            if i >= ls:
                raise Bad("PackBits replicate run past end of strip")
            out += bytes((src[i],)) * (257 - b)
            i += 1
        # b == 128: no-op
        if len(out) > n:
            raise Bad(f"PackBits run crosses the row boundary ({len(out)} > {n})")
    if len(out) != n:
        raise Bad(f"PackBits strip decoded to {len(out)} bytes, expected {n}")
    return bytes(out)


def decode_image(raw: bytes, side: int) -> bytes:
    t = tiff_tags(raw)
    missing = REQUIRED_TAGS - set(t)
    extra = set(t) - ALLOWED_TAGS
    if missing or extra:
        raise Bad(f"TIFF tag set: missing {sorted(missing)} unexpected {sorted(extra)}")
    w, h = t[256][0], t[257][0]
    if (w, h) != (side, side):
        raise Bad(f"raster {w}x{h}, expected {side}x{side}")
    if t[258] != (8,) or t[277] != (1,):
        raise Bad(f"BitsPerSample {t[258]} SamplesPerPixel {t[277]}")
    if t[259] != (32773,):
        raise Bad(f"Compression {t[259]} != PackBits")
    if t[262] != (3,):
        raise Bad(f"Photometric {t[262]} != palette")
    if len(t[320]) != 768:
        raise Bad("ColorMap is not 3 x 256 entries")
    if t[278] != (1,):
        raise Bad(f"RowsPerStrip {t[278]} != 1")
    offs, cnts = t[273], t[279]
    if len(offs) != h or len(cnts) != h:
        raise Bad("strip count != image height")
    rows = []
    for o, c in zip(offs, cnts):
        if o + c > len(raw):
            raise Bad("strip out of range")
        rows.append(packbits_decode(raw[o:o + c], w))
    return b"".join(rows)


# ------------------------------------------------------------------ stats
def infer_peak_count(levels: set[int]) -> int:
    """Smallest M (1..255) with levels inside {floor(k*255/M + 0.5): k=0..M}.
    255 means the lattice is saturated (M >= 255, every byte value allowed)."""
    for m in range(1, 256):
        if levels <= {(2 * k * 255 + m) // (2 * m) for k in range(m + 1)}:
            return m
    return 255


def image_stats(px: bytes) -> dict:
    hist = collections.Counter(px)
    n = len(px)
    levels = set(hist)
    mode_v, mode_c = hist.most_common(1)[0]
    m = infer_peak_count(levels)
    return {
        "distinct_levels": len(levels),
        "zero_fraction": round(hist.get(0, 0) / n, 6),
        "mode_value": mode_v,
        "mode_share": round(mode_c / n, 6),
        "min": min(levels),
        "max": max(levels),
        "inferred_peak_count": m,
        "lattice_step": round(255 / m, 4),
        "_mode_count": mode_c,
    }


def degenerate_reason(st: dict, n: int) -> str | None:
    if st["distinct_levels"] < MIN_LEVELS:
        return f"fewer than {MIN_LEVELS} distinct levels"
    if st["_mode_count"] > MAX_MODE_SHARE * n:
        return f"modal value covers more than {MAX_MODE_SHARE:.0%} of pixels"
    return None


def sample_name(e: dict) -> str:
    return f"{e['key']}_p{e['peak']:03d}_mz{e['mz']}.u8"


# ------------------------------------------------------------------ commands
def cmd_check_readme(a):
    data = open(a.file, "rb").read()
    if len(data) != README_SIZE or hashlib.sha256(data).hexdigest() != README_SHA256:
        raise Bad("readme.txt size/sha256 mismatch")
    txt = data.decode("utf-8")
    for needle in ("NIST statements for Copyright, Fair Use, and Licensing",
                   "time-of-flight secondary ion mass spectrometry (ToF-SIMS)",
                   "Each file represents the chemical image of a specific m/z value",
                   "https://doi.org/10.18434/mds2-2719"):
        if needle not in txt:
            raise Bad(f"readme lacks {needle!r}")
    print("readme ok")


def cmd_check_rmm(a):
    d = json.load(open(a.file, encoding="utf-8"))
    recs = d.get("ResultData") or []
    if len(recs) != 1:
        raise Bad("RMM query did not return exactly one record")
    r = recs[0]
    if r.get("@id") != "ark:/88434/mds2-2719" or r.get("license") != LICENSE_URL:
        raise Bad(f"RMM id/license mismatch: {r.get('@id')} {r.get('license')}")
    if r.get("accessLevel") != "public":
        raise Bad(f"RMM accessLevel {r.get('accessLevel')}")
    zips = [c for c in r.get("components", [])
            if c.get("filepath") == "ToF-SIMS-NMFk NIST Data Publication.zip"]
    if len(zips) != 1 or zips[0].get("size") != ZIP_TOTAL \
            or (zips[0].get("checksum") or {}).get("hash") != ZIP_SHA256:
        raise Bad("RMM zip component size/sha256 differs from the pins")
    print(f"rmm ok version={r.get('version')} modified={r.get('modified')} license={r.get('license')}")


def cmd_check_range(a):
    size = os.path.getsize(a.file)
    want = a.end - a.start + 1
    if size != want:
        raise Bad(f"{a.file}: {size} bytes, expected {want}")
    hdr = open(a.headers, "rb").read().decode("latin-1").lower()
    expect = f"content-range: bytes {a.start}-{a.end}/{ZIP_TOTAL}"
    if expect not in hdr:
        raise Bad(f"{a.headers}: missing '{expect}'")
    print(f"range ok {a.start}-{a.end}")


def cmd_locate(a):
    t = open(a.tail, "rb").read()
    base = ZIP_TOTAL - len(t)
    i = t.rfind(b"PK\x05\x06")
    j = t.rfind(b"PK\x06\x07")
    if i < 0 or j < 0:
        raise Bad("EOCD / ZIP64 locator not found in tail")
    (_sig, _disk, z64off, _ndisks) = struct.unpack("<IIQI", t[j:j + 20])
    if z64off != ZIP64_EOCD_OFFSET or z64off < base:
        raise Bad(f"ZIP64 EOCD offset {z64off} != pinned {ZIP64_EOCD_OFFSET}")
    k = z64off - base
    f = struct.unpack("<IQHHIIQQQQ", t[k:k + 56])
    if f[0] != 0x06064B50:
        raise Bad("bad ZIP64 EOCD signature")
    n_this, n_total, cd_size, cd_off = f[6], f[7], f[8], f[9]
    if (n_this, n_total, cd_size, cd_off) != (CD_ENTRIES, CD_ENTRIES, CD_SIZE, CD_OFFSET):
        raise Bad(f"ZIP64 EOCD {n_total} entries / CD {cd_size} B at {cd_off} differ from pins")
    print(cd_off, cd_off + cd_size - 1)


def cmd_check_cd(a):
    load_cd(a.cd)
    for k, (s, e, c, f) in enumerate(RUNS):
        print(k, s, e, c, f)


def iter_run(chans: list[dict], k: int, path: str):
    s, e, c, folder = RUNS[k]
    if os.path.getsize(path) != e - s:
        raise Bad(f"{path}: {os.path.getsize(path)} bytes, expected {e - s}")
    blob = open(path, "rb").read()
    mem = [x for x in chans if s <= x["offset"] < e]
    if len(mem) != c or any(x["folder"] != folder for x in mem):
        raise Bad(f"run {k}: member list mismatch")
    for x in mem:
        raw = member_payload(blob, x["offset"] - s, x)
        yield x, decode_image(raw, x["side"])


def cmd_check_run(a):
    chans = load_cd(a.cd)
    n = 0
    for _x, px in iter_run(chans, a.run, a.file):
        n += 1
    print(f"run {a.run} ok: {n} channel images decoded")


def run_path(runs_dir: str, k: int) -> str:
    return os.path.join(runs_dir, f"run{k}_{RUNS[k][3]}.zipspan")


def cmd_build(a):
    chans = load_cd(a.cd)
    out_dir = os.path.join(a.samples, SERIES_ID)
    os.makedirs(out_dir, exist_ok=True)
    for f in os.listdir(out_dir):
        os.remove(os.path.join(out_dir, f))
    rows, dropped, seen = [], [], {}
    per_folder = collections.defaultdict(lambda: collections.Counter())
    for k in range(len(RUNS)):
        for x, px in iter_run(chans, k, run_path(a.runs, k)):
            st = image_stats(px)
            member = x["name"][len(ROOT):]
            per_folder[x["folder"]]["members"] += 1
            reason = degenerate_reason(st, len(px))
            sha = hashlib.sha256(px).hexdigest()
            if reason is None and sha in seen:
                reason = f"byte-identical duplicate of {seen[sha]}"
            if reason is not None:
                dropped.append({"member": member, "reason": reason,
                                "distinct_levels": st["distinct_levels"], "mode_share": st["mode_share"]})
                per_folder[x["folder"]]["dropped"] += 1
                continue
            if st["max"] != 255:
                raise Bad(f"{member}: kept image max {st['max']} != 255 (not max-normalised)")
            seen[sha] = member
            name = sample_name(x)
            with open(os.path.join(out_dir, name), "wb") as fh:
                fh.write(px)
            st.pop("_mode_count")
            rows.append({
                "dataset_id": DATASET_ID, "series_id": SERIES_ID,
                "sample_path": os.path.relpath(os.path.join(out_dir, name), a.data_root),
                "numeric_kind": "uint", "bit_width": 8, "endianness": "little",
                "element_size_bytes": 1, "sample_size_bytes": len(px), "value_count": len(px),
                "shape": [x["side"], x["side"]], "folder": x["folder"], "peak_index": x["peak"],
                "mz_u": x["mz"], "zip_member": member, "member_crc32": f"{x['crc']:08x}",
                "sha256": sha, **st,
            })
            per_folder[x["folder"]]["kept"] += 1
            per_folder[x["folder"]]["bytes"] += len(px)
    if len(rows) + len(dropped) != N_CHANNELS:
        raise Bad("kept + dropped != channel count")
    os.makedirs(os.path.dirname(a.index), exist_ok=True)
    with open(a.index, "w") as fh:
        for r in rows:
            fh.write(json.dumps(r, sort_keys=True) + "\n")
    zf = sorted(r["zero_fraction"] for r in rows)
    ms = sorted(r["mode_share"] for r in rows)
    lv = sorted(r["distinct_levels"] for r in rows)
    q = lambda v, p: v[int(p * (len(v) - 1))]  # noqa: E731
    stats = {
        "samples": len(rows), "bytes": sum(r["sample_size_bytes"] for r in rows),
        "channels_considered": N_CHANNELS, "dropped": dropped,
        "per_folder": {f: dict(c) for f, c in per_folder.items()},
        "raster_sizes": dict(collections.Counter(f"{r['shape'][0]}x{r['shape'][1]}" for r in rows)),
        "zero_fraction_quantiles": {p: q(zf, p) for p in (0, 0.1, 0.25, 0.5, 0.75, 0.9, 1)},
        "mode_share_quantiles": {p: q(ms, p) for p in (0, 0.1, 0.25, 0.5, 0.75, 0.9, 1)},
        "distinct_levels_quantiles": {p: q(lv, p) for p in (0, 0.1, 0.25, 0.5, 0.75, 0.9, 1)},
        "samples_mode_share_ge_0p8": sum(1 for r in rows if r["mode_share"] >= 0.8),
        "aggregate_zero_fraction": round(sum(r["zero_fraction"] * r["value_count"] for r in rows)
                                         / max(1, sum(r["value_count"] for r in rows)), 6),
    }
    os.makedirs(os.path.dirname(a.stats), exist_ok=True)
    with open(a.stats, "w") as fh:
        json.dump(stats, fh, indent=1, sort_keys=True)
    print(json.dumps({k: v for k, v in stats.items() if k != "dropped"}, sort_keys=True))
    print(f"dropped {len(dropped)}: " + "; ".join(f"{d['member']} ({d['reason']})" for d in dropped))


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("check-readme"); p.add_argument("--file", required=True)
    p = sub.add_parser("check-rmm"); p.add_argument("--file", required=True)
    p = sub.add_parser("check-range")
    p.add_argument("--headers", required=True); p.add_argument("--file", required=True)
    p.add_argument("--start", type=int, required=True); p.add_argument("--end", type=int, required=True)
    p = sub.add_parser("locate"); p.add_argument("--tail", required=True)
    p = sub.add_parser("check-cd"); p.add_argument("--cd", required=True)
    p = sub.add_parser("check-run")
    p.add_argument("--cd", required=True); p.add_argument("--run", type=int, required=True)
    p.add_argument("--file", required=True)
    p = sub.add_parser("build")
    for o in ("--cd", "--runs", "--samples", "--index", "--stats", "--data-root"):
        p.add_argument(o, required=True)
    a = ap.parse_args()
    try:
        {"check-readme": cmd_check_readme, "check-rmm": cmd_check_rmm, "check-range": cmd_check_range,
         "locate": cmd_locate, "check-cd": cmd_check_cd, "check-run": cmd_check_run,
         "build": cmd_build}[a.cmd](a)
    except Bad as exc:
        print(f"FATAL: {exc}", file=sys.stderr)
        sys.exit(2)


if __name__ == "__main__":
    main()
