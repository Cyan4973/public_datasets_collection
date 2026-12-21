#!/usr/bin/env python3
"""Freedoom v0.13.0 map VERTEXES X coordinates as int16 samples.

Subcommands:
  selftest                       synthetic WAD round-trip and rejection tests
  build --data-dir DATA_ROOT     decode the three IWADs from the local release
                                 zips and emit one int16 sample per map

Pure standard library. Only local files under DATA_ROOT are read.
"""
import argparse
import csv
import hashlib
import io
import json
import os
import re
import statistics
import struct
import sys
import zipfile

DATASET_ID = "freedoom_v0130_map_vertexes_x_i16"
SERIES_ID = "vertex_x_i16"
HERE = os.path.dirname(os.path.abspath(__file__))
PROVENANCE_TSV = os.path.join(HERE, "map_provenance_v0.13.0.tsv")

# (zip file, member, member size, member CRC-32, wad short name, expected maps)
P1_MAPS = [f"E{e}M{m}" for e in range(1, 5) for m in range(1, 10)]
P2_MAPS = [f"MAP{i:02d}" for i in range(1, 33)]
WADS = [
    ("freedoom-0.13.0.zip", "freedoom-0.13.0/freedoom1.wad", 28795076, 0x5B55E156, "freedoom1", P1_MAPS),
    ("freedoom-0.13.0.zip", "freedoom-0.13.0/freedoom2.wad", 28787748, 0x68A76EB5, "freedoom2", P2_MAPS),
    ("freedm-0.13.0.zip", "freedm-0.13.0/freedm.wad", 22218796, 0xE5636B13, "freedm", P2_MAPS),
]
# WAD sha256 pins (freedoom1/freedm recorded at the first driver download,
# 2026-12-21, then pinned).
WAD_SHA256 = {
    "freedoom2": "a8772e088847032510d97ba2312406a6998f21cbab44d4ff10696faa9c0ecd4b",
    "freedoom1": "7323bcc168c5a45ff10749b339960e98314740a734c30d4b9f3337001f9e703d",
    "freedm": "d9adc4d792627e7fc47b09067b15486da724010c71dd12831e1cf8e0755b68ad",
}

MAP_RE = re.compile(r"^(E[1-9]M[1-9]|MAP[0-9][0-9])$")
VANILLA_SEQ = ["THINGS", "LINEDEFS", "SIDEDEFS", "VERTEXES", "SEGS",
               "SSECTORS", "NODES", "SECTORS", "REJECT", "BLOCKMAP"]
FORBIDDEN = {"BEHAVIOR", "TEXTMAP", "ENDMAP", "ZNODES"}


class WadError(Exception):
    pass


def read_directory(data):
    if len(data) < 12:
        raise WadError("WAD shorter than header")
    magic, n, off = struct.unpack_from("<4sii", data, 0)
    if magic not in (b"IWAD", b"PWAD"):
        raise WadError(f"bad WAD magic {magic!r}")
    if n <= 0 or off < 12 or off + 16 * n > len(data):
        raise WadError("bad WAD directory bounds")
    ents = []
    for i in range(n):
        pos, size, raw = struct.unpack_from("<ii8s", data, off + 16 * i)
        name = raw.split(b"\0", 1)[0].decode("ascii", "strict")
        if size < 0 or pos < 0 or pos + size > len(data):
            raise WadError(f"lump {i} {name} out of bounds")
        ents.append((name, pos, size))
    return ents


def find_maps(data):
    """Return [(map_name, vertexes_bytes)] in WAD directory order.

    A map is a zero-size marker named ExMy or MAPxx followed by exactly the
    ten vanilla binary lumps. UDMF (TEXTMAP) and Hexen (BEHAVIOR) maps are
    rejected, as is any marker not followed by the vanilla sequence.
    """
    ents = read_directory(data)
    maps = []
    seen = set()
    for i, (name, pos, size) in enumerate(ents):
        if not MAP_RE.match(name):
            continue
        if size != 0:
            raise WadError(f"map marker {name} has size {size}")
        follow = [e[0] for e in ents[i + 1:i + 1 + len(VANILLA_SEQ) + 1]]
        if any(f in FORBIDDEN for f in follow):
            raise WadError(f"{name}: non-vanilla map lumps {follow}")
        if follow[:len(VANILLA_SEQ)] != VANILLA_SEQ:
            raise WadError(f"{name}: lump sequence {follow} is not vanilla binary")
        if name in seen:
            raise WadError(f"duplicate map marker {name}")
        seen.add(name)
        vname, vpos, vsize = ents[i + 4]
        if vsize == 0 or vsize % 4:
            raise WadError(f"{name}: VERTEXES size {vsize} is not a positive multiple of 4")
        maps.append((name, data[vpos:vpos + vsize]))
    for name, pos, size in ents:
        if name in FORBIDDEN:
            raise WadError(f"WAD contains non-vanilla lump {name}")
    return maps


