#!/usr/bin/env python3
"""Snapshot Serengeti S1-11 v2.1 per-image capture times -> one uint32 sample per site x season.

Pure standard library. Subcommands:
  check-license <lila_page.html>     LILA dataset page must state CDLA-Permissive-1.0
  check-zip <zip>                    exact member, sizes, CRC (full streamed read), JSON head
  selftest                           synthetic end-to-end test (build + verify + corruption)
  build --data-root DIR [--zip Z] [--selftest]

The 5.55 GB JSON member is never loaded whole: the top-level "images" array is
streamed out of the zip member with json.JSONDecoder.raw_decode, one image
object at a time, and only file_name / location / datetime (plus the corrupt
flag, counted) are kept.
"""
from __future__ import annotations

import argparse
import calendar
import collections
import io
import json
import os
import re
import shutil
import statistics
import struct
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path

DATASET_ID = "lila_snapshot_serengeti_camera_trap_image_capture_time_s_u32"
SERIES_ID = "capture_time_s_u32"
ZIP_NAME = "SnapshotSerengeti_S1-11_v2_1.json.zip"
MEMBER = "SnapshotSerengeti_S1-11_v2.1.json"
MEMBER_SIZE = 5553481285
MEMBER_CSIZE = 188504428
MEMBER_CRC = 0x22D61CAD
MAX_DROP_FRACTION = 0.01
MIN_MEDIAN_VALUES = 1000
U32_MAX = 2**32 - 1
CHUNK = 1 << 22
LOOKAHEAD = 1 << 16

# S<season>/<site>/<site>_R<roll>/S<season>_<site>_R<roll>_<PREFIX><counter>.JPG
# Season dir is S<n> (S1-S10) or SER_S<n> (S11 uses the SER_ prefix in dir and base name).
# A ' (k)' suffix marks a filesystem copy of the same frame (one occurrence in v2.1).
NAME_RE = re.compile(r"^(SER_|)S(\d{1,2})/([A-Z]\d{2})/\3_R(\d+)/\1S\2_\3_R\4_([A-Z]{4})(\d+)(?: \((\d+)\))?\.JPG$")
DT_RE = re.compile(r"^(\d{4})-(\d{2})-(\d{2}) (\d{2}):(\d{2}):(\d{2})$")
WS_RE = re.compile(r"[ \t\r\n]*")
SEASONS = range(1, 12)


class Fatal(Exception):
    pass


def log(msg: str) -> None:
    print(msg, flush=True)


# --------------------------------------------------------------------------- download checks

def cmd_check_license(path: str) -> None:
    text = Path(path).read_text(encoding="utf-8", errors="replace")
    need = [
        "Community Data License Agreement (permissive variant)",
        "cdla.io/permissive-1-0",
        "SnapshotSerengeti_S1-11_v2_1.json.zip",
    ]
    missing = [n for n in need if n not in text]
    if missing:
        raise Fatal(f"LILA page lacks expected license/resource text: {missing}")
    log("license ok: LILA page states 'Community Data License Agreement (permissive variant)' "
        "(https://cdla.io/permissive-1-0/) and links the combined S1-11 v2.1 JSON")


def cmd_check_zip(path: str) -> None:
    with zipfile.ZipFile(path) as zf:
        infos = zf.infolist()
        names = [i.filename for i in infos]
        if names != [MEMBER]:
            raise Fatal(f"unexpected zip members {names}")
        info = infos[0]
        if (info.file_size, info.compress_size, info.CRC) != (MEMBER_SIZE, MEMBER_CSIZE, MEMBER_CRC):
            raise Fatal(f"member size/csize/crc mismatch: {info.file_size} {info.compress_size} {info.CRC:#x}")
        n = 0
        head = b""
        with zf.open(info) as fh:  # zipfile checks the CRC at end of stream
            while True:
                b = fh.read(1 << 24)
                if not b:
                    break
                if len(head) < 1 << 16:
                    head += b[: (1 << 16) - len(head)]
                n += len(b)
        if n != MEMBER_SIZE:
            raise Fatal(f"member read {n} bytes, expected {MEMBER_SIZE}")
    h = head.decode("utf-8").replace("\r\n", "\n")  # upstream file uses CRLF line ends
    if not h.startswith('{\n "info": {') or '"version": "2.1"' not in h or '"categories": [' not in h:
        raise Fatal("JSON head does not look like the Snapshot Serengeti v2.1 COCO Camera Traps file")
    log(f"zip ok: {MEMBER} {MEMBER_SIZE} bytes, CRC {MEMBER_CRC:#010x} verified by full read; head is info v2.1 + categories")


