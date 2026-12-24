#!/usr/bin/env python3
"""Range-fetch the moov box and a <=4 KiB mdat head of each pinned ~medium.mp4.

Network I/O is done exclusively with curl subprocesses (byte-range GETs).
Never fetches the mdat payload beyond its first 4096 bytes.

Per pinned item (sources.tsv row) it writes, atomically, under ITEMS_DIR:
  <seq>.moov     exact bytes of the top-level moov box (header included)
  <seq>.mdathead first min(4096, mdat payload) bytes of the mdat payload
  <seq>.json     layout (top-level boxes), pins, hashes -- written last; its
                 presence marks the item complete (resume skips it)
Items whose ftyp is not the FFmpeg 'isom/iso2avc1mp41' one (e.g. AWS
Elemental 'M4V ' renditions) keep only <seq>.head (64 bytes) and are recorded
in skipped.tsv without fetching the moov; items whose moov follows mdat are
recorded in skipped.tsv too (no full fetch).
Any ETag / Content-Length drift, HTTP error or malformed layout is fatal
(collected, then exit 1 after all workers finish).

Usage: fetch_ranges.py SOURCES_TSV ITEMS_DIR [--jobs N]
"""
import argparse
import concurrent.futures as cf
import hashlib
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
import urllib.parse

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from nasa_mp4 import REQUIRED_FTYP, BoxError, parse_box_header  # noqa: E402

ASSET = "https://images-assets.nasa.gov/video"
UA = "openzl-public-datasets-nasa-video-download/1.0"
MDAT_HEAD = 4096
MAX_MOOV = 64 * 1024 * 1024
MAX_TOP_BOXES = 16

lock = threading.Lock()


class Drift(Exception):
    pass


class Skip(Exception):
    pass


def medium_url(nasa_id):
    q = urllib.parse.quote(nasa_id, safe="")
    return f"{ASSET}/{q}/{q}~medium.mp4"


def range_get(url, start, end, pin_len, pin_etag, tmpdir):
    """Return bytes [start, end] (inclusive, clipped to EOF) after checking pins."""
    end = min(end, pin_len - 1)
    want = end - start + 1
    hdr_path = os.path.join(tmpdir, f"h{threading.get_ident()}")
    body_path = os.path.join(tmpdir, f"b{threading.get_ident()}")
    last_err = ""
    for attempt in range(8):
        p = subprocess.run(
            ["curl", "-sS", "--globoff", "--retry", "5", "--retry-delay", "3",
             "--retry-all-errors", "--connect-timeout", "30", "--max-time", "600",
             "--speed-limit", "1024", "--speed-time", "120", "-A", UA,
             "-r", f"{start}-{end}", "-D", hdr_path, "-o", body_path, url],
            capture_output=True)
        if p.returncode != 0:
            last_err = p.stderr.decode("latin-1", "replace").strip()
            time.sleep(3 * (attempt + 1))
            continue
        with open(hdr_path, "rb") as f:
            blocks = f.read().decode("latin-1").replace("\r", "").strip().split("\n\n")
        lines = blocks[-1].split("\n")
        status = int(lines[0].split()[1])
        hdr = {}
        for line in lines[1:]:
            if ":" in line:
                k, v = line.split(":", 1)
                hdr[k.strip().lower()] = v.strip()
        if status in (500, 502, 503, 504):
            last_err = f"HTTP {status}"
            time.sleep(3 * (attempt + 1))
            continue
        if status != 206:
            raise Drift(f"HTTP {status} for range {start}-{end}")
        etag = hdr.get("etag", "").strip('"')
        if etag != pin_etag:
            raise Drift(f"ETag drift pinned={pin_etag} got={etag}")
        cr = hdr.get("content-range", "")
        if cr != f"bytes {start}-{end}/{pin_len}":
            raise Drift(f"Content-Range drift want=bytes {start}-{end}/{pin_len} got={cr}")
        with open(body_path, "rb") as f:
            body = f.read()
        if len(body) != want:
            last_err = f"short body {len(body)} != {want}"
            time.sleep(3 * (attempt + 1))
            continue
        return body
    raise Drift(f"range {start}-{end} failed after retries: {last_err}")