def vertex_x(vbytes):
    n = len(vbytes) // 4
    pairs = struct.unpack("<%dh" % (2 * n), vbytes)
    return list(pairs[0::2])


def load_provenance():
    with open(PROVENANCE_TSV, newline="") as fh:
        rows = list(csv.DictReader(fh, delimiter="\t"))
    prov = {}
    for r in rows:
        key = (r["wad"], r["map"])
        if key in prov:
            raise SystemExit(f"duplicate provenance row {key}")
        if r["disposition"] not in ("keep", "exclude"):
            raise SystemExit(f"bad disposition {r}")
        prov[key] = r
    return prov


def read_wad(dl_dir, zname, member, size, crc):
    zp = os.path.join(dl_dir, zname)
    with zipfile.ZipFile(zp) as z:
        info = z.getinfo(member)
        if info.file_size != size or info.CRC != crc:
            raise SystemExit(f"{member}: size/CRC {info.file_size}/{info.CRC:#x} != pinned")
        return z.read(member)  # zipfile checks the CRC-32 on inflate


# --------------------------------------------------------------------------
def synth_wad(maps, magic=b"PWAD", extra=()):
    """maps: [(name, [(x,y),...], lumpnames_override or None)]"""
    lumps = []
    for name, verts, seq in maps:
        lumps.append((name, b""))
        for ln in (seq or VANILLA_SEQ):
            if ln == "VERTEXES":
                body = b"".join(struct.pack("<hh", x, y) for x, y in verts)
            else:
                body = ln.encode() * 3
            lumps.append((ln, body))
    lumps.extend(extra)
    body = io.BytesIO()
    body.write(b"\0" * 12)
    dirents = []
    for name, data in lumps:
        dirents.append((body.tell(), len(data), name))
        body.write(data)
    off = body.tell()
    for pos, size, name in dirents:
        body.write(struct.pack("<ii8s", pos, size, name.encode()))
    out = bytearray(body.getvalue())
    struct.pack_into("<4sii", out, 0, magic, len(lumps), off)
    return bytes(out)


def selftest():
    v1 = [(0, 0), (-32768, 5), (32767, -7), (64, 128), (-8, 16)]
    v2 = [(i * 16 - 1000, -i) for i in range(1500)]
    wad = synth_wad([("E1M1", v1, None), ("MAP07", v2, None)],
                    extra=[("PLAYPAL", b"x" * 768), ("DEMO1", b"d")])
    got = find_maps(wad)
    assert [g[0] for g in got] == ["E1M1", "MAP07"], got
    assert vertex_x(got[0][1]) == [x for x, _ in v1]
    assert vertex_x(got[1][1]) == [x for x, _ in v2]
    # emitted bytes are int16 LE of x only
    xb = struct.pack("<%dh" % len(v1), *[x for x, _ in v1])
    assert xb[:4] == b"\x00\x00\x00\x80"
    bad_cases = {
        "udmf": synth_wad([("MAP01", v1, ["TEXTMAP", "ZNODES", "ENDMAP"])]),
        "hexen": synth_wad([("MAP01", v1, VANILLA_SEQ + ["BEHAVIOR"])]),
        "short_seq": synth_wad([("MAP01", v1, VANILLA_SEQ[:6])]),
        "odd_vertexes": None,
        "dup_marker": synth_wad([("MAP01", v1, None), ("MAP01", v1, None)]),
        "bad_magic": b"XWAD" + wad[4:],
        "oob_dir": wad[:-8],
    }
    w = bytearray(synth_wad([("MAP01", v1, None)]))
    ents = read_directory(bytes(w))
    off = struct.unpack_from("<i", w, 8)[0]
    struct.pack_into("<i", w, off + 16 * 4 + 4, 4 * len(v1) - 2)  # VERTEXES size
    bad_cases["odd_vertexes"] = bytes(w)
    for label, data in bad_cases.items():
        try:
            find_maps(data)
        except WadError:
            continue
        raise AssertionError(f"selftest: {label} was not rejected")
    print("selftest ok: 2 maps decoded, 7 malformed WADs rejected")


