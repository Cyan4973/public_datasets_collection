#!/usr/bin/env python3
"""Independent verification for nasa_images_video_medium_h264_frame_size_bytes_u32.

Re-parses every downloaded moov with its own tree parser (it does not import
nasa_mp4.py), re-applies the regime filter, re-derives the expected set of
emitted items and their exact bytes, and checks index rows, manifest totals
and non-degeneracy.

Usage: verify.py RECIPE_DIR DATA_DIR
"""
import hashlib
import json
import os
import re
import struct
import sys
import tomllib

DATASET_ID = "nasa_images_video_medium_h264_frame_size_bytes_u32"
SERIES_ID = "h264_video_frame_size_bytes_u32"
CONTAINER = {"moov", "trak", "mdia", "minf", "stbl", "udta", "ilst", "\xa9too", "dinf", "edts"}
FULLBOX_CONTAINER = {"meta": 4}
LAVF_FTYP = b"\x00\x00\x00\x20ftypisom\x00\x00\x02\x00isomiso2avc1mp41"


def tree(b):
    """Parse bytes into a list of (type, payload, children-or-None)."""
    out = []
    i = 0
    while i < len(b):
        assert len(b) - i >= 8, "trailing bytes"
        size = int.from_bytes(b[i:i + 4], "big")
        typ = b[i + 4:i + 8].decode("latin-1")
        h = 8
        if size == 1:
            size = int.from_bytes(b[i + 8:i + 16], "big")
            h = 16
        elif size == 0:
            size = len(b) - i
        assert h <= size <= len(b) - i, f"bad box {typ!r}"
        payload = b[i + h:i + size]
        kids = None
        if typ in CONTAINER:
            kids = tree(payload)
        elif typ in FULLBOX_CONTAINER:
            kids = tree(payload[FULLBOX_CONTAINER[typ]:])
        out.append((typ, payload, kids))
        i += size
    return out


def get(nodes, *types):
    for t in types:
        hits = [n for n in nodes if n[0] == t]
        assert len(hits) == 1, f"need one {t}, got {len(hits)}"
        node = hits[0]
        nodes = node[2]
    return node