# --------------------------------------------------------------------------- streaming parse

def iter_images(text_fh):
    """Yield the objects of the top-level "images" array of a COCO-CT JSON stream."""
    dec = json.JSONDecoder()
    buf = ""
    eof = False

    def more() -> bool:
        nonlocal buf, eof
        if eof:
            return False
        chunk = text_fh.read(CHUNK)
        if not chunk:
            eof = True
            return False
        buf += chunk
        return True

    while True:
        i = buf.find('"images"')
        if i >= 0 and len(buf) - i > 64:
            break
        if not more():
            raise Fatal('no "images" key in JSON stream')
    prefix = buf[:i].rstrip()
    if not prefix.endswith(","):
        raise Fatal('"images" is not preceded by another top-level member')
    try:
        head = json.loads(prefix[:-1] + "}")
    except json.JSONDecodeError as exc:
        raise Fatal(f'text before "images" is not a top-level JSON object prefix: {exc}') from exc
    if not isinstance(head, dict) or "info" not in head:
        raise Fatal('"images" is not a top-level key after "info"')
    m = re.compile(r'"images"\s*:\s*\[').match(buf, i)
    if not m:
        raise Fatal('"images" is not followed by an array')
    pos = m.end()
    first = True
    while True:
        if len(buf) - pos < LOOKAHEAD and not eof:
            buf = buf[pos:]
            pos = 0
            more()
        pos = WS_RE.match(buf, pos).end()
        if pos >= len(buf):
            raise Fatal("JSON stream ended inside the images array")
        ch = buf[pos]
        if ch == "]":
            return
        if not first:
            if ch != ",":
                raise Fatal(f"expected ',' or ']' in images array, got {buf[pos:pos + 40]!r}")
            pos = WS_RE.match(buf, pos + 1).end()
        if buf[pos:pos + 1] != "{":
            raise Fatal(f"expected an image object, got {buf[pos:pos + 40]!r}")
        try:
            obj, pos = dec.raw_decode(buf, pos)
        except json.JSONDecodeError as exc:
            raise Fatal(f"bad image object near {buf[pos:pos + 120]!r}: {exc}") from exc
        first = False
        yield obj


def parse_datetime(value):
    """Return (seconds, None) or (None, drop_reason). Seconds may be out of u32 (caller checks)."""
    if value is None:
        return None, "datetime_null"
    if not isinstance(value, str):
        return None, "datetime_not_string"
    if value.strip() == "":
        return None, "datetime_empty"
    m = DT_RE.match(value)
    if not m:
        return None, "datetime_unparseable"
    y, mo, d, hh, mm, ss = (int(g) for g in m.groups())
    if not (1 <= mo <= 12 and 1 <= d <= calendar.monthrange(y, mo)[1] and hh <= 23 and mm <= 59 and ss <= 59):
        return None, "datetime_invalid_field"
    return calendar.timegm((y, mo, d, hh, mm, ss, 0, 0, 0)), None


def delta_class(dd: int) -> str:
    if dd < 0:
        return "negative"
    if dd == 0:
        return "zero"
    if dd < 60:
        return "1_59s"
    if dd < 3600:
        return "60_3599s"
    return "ge_3600s"