# --------------------------------------------------------------------------
def build(data_root):
    dl = os.path.join(data_root, "downloads", DATASET_ID)
    out_dir = os.path.join(data_root, "samples", DATASET_ID, SERIES_ID)
    idx_dir = os.path.join(data_root, "index", DATASET_ID)
    flt_dir = os.path.join(data_root, "filtered", DATASET_ID)
    for d in (out_dir, idx_dir, flt_dir):
        os.makedirs(d, exist_ok=True)
    for f in os.listdir(out_dir):
        if f.endswith(".bin"):
            os.remove(os.path.join(out_dir, f))
    prov = load_provenance()
    recorded = {}
    rec_path = os.path.join(dl, "wad.sha256")
    if os.path.exists(rec_path):
        for line in open(rec_path):
            h, n = line.split()
            recorded[n] = h
    rows, used, seen_x, seen_lump, stats = [], set(), {}, {}, []
    excluded = []
    for zname, member, size, crc, short, expected in WADS:
        data = read_wad(dl, zname, member, size, crc)
        sha = hashlib.sha256(data).hexdigest()
        pin = WAD_SHA256[short] or recorded.get(short + ".wad", "")
        if not pin:
            raise SystemExit(f"{short}.wad has no pinned or recorded sha256")
        if sha != pin:
            raise SystemExit(f"{short}.wad sha256 {sha} != {pin}")
        maps = find_maps(data)
        names = [m[0] for m in maps]
        if names != expected:
            raise SystemExit(f"{short}.wad maps {names} != expected {expected}")
        for name, vbytes in maps:
            key = (short + ".wad", name)
            if key not in prov:
                raise SystemExit(f"no provenance row for {key}")
            used.add(key)
            p = prov[key]
            lsha = hashlib.sha256(vbytes).hexdigest()
            xs = vertex_x(vbytes)
            if lsha != p["vertexes_sha256"] or len(xs) != int(p["vertex_count"]):
                raise SystemExit(f"{key}: VERTEXES differs from tag source {p['source_level_file']}")
            rec = {"wad": short + ".wad", "map": name, "vertex_count": len(xs),
                   "vertexes_sha256": lsha, "disposition": p["disposition"]}
            if p["disposition"] == "exclude":
                excluded.append(rec)
                stats.append(rec)
                continue
            xb = struct.pack("<%dh" % len(xs), *xs)
            xsha = hashlib.sha256(xb).hexdigest()
            if lsha in seen_lump or xsha in seen_x:
                rec["disposition"] = "duplicate_of_" + (seen_lump.get(lsha) or seen_x[xsha])
                stats.append(rec)
                continue
            if len(set(xs)) < 2:
                rec["disposition"] = "constant"
                stats.append(rec)
                continue
            tag = f"{short}_{name}"
            seen_lump[lsha] = tag
            seen_x[xsha] = tag
            rel = f"samples/{DATASET_ID}/{SERIES_ID}/{tag}.bin"
            with open(os.path.join(data_root, rel), "wb") as fh:
                fh.write(xb)
            rows.append({
                "dataset_id": DATASET_ID, "series_id": SERIES_ID, "sample_path": rel,
                "numeric_kind": "int", "bit_width": 16, "endianness": "little",
                "element_size_bytes": 2, "sample_size_bytes": len(xb), "value_count": len(xs),
                "wad": short + ".wad", "map": name, "source_member": member,
                "vertexes_sha256": lsha, "sample_sha256": xsha,
                "min": min(xs), "max": max(xs), "distinct_values": len(set(xs)),
            })
            stats.append(rec)
    missing = set(prov) - used
    if missing:
        raise SystemExit(f"provenance rows without a WAD map: {sorted(missing)}")
    with open(os.path.join(idx_dir, "samples.jsonl"), "w") as fh:
        for r in rows:
            fh.write(json.dumps(r, sort_keys=True) + "\n")
    counts = [r["value_count"] for r in rows]
    summary = {
        "samples": len(rows), "values": sum(counts), "bytes": 2 * sum(counts),
        "median_values": statistics.median(counts), "min_values": min(counts),
        "max_values": max(counts),
        "per_wad": {w: sum(1 for r in rows if r["wad"] == w) for w in
                    ("freedoom1.wad", "freedoom2.wad", "freedm.wad")},
        "excluded": excluded,
        "maps_below_1000_vertices": sum(1 for c in counts if c < 1000),
        "maps": stats,
    }
    with open(os.path.join(flt_dir, "build_stats.json"), "w") as fh:
        json.dump(summary, fh, indent=1, sort_keys=True)
    print(json.dumps({k: v for k, v in summary.items() if k != "maps"}, sort_keys=True))


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("selftest")
    b = sub.add_parser("build")
    b.add_argument("--data-dir", required=True)
    a = ap.parse_args()
    if a.cmd == "selftest":
        selftest()
    else:
        selftest()
        build(a.data_dir)


if __name__ == "__main__":
    main()