def fetch_item(row, items_dir, tmpdir):
    seq, nasa_id, cl, etag, version_id = row["seq"], row["nasa_id"], int(row["content_length"]), row["etag"], row["version_id"]
    done = os.path.join(items_dir, f"{seq}.json")
    if os.path.exists(done):
        with open(done) as f:
            meta = json.load(f)
        ok = (meta["etag"] == etag and meta["content_length"] == cl
              and os.path.getsize(os.path.join(items_dir, f"{seq}.moov")) == meta["moov_size"]
              and os.path.getsize(os.path.join(items_dir, f"{seq}.mdathead")) == meta["mdathead_len"])
        if ok:
            return "cached", meta["moov_size"] + meta["mdathead_len"]
        os.remove(done)
    head_path = os.path.join(items_dir, f"{seq}.head")
    if os.path.exists(head_path):
        with open(head_path, "rb") as f:
            old = f.read()
        if len(old) == 64 and old[4:8] == b"ftyp" and old[:len(REQUIRED_FTYP)] != REQUIRED_FTYP:
            raise Skip("ftyp_not_lavf_isom")
        os.remove(head_path)
    url = medium_url(nasa_id)
    fetched = 0
    # 1) first 64 bytes: ftyp + next box header
    head = range_get(url, 0, 63, cl, etag, tmpdir)
    fetched += len(head)
    if head[:len(REQUIRED_FTYP)] != REQUIRED_FTYP:
        # Not the FFmpeg-muxed profile (e.g. AWS Elemental 'M4V ' renditions):
        # keep the 64-byte head as evidence and skip the moov fetch.
        if head[4:8] != b"ftyp":
            raise Drift("first box is not ftyp")
        tmp = os.path.join(items_dir, f"{seq}.head.part")
        with open(tmp, "wb") as f:
            f.write(head)
        os.replace(tmp, os.path.join(items_dir, f"{seq}.head"))
        raise Skip("ftyp_not_lavf_isom")
    cache = {0: head}

    def header_at(off):
        nonlocal fetched
        for base, data in cache.items():
            if base <= off and off + 16 <= base + len(data):
                return data[off - base:off - base + 16]
            if base <= off and off + 8 <= base + len(data) == cl:
                return data[off - base:]
        data = range_get(url, off, off + 31, cl, etag, tmpdir)
        fetched += len(data)
        cache[off] = data
        return data

    boxes = []
    off = 0
    seen_moov = False
    while off < cl:
        if len(boxes) >= MAX_TOP_BOXES:
            raise Drift("too many top-level boxes")
        h = header_at(off)
        try:
            typ, hlen, size = parse_box_header(h, 0, len(h), file_end=cl - off)
        except BoxError as exc:
            raise Drift(f"bad top-level box at {off}: {exc}")
        if off + size > cl:
            raise Drift(f"top-level box {typ!r} overruns file")
        t = typ.decode("ascii")
        if t == "mdat" and not seen_moov:
            raise Skip("moov_after_mdat")
        if t == "moov":
            if seen_moov:
                raise Drift("two moov boxes")
            seen_moov = True
            if size > MAX_MOOV:
                raise Drift(f"moov too large {size}")
        boxes.append([t, off, size, hlen])
        off += size
    if not seen_moov:
        raise Drift("no moov")
    types = [b[0] for b in boxes]
    if types[0] != "ftyp" or types.count("mdat") != 1:
        raise Drift(f"unexpected top-level layout {types}")
    _t, moov_off, moov_size, _h = boxes[types.index("moov")]
    _t, mdat_off, mdat_size, mdat_hlen = boxes[types.index("mdat")]
    mdat_payload_off = mdat_off + mdat_hlen
    head_len = min(MDAT_HEAD, mdat_size - mdat_hlen)
    # 2) moov (+ mdat head in the same request when mdat follows within 4 KiB)
    if mdat_off >= moov_off + moov_size and mdat_payload_off + head_len - moov_off <= moov_size + MDAT_HEAD:
        blob = range_get(url, moov_off, mdat_payload_off + head_len - 1, cl, etag, tmpdir)
        fetched += len(blob)
        moov = blob[:moov_size]
        mdathead = blob[mdat_payload_off - moov_off:]
    else:
        moov = range_get(url, moov_off, moov_off + moov_size - 1, cl, etag, tmpdir)
        mdathead = range_get(url, mdat_payload_off, mdat_payload_off + head_len - 1, cl, etag, tmpdir) if head_len else b""
        fetched += len(moov) + len(mdathead)
    if moov[4:8] != b"moov" or len(moov) != moov_size or len(mdathead) != head_len:
        raise Drift("moov/mdat-head payload mismatch")
    ftyp = head[:boxes[0][2]] if boxes[0][2] <= len(head) else head
    meta = {
        "seq": seq, "nasa_id": nasa_id, "url": url, "content_length": cl, "etag": etag,
        "version_id": version_id, "boxes": boxes, "ftyp_hex": ftyp.hex(),
        "moov_offset": moov_off, "moov_size": moov_size,
        "moov_sha256": hashlib.sha256(moov).hexdigest(),
        "mdat_payload_offset": mdat_payload_off, "mdathead_len": head_len,
        "mdathead_sha256": hashlib.sha256(mdathead).hexdigest(),
        "bytes_fetched": fetched,
    }
    for suffix, data in ((".moov", moov), (".mdathead", mdathead)):
        tmp = os.path.join(items_dir, f"{seq}{suffix}.part")
        with open(tmp, "wb") as f:
            f.write(data)
        os.replace(tmp, os.path.join(items_dir, f"{seq}{suffix}"))
    tmp = done + ".part"
    with open(tmp, "w") as f:
        json.dump(meta, f, sort_keys=True)
    os.replace(tmp, done)
    return "fetched", fetched


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("sources")
    ap.add_argument("items_dir")
    ap.add_argument("--jobs", type=int, default=6)
    args = ap.parse_args()
    os.makedirs(args.items_dir, exist_ok=True)
    with open(args.sources) as f:
        lines = f.read().rstrip("\n").split("\n")
    cols = lines[0].split("\t")
    rows = [dict(zip(cols, ln.split("\t"))) for ln in lines[1:]]
    skipped_path = os.path.join(os.path.dirname(args.items_dir.rstrip("/")), "skipped.tsv")
    errors, skipped = [], []
    stats = {"cached": 0, "fetched": 0, "bytes": 0}
    with tempfile.TemporaryDirectory(dir=os.path.dirname(args.items_dir.rstrip("/"))) as tmpdir:
        def work(row):
            try:
                return row, fetch_item(row, args.items_dir, tmpdir), None
            except Skip as exc:
                return row, None, ("skip", str(exc))
            except (Drift, OSError, ValueError, BoxError) as exc:
                return row, None, ("error", str(exc))
        with cf.ThreadPoolExecutor(args.jobs) as ex:
            for n, (row, res, err) in enumerate(ex.map(work, rows), 1):
                if err and err[0] == "skip":
                    skipped.append((row["seq"], row["nasa_id"], err[1]))
                elif err:
                    errors.append((row["seq"], row["nasa_id"], err[1]))
                    print(f"ERROR seq={row['seq']} nasa_id={row['nasa_id']}: {err[1]}", flush=True)
                else:
                    stats[res[0]] += 1
                    if res[0] == "fetched":
                        stats["bytes"] += res[1]
                if n % 250 == 0:
                    print(f"progress {n}/{len(rows)} {stats} skipped={len(skipped)} errors={len(errors)}", flush=True)
    with open(skipped_path, "w") as f:
        f.write("seq\tnasa_id\treason\n")
        for s in skipped:
            f.write("\t".join(s) + "\n")
    print(f"done rows={len(rows)} {stats} skipped={len(skipped)} errors={len(errors)}", flush=True)
    if errors:
        for e in errors[:50]:
            print("ERROR", *e, sep="\t")
        sys.exit(1)


if __name__ == "__main__":
    main()