def expected(meta, moov, mdathead):
    """Return list of frame sizes if the item is in regime, else None."""
    boxes = meta["boxes"]
    names = [b[0] for b in boxes]
    if names[0] != "ftyp" or names.count("moov") != 1 or names.count("mdat") != 1:
        return None
    if bytes.fromhex(meta["ftyp_hex"]) != LAVF_FTYP:
        return None
    if names.index("moov") > names.index("mdat"):
        return None
    if sum(b[2] for b in boxes) != meta["content_length"]:
        return None
    _n, mdat_off, mdat_size, mdat_h = boxes[names.index("mdat")]
    lo, hi = mdat_off + mdat_h, mdat_off + mdat_size
    root = tree(moov)
    assert len(root) == 1 and root[0][0] == "moov"
    moovk = root[0][2]
    try:
        tag = get(moovk, "udta", "meta", "ilst", "\xa9too", "data")[1][8:]
    except AssertionError:
        return None
    if tag != b"Lavf57.71.100" or b"Elemental" in moov:
        return None
    m = re.search(rb"x264 - core (\d+) [^\x00]*?options: ([^\x00]*)", mdathead)
    if not m or m.group(1) != b"148":
        return None
    opts = set(m.group(2).decode("ascii", "replace").split())
    if not {"bframes=3", "keyint=90", "rc=abr", "bitrate=2200"} <= opts:
        return None
    video = None
    total = 0
    for typ, _p, kids in moovk:
        if typ != "trak":
            continue
        stbl = get(kids, "mdia", "minf", "stbl")[2]
        handler = get(kids, "mdia", "hdlr")[1][8:12]
        stsz = get(stbl, "stsz")[1]
        vf, const, n = struct.unpack(">III", stsz[:12])
        assert vf == 0
        if const:
            assert len(stsz) == 12
            total += const * n
            sizes = None
        else:
            assert len(stsz) == 12 + 4 * n
            sizes = list(struct.unpack(f">{n}I", stsz[12:]))
            total += sum(sizes)
        co = [x for x in stbl if x[0] in ("stco", "co64")]
        assert len(co) == 1
        w = 4 if co[0][0] == "stco" else 8
        cnt = int.from_bytes(co[0][1][4:8], "big")
        assert len(co[0][1]) == 8 + w * cnt
        for k in range(cnt):
            o = int.from_bytes(co[0][1][8 + w * k:8 + w * (k + 1)], "big")
            if not lo <= o < hi:
                return None
        if handler == b"vide":
            if video is not None:
                return None
            mdhd = get(kids, "mdia", "mdhd")[1]
            ts = int.from_bytes(mdhd[12:16] if mdhd[0] == 0 else mdhd[20:24], "big")
            stsd = get(stbl, "stsd")[1]
            stts = get(stbl, "stts")[1]
            nstts = int.from_bytes(stts[4:8], "big")
            deltas = [struct.unpack(">II", stts[8 + 8 * k:16 + 8 * k]) for k in range(nstts)]
            video = {
                "entries": int.from_bytes(stsd[4:8], "big"), "codec": stsd[12:16],
                "w": int.from_bytes(stsd[40:42], "big"), "h": int.from_bytes(stsd[42:44], "big"),
                "ts": ts, "stts": deltas, "sizes": sizes,
            }
    if video is None or total != hi - lo:
        return None
    v = video
    if v["entries"] != 1 or v["codec"] != b"avc1" or v["w"] != 1280 or v["h"] not in (720, 674):
        return None
    if v["ts"] % 30 or any(d != v["ts"] // 30 for _c, d in v["stts"]):
        return None
    if v["sizes"] is None or len(v["sizes"]) < 1000 or sum(c for c, _d in v["stts"]) != len(v["sizes"]):
        return None
    return v["sizes"]


def main():
    recipe_dir, data_dir = sys.argv[1], sys.argv[2]
    dl = os.path.join(data_dir, "downloads", DATASET_ID)
    items_dir = os.path.join(dl, "items")
    with open(os.path.join(recipe_dir, "sources.tsv")) as f:
        lines = f.read().rstrip("\n").split("\n")
    cols = lines[0].split("\t")
    rows = [dict(zip(cols, ln.split("\t"))) for ln in lines[1:]]
    skipped = {}
    sk = os.path.join(dl, "skipped.tsv")
    if os.path.exists(sk):
        with open(sk) as f:
            for ln in f.read().rstrip("\n").split("\n")[1:]:
                if ln:
                    seq, _nid, reason = ln.split("\t")
                    skipped[seq] = reason
    for seq, reason in skipped.items():
        assert reason in ("ftyp_not_lavf_isom", "moov_after_mdat"), (seq, reason)
        if reason == "ftyp_not_lavf_isom":
            with open(os.path.join(items_dir, f"{seq}.head"), "rb") as f:
                head = f.read()
            assert head[4:8] == b"ftyp" and head[:32] != LAVF_FTYP, f"bad ftyp skip {seq}"
            assert not os.path.exists(os.path.join(items_dir, f"{seq}.moov")), seq
    with open(os.path.join(data_dir, "index", DATASET_ID, "samples.jsonl")) as f:
        index = [json.loads(ln) for ln in f if ln.strip()]
    by_path = {r["sample_path"]: r for r in index}
    assert len(by_path) == len(index), "duplicate sample paths in index"

    want = {}
    hashes = set()
    for row in rows:
        seq = row["seq"]
        if seq in skipped:
            continue
        with open(os.path.join(items_dir, f"{seq}.json")) as f:
            meta = json.load(f)
        assert meta["etag"] == row["etag"] and meta["content_length"] == int(row["content_length"]), seq
        with open(os.path.join(items_dir, f"{seq}.moov"), "rb") as f:
            moov = f.read()
        with open(os.path.join(items_dir, f"{seq}.mdathead"), "rb") as f:
            mdathead = f.read()
        assert len(mdathead) <= 4096
        try:
            sizes = expected(meta, moov, mdathead)
        except (AssertionError, struct.error, IndexError, UnicodeDecodeError):
            sizes = None
        if sizes is None:
            continue
        payload = struct.pack(f"<{len(sizes)}I", *sizes)
        h = hashlib.sha256(payload).hexdigest()
        if h in hashes:
            continue  # duplicate encode of an earlier item: build keeps the first
        hashes.add(h)
        want[os.path.join("samples", DATASET_ID, SERIES_ID, f"{seq}.bin")] = (payload, sizes, row)

    assert set(want) == set(by_path), (
        f"emitted set differs: missing={sorted(set(want) - set(by_path))[:5]} "
        f"extra={sorted(set(by_path) - set(want))[:5]}")
    out_dir = os.path.join(data_dir, "samples", DATASET_ID, SERIES_ID)
    on_disk = {os.path.join("samples", DATASET_ID, SERIES_ID, n) for n in os.listdir(out_dir)}
    assert on_disk == set(want), "stray or missing sample files"

    total_bytes = total_values = big = 0
    counts = []
    for rel, (payload, sizes, row) in want.items():
        with open(os.path.join(data_dir, rel), "rb") as f:
            got = f.read()
        assert got == payload, f"byte mismatch {rel}"
        r = by_path[rel]
        assert r["dataset_id"] == DATASET_ID and r["series_id"] == SERIES_ID
        assert (r["numeric_kind"], r["bit_width"], r["endianness"], r["element_size_bytes"]) == ("uint", 32, "little", 4)
        assert r["value_count"] == len(sizes) and r["sample_size_bytes"] == len(payload)
        assert r["min"] == min(sizes) and r["max"] == max(sizes), rel
        assert r["nasa_id"] == row["nasa_id"]
        assert len(set(sizes)) > 50, f"degenerate sample {rel}"
        total_bytes += len(payload)
        total_values += len(sizes)
        big += sum(1 for x in sizes if x > 65535)
        counts.append(len(sizes))
    counts.sort()
    median = counts[len(counts) // 2]
    assert total_values >= 10000 and median >= 1000, "below floor"
    assert big > 0, "no value uses the upper 16 bits"
    assert total_bytes <= 1_000_000_000

    with open(os.path.join(recipe_dir, "manifest.toml"), "rb") as f:
        man = tomllib.load(f)
    ser = [s for s in man["series"] if s["id"] == SERIES_ID][0]
    assert ser["sample_count"] == len(want), f"manifest sample_count {ser['sample_count']} != {len(want)}"
    assert ser["total_size_bytes"] == total_bytes, f"manifest total_size_bytes {ser['total_size_bytes']} != {total_bytes}"
    print(json.dumps({"verified_samples": len(want), "total_values": total_values,
                      "total_bytes": total_bytes, "median_frames": median,
                      "fraction_above_65535": big / total_values}, indent=1))
    print("verify OK")


if __name__ == "__main__":
    main()