def build(data_root: Path, zip_path: Path, selftest: bool = False) -> dict:
    out_dir = data_root / "samples" / DATASET_ID / SERIES_ID
    index_dir = data_root / "index" / DATASET_ID
    filt_dir = data_root / "filtered" / DATASET_ID
    stats = collections.Counter()
    drops = collections.Counter()
    drop_examples = collections.defaultdict(list)
    season_images = collections.Counter()
    season_kept = collections.Counter()
    prefixes = collections.Counter()
    groups: dict[tuple[int, str], list] = collections.defaultdict(list)
    seen_keys: dict[tuple[int, str], set] = collections.defaultdict(set)
    location_mismatch = []
    bad_names = []
    copies = []
    season_dir_prefix = collections.Counter()

    log(f"streaming images from {zip_path}::{MEMBER}")
    with zipfile.ZipFile(zip_path) as zf:
        with zf.open(MEMBER) as raw:
            text_fh = io.TextIOWrapper(raw, encoding="utf-8")
            for n, img in enumerate(iter_images(text_fh)):
                stats["images"] += 1
                if n and n % 1000000 == 0:
                    log(f"  {n} images streamed")
                fn = img.get("file_name")
                m = NAME_RE.match(fn) if isinstance(fn, str) else None
                if not m:
                    bad_names.append(fn)
                    continue
                season, site, roll, prefix, counter = int(m.group(2)), m.group(3), int(m.group(4)), m.group(5), int(m.group(6))
                if season not in SEASONS:
                    bad_names.append(fn)
                    continue
                season_images[season] += 1
                season_dir_prefix[(season, m.group(1))] += 1
                if m.group(7) is not None:
                    # filesystem copy 'NAME (k).JPG' of a frame: dropped, resolved against its base below
                    if img.get("location") != site:
                        location_mismatch.append((fn, img.get("location")))
                    copies.append((season, site, (roll, counter, prefix), fn, img.get("datetime")))
                    continue
                if img.get("location") != site:
                    location_mismatch.append((fn, img.get("location")))
                if img.get("corrupt") is True:
                    stats["corrupt_flag_true"] += 1
                key = (roll, counter, prefix)
                if key in seen_keys[(season, site)]:
                    raise Fatal(f"duplicate image key {fn}")
                seen_keys[(season, site)].add(key)
                ts, reason = parse_datetime(img.get("datetime")) if "datetime" in img else (None, "datetime_missing_key")
                if reason:
                    drops[reason] += 1
                    if len(drop_examples[reason]) < 10:
                        drop_examples[reason].append([fn, img.get("datetime")])
                    continue
                if not (0 <= ts <= U32_MAX):
                    raise Fatal(f"capture time outside uint32 range: {fn} {img.get('datetime')!r} -> {ts}")
                prefixes[prefix] += 1
                season_kept[season] += 1
                groups[(season, site)].append((roll, counter, prefix, ts, n))
    copy_records = []
    for season, site, key, fn, dtv in copies:
        if key not in seen_keys[(season, site)]:
            raise Fatal(f"filesystem copy without its base frame: {fn}")
        base = [r for r in groups[(season, site)] if r[:3] == key]
        base_ts = base[0][3] if base else None
        copy_ts, _ = parse_datetime(dtv)
        copy_records.append({"file_name": fn, "datetime": dtv, "same_time_as_base": copy_ts is not None and copy_ts == base_ts})
    log(f"filesystem copies dropped={len(copy_records)} {copy_records}")
    del seen_keys
    if bad_names:
        raise Fatal(f"{len(bad_names)} file_name values outside the S<season>/<site>/<site>_R<roll>/... pattern, e.g. {bad_names[:10]}")
    if location_mismatch:
        raise Fatal(f"{len(location_mismatch)} images whose location differs from the site directory, e.g. {location_mismatch[:10]}")
    n_images = stats["images"]
    n_drop = sum(drops.values())
    drop_frac = n_drop / n_images if n_images else 1.0
    log(f"images={n_images} dropped(missing/unparseable datetime)={n_drop} ({drop_frac:.5%}) {dict(drops)}")
    if drop_frac > MAX_DROP_FRACTION:
        raise Fatal(f"drop fraction {drop_frac:.4%} exceeds {MAX_DROP_FRACTION:.0%}")

    if out_dir.exists():
        shutil.rmtree(out_dir)
    out_dir.mkdir(parents=True)
    index_dir.mkdir(parents=True, exist_ok=True)
    filt_dir.mkdir(parents=True, exist_ok=True)
    rows = []
    dropped_groups = []
    deltas = collections.Counter()
    source_order_differs = 0
    order_differs_groups = []
    mixed_prefix_rolls = 0
    gmin, gmax = U32_MAX, 0
    for (season, site) in sorted(groups):
        recs = groups[(season, site)]
        ordered = sorted(recs, key=lambda r: (r[0], r[1], r[2]))
        if [r[4] for r in ordered] != sorted(r[4] for r in ordered):
            source_order_differs += 1
            order_differs_groups.append(f"S{season:02d}_{site}")
        by_roll = collections.defaultdict(set)
        for r in ordered:
            by_roll[r[0]].add(r[2])
        mixed_prefix_rolls += sum(1 for v in by_roll.values() if len(v) > 1)
        vals = [r[3] for r in ordered]
        name = f"S{season:02d}_{site}"
        if len(set(vals)) < 2:
            dropped_groups.append({"sample": name, "values": len(vals), "reason": "fewer_than_2_distinct_values"})
            continue
        for a, b in zip(vals, vals[1:]):
            deltas[delta_class(b - a)] += 1
        path = out_dir / f"{name}.bin"
        payload = struct.pack(f"<{len(vals)}I", *vals)
        path.write_bytes(payload)
        vmin, vmax = min(vals), max(vals)
        gmin, gmax = min(gmin, vmin), max(gmax, vmax)
        rows.append({
            "dataset_id": DATASET_ID,
            "series_id": SERIES_ID,
            "sample_id": name,
            "sample_path": str(path.relative_to(data_root)),
            "numeric_kind": "uint",
            "bit_width": 32,
            "endianness": "little",
            "element_size_bytes": 4,
            "sample_size_bytes": len(payload),
            "value_count": len(vals),
            "min": vmin,
            "max": vmax,
            "season": season,
            "location": site,
            "rolls": len(by_roll),
        })
    if not rows:
        raise Fatal("no samples written")
    counts = [r["value_count"] for r in rows]
    med = statistics.median(counts)
    log(f"samples={len(rows)} values={sum(counts)} median={med} min={min(counts)} max={max(counts)} "
        f"dropped_groups={len(dropped_groups)} source_order_differs={source_order_differs} mixed_prefix_rolls={mixed_prefix_rolls}")
    if med < MIN_MEDIAN_VALUES:
        raise Fatal(f"median values per site-season {med} < {MIN_MEDIAN_VALUES}; stop (do not regroup)")
    with open(index_dir / "samples.jsonl", "w", encoding="utf-8") as fh:
        for r in rows:
            fh.write(json.dumps(r, sort_keys=True) + "\n")
    summary = {
        "dataset_id": DATASET_ID,
        "member": MEMBER,
        "images_in_json": n_images,
        "images_dropped": n_drop,
        "drop_fraction": drop_frac,
        "drops_by_reason": dict(drops),
        "filesystem_copies_dropped": copy_records,
        "season_dir_prefix_counts": {f"S{k[0]}:{k[1] or '-'}": v for k, v in sorted(season_dir_prefix.items())},
        "drop_examples": dict(drop_examples),
        "corrupt_flag_true": stats["corrupt_flag_true"],
        "counter_prefixes_kept": dict(prefixes),
        "season_images": {f"S{k}": v for k, v in sorted(season_images.items())},
        "season_kept": {f"S{k}": v for k, v in sorted(season_kept.items())},
        "season_samples": {f"S{k}": sum(1 for r in rows if r["season"] == k) for k in sorted(season_images)},
        "samples": len(rows),
        "values": sum(counts),
        "total_size_bytes": sum(r["sample_size_bytes"] for r in rows),
        "median_values": med,
        "min_values": min(counts),
        "max_values": max(counts),
        "value_min": gmin,
        "value_max": gmax,
        "dropped_groups": dropped_groups,
        "consecutive_delta_classes": dict(deltas),
        "groups_source_order_differs_from_counter_order": source_order_differs,
        "groups_source_order_differs_names": order_differs_groups,
        "rolls_with_mixed_counter_prefix": mixed_prefix_rolls,
    }
    (filt_dir / "ingest_stats.json").write_text(json.dumps(summary, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    log(json.dumps({k: v for k, v in summary.items() if k not in ("drop_examples", "dropped_groups")}, sort_keys=True))
    return summary


# --------------------------------------------------------------------------- self-test

def _synthetic_images():
    import datetime as _dt

    def stamp(base, sec):
        return (base + _dt.timedelta(seconds=sec)).strftime("%Y-%m-%d %H:%M:%S")

    imgs = []

    def add(season, site, roll, prefix, counter, dt, copy="", **extra):
        sp = "SER_" if season == 11 else ""  # upstream S11 names are SER_S11/...
        d = {
            "id": f"{sp}S{season}/{site}/{site}_R{roll}/{sp}S{season}_{site}_R{roll}_{prefix}{counter:04d}{copy}",
            "file_name": f"{sp}S{season}/{site}/{site}_R{roll}/{sp}S{season}_{site}_R{roll}_{prefix}{counter:04d}{copy}.JPG",
            "frame_num": 1,
            "seq_id": f"SER_S{season}#{site}#{roll}#{counter}",
            "width": 2048,
            "height": 1536,
            "corrupt": False,
            "location": site,
            "seq_num_frames": 3,
        }
        d.update(extra)
        if dt is not _MISSING:
            d["datetime"] = dt
        imgs.append(d)

    base = _dt.datetime(2010, 7, 18, 16, 26, 14)
    # A: S1/B04, rolls 1, 2, 10 (numeric roll order), bursts of 3, one clock reset; R10 uses IMAG
    sec = 0
    for roll, prefix, n in ((1, "PICT", 500), (2, "PICT", 400), (10, "IMAG", 300)):
        for c in range(1, n + 1):
            if c % 3 == 1:
                sec += 37 + (c * 7919) % 5000
            dt = stamp(base, sec)
            if roll == 2 and c == 50:
                dt = stamp(base, sec - 86400 * 400)  # wrong-year glitch kept
            add(1, "B04", roll, prefix, c, dt)
    # drop cases inside A
    add(1, "B04", 2, "PICT", 401, "")
    add(1, "B04", 2, "PICT", 402, None)
    add(1, "B04", 2, "PICT", 403, _MISSING)
    add(1, "B04", 2, "PICT", 404, "2010-13-01 00:00:00")
    # B: S10/C05 1100 values, ends at the uint32 maximum
    for c in range(1, 1100):
        add(10, "C05", 1, "PICT", c, stamp(_dt.datetime(2015, 1, 1), c * 61 // 3 * 3))
    add(10, "C05", 1, "PICT", 1100, "2106-02-07 06:28:15")
    # C: constant (dropped), D: tiny kept
    for c in range(1, 4):
        add(2, "D01", 1, "PICT", c, "2011-02-22 00:05:46")
    for c in range(1, 6):
        add(11, "E02", 3, "IMAG", c, stamp(base, c * 1000))
        if c == 3:
            add(11, "E02", 3, "IMAG", c, stamp(base, c * 1000), copy=" (2)")  # filesystem copy, dropped
    # source order shuffled for group A rolls (counter order must be restored)
    a = [i for i in imgs if i["location"] == "B04"]
    rest = [i for i in imgs if i["location"] != "B04"]
    a = a[500:] + a[:500]
    return a + rest


_MISSING = object()


def _write_synthetic_zip(path: Path, images) -> None:
    doc = {
        "info": {"version": "2.1", "description": "synthetic", "date_created": "2019", "contributor": "selftest"},
        "categories": [{"id": 0, "name": "empty"}, {"id": 1, "name": "human"}],
        "images": images,
        "annotations": [{"id": "x", "image_id": images[0]["id"], "category_id": 0}],
    }
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr(MEMBER, json.dumps(doc, indent=1).replace("\n", "\r\n"))  # CRLF like upstream


def cmd_selftest() -> None:
    global CHUNK, LOOKAHEAD
    here = Path(__file__).resolve().parent
    verify_py = here / "verify_serengeti_times.py"
    old_chunk, old_look = CHUNK, LOOKAHEAD
    CHUNK, LOOKAHEAD = 4093, 1500  # force many buffer refills mid-object
    try:
        with tempfile.TemporaryDirectory(prefix="serengeti_selftest_") as td:
            root = Path(td)
            zpath = root / ZIP_NAME
            _write_synthetic_zip(zpath, _synthetic_images())
            s = build(root, zpath, selftest=True)
            assert s["images_in_json"] == 2313, s["images_in_json"]
            assert [c["same_time_as_base"] for c in s["filesystem_copies_dropped"]] == [True], s["filesystem_copies_dropped"]
            assert s["season_dir_prefix_counts"]["S11:SER_"] == 6, s["season_dir_prefix_counts"]
            e = (root / "samples" / DATASET_ID / SERIES_ID / "S11_E02.bin").read_bytes()
            assert len(e) == 20, len(e)
            assert s["images_dropped"] == 4 and s["drops_by_reason"] == {
                "datetime_empty": 1, "datetime_null": 1, "datetime_missing_key": 1, "datetime_invalid_field": 1}, s["drops_by_reason"]
            assert s["samples"] == 3 and [g["sample"] for g in s["dropped_groups"]] == ["S02_D01"], s
            assert s["groups_source_order_differs_from_counter_order"] == 1, s
            assert s["value_max"] == U32_MAX, s["value_max"]
            a = (root / "samples" / DATASET_ID / SERIES_ID / "S01_B04.bin").read_bytes()
            vals = struct.unpack(f"<{len(a) // 4}I", a)
            assert len(vals) == 1200
            assert vals[0] == calendar.timegm((2010, 7, 18, 16, 26, 14 + 37 + 7919 % 5000, 0, 0, 0))
            assert sum(1 for x, y in zip(vals, vals[1:]) if y < x) >= 1  # glitch kept in place
            assert s["consecutive_delta_classes"]["zero"] > 700
            # verify accepts the clean output
            cmd = [sys.executable, "-I", str(verify_py), "--data-root", str(root), "--zip", str(zpath), "--selftest"]
            subprocess.run(cmd, check=True, stdout=subprocess.DEVNULL)
            # verify rejects a corrupted sample
            p = root / "samples" / DATASET_ID / SERIES_ID / "S10_C05.bin"
            b = bytearray(p.read_bytes())
            b[40] ^= 1
            p.write_bytes(bytes(b))
            r = subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            assert r.returncode != 0, "verify accepted a corrupted sample"
            # out-of-range timestamp is fatal
            imgs = _synthetic_images()
            imgs[-1]["datetime"] = "2106-02-07 06:28:16"
            _write_synthetic_zip(zpath, imgs)
            try:
                build(root, zpath, selftest=True)
            except Fatal as exc:
                assert "uint32" in str(exc)
            else:
                raise AssertionError("out-of-range timestamp was not fatal")
            # unknown file_name layout is fatal
            imgs = _synthetic_images()
            imgs[3]["file_name"] = "S1/B04/B04_R1/odd.JPG"
            _write_synthetic_zip(zpath, imgs)
            try:
                build(root, zpath, selftest=True)
            except Fatal as exc:
                assert "pattern" in str(exc)
            else:
                raise AssertionError("bad file_name was not fatal")
            # SER_ prefix must agree between season dir and base name
            imgs = _synthetic_images()
            imgs[-1]["file_name"] = imgs[-1]["file_name"].replace("/SER_S11_", "/S11_")
            _write_synthetic_zip(zpath, imgs)
            try:
                build(root, zpath, selftest=True)
            except Fatal as exc:
                assert "pattern" in str(exc)
            else:
                raise AssertionError("inconsistent SER_ prefix was not fatal")
            # a filesystem copy whose base frame is absent is fatal
            imgs = [i for i in _synthetic_images() if not i["file_name"].endswith("_IMAG0003.JPG") or "E02" not in i["file_name"]]
            _write_synthetic_zip(zpath, imgs)
            try:
                build(root, zpath, selftest=True)
            except Fatal as exc:
                assert "copy" in str(exc)
            else:
                raise AssertionError("orphan filesystem copy was not fatal")
    finally:
        CHUNK, LOOKAHEAD = old_chunk, old_look
    log("selftest ok: streaming parse with tiny buffers, numeric roll/counter order, PICT+IMAG, SER_S11 names, copy drop, drop policy, "
        "constant-group drop, u32 bounds, verify acceptance and corruption detection")


def main() -> int:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("check-license"); p.add_argument("html")
    p = sub.add_parser("check-zip"); p.add_argument("zip")
    sub.add_parser("selftest")
    p = sub.add_parser("build"); p.add_argument("--data-root", required=True); p.add_argument("--zip")
    args = ap.parse_args()
    try:
        if args.cmd == "check-license":
            cmd_check_license(args.html)
        elif args.cmd == "check-zip":
            cmd_check_zip(args.zip)
        elif args.cmd == "selftest":
            cmd_selftest()
        elif args.cmd == "build":
            root = Path(args.data_root)
            z = Path(args.zip) if args.zip else root / "downloads" / DATASET_ID / ZIP_NAME
            build(root, z)
    except Fatal as exc:
        print(f"FATAL: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
