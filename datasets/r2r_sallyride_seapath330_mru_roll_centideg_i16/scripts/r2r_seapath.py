#!/usr/bin/env python3
"""R/V Sally Ride Kongsberg Seapath 330+ MRU roll recipe helper.

The R2R 'Seapath 330+ MRU' raw logs (format 100185) are hex text: the logger
wrote the Seapath's Kongsberg EM binary attitude output (10-byte frames,
Kongsberg EM datagram formats doc 850-160692, section 'EM Attitude input
format') as lowercase hex, 84 hex characters (42 bytes, 4.2 frames) per line.
Lines are NOT aligned to frames.

Frame layout (little-endian, two's complement):
  byte 0   sync 1 / sensor status: 0x90 valid full accuracy, 0x91-0x99 valid
           reduced accuracy, 0x9A-0x9F non-valid (normal operation),
           0xA0-0xAF sensor error
  byte 1   sync 2 = 0x90
  bytes 2-3 roll   int16, 0.01 deg, positive port side up
  bytes 4-5 pitch  int16, 0.01 deg, positive bow up
  bytes 6-7 heave  int16, 1 cm, positive up
  bytes 8-9 heading uint16, 0.01 deg, 0..35999

Subcommands
  check     validate downloaded bags (bag-info license/device/format, file-info
            vs pinned members.tsv, size + md5 of every member)
  build     stream each bag ('r|gz', nothing extracted), decode every member
            with the bulk parser, apply the pinned day-selection rule, write
            roll as little-endian int16
  verify    re-derive every member with an independent per-frame parser and
            compare bytes, index rows, degeneracy and manifest totals
  selftest  exercise both parsers on a synthetic log

Pure standard library.
"""
from __future__ import annotations

import argparse
import array
import binascii
import hashlib
import json
import os
import re
import struct
import sys
import tarfile
import tomllib
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

DATASET_ID = "r2r_sallyride_seapath330_mru_roll_centideg_i16"
SERIES_ID = "sallyride_seapath330_mru_roll_centideg_i16"
LICENSES = {"Creative Commons - Public Domain Mark 1.0"}
DEVICE_MODEL = "Kongsberg Seapath 330+"
FORMAT_ID = "100185"
MEMBER_RE = re.compile(r"^data/seapath-mru_\d{14}\.raw$")
DAY_RE = re.compile(r"^data/seapath-mru_\d{8}000000\.raw$")

# --- pinned decoding / selection rule (shared by build and verify) ---------
SYNC2 = 0x90
STATUS_MIN, STATUS_MAX = 0x90, 0xAF      # any sync-1/status byte the format allows
VALID_STATUS_MAX = 0x99                  # 0x90..0x99 valid; 0x9A..0xAF non-valid -> dropped
MAX_ABS_ROLL = 9000                      # |roll| > 90.00 deg is physically impossible -> frame garbage
MAX_ABS_PITCH = 9000
# Heave is deliberately NOT range-checked: it is not emitted, and during
# reduced-accuracy episodes the Seapath heave filter can drift past -9.99 m
# while roll/pitch/heading stay valid (seen in SR1812 2018-08-29).
MAX_HEADING = 35999                      # format valid range 0..359.99 deg
MIN_KEPT_FRAMES = 400_000                # >= 92.6 % of the nominal 432,000 frames (5 Hz x 86,400 s)
MIN_STD_CENTIDEG = 50                    # daily roll population std >= 0.50 deg (at-sea rule)
MAX_LOSS_FRACTION = 0.01                 # dropped frames + garbled bytes/10 <= 1 % of kept frames
HEX_LINE_RE = re.compile(rb"(?:[0-9A-Fa-f]{2})+")


# ----------------------------------------------------------------------------
# paths and tables


def data_root(repo_root: Path, data_dir: str) -> Path:
    p = Path(data_dir)
    return p if p.is_absolute() else repo_root / p


def read_tsv(path: Path) -> list[dict]:
    lines = path.read_text().splitlines()
    head = lines[0].split("\t")
    return [dict(zip(head, line.split("\t"))) for line in lines[1:] if line.strip()]


def load_tables(recipe_dir: Path):
    sources = read_tsv(recipe_dir / "sources.tsv")
    members = read_tsv(recipe_dir / "members.tsv")
    by_cruise: dict[str, list[dict]] = {}
    for m in members:
        by_cruise.setdefault(m["cruise_id"], []).append(m)
    for s in sources:
        ms = by_cruise[s["cruise_id"]]
        oxum_bytes, oxum_n = (int(x) for x in s["payload_oxum"].split("."))
        assert len(ms) == int(s["member_count"]) == oxum_n, s["cruise_id"]
        assert sum(int(m["size_bytes"]) for m in ms) == oxum_bytes, s["cruise_id"]
    return sources, by_cruise


def bag_path(root: Path, src: dict) -> Path:
    return root / "downloads" / DATASET_ID / f"{src['cruise_id']}_{src['fileset_id']}_ins.tar.gz"


def sample_rel(src: dict, member_path: str) -> str:
    stem = Path(member_path).name.removesuffix(".raw")
    return f"samples/{DATASET_ID}/{SERIES_ID}/{src['cruise_id']}__{stem}.i16le.bin"


def to_le_bytes(arr: array.array) -> bytes:
    if sys.byteorder != "little":
        arr = array.array(arr.typecode, arr)
        arr.byteswap()
    return arr.tobytes()


# ----------------------------------------------------------------------------
# bag streaming


def iter_bag(path: Path, src: dict, members: list[dict]):
    """Yield (member_row, payload) for every data member after checking
    bag-info, file-info, sizes and md5 against the pinned tables."""
    expected = {m["member_path"]: m for m in members}
    prefix = f"{src['cruise_id']}/{src['fileset_id']}/"
    seen_info = seen_fileinfo = False
    seen: set[str] = set()
    with tarfile.open(path, mode="r|gz") as tf:
        for ti in tf:
            if not ti.name.startswith(prefix):
                raise SystemExit(f"{path.name}: unexpected member {ti.name}")
            rel = ti.name[len(prefix):]
            if ti.isdir():
                continue
            if not ti.isfile():
                raise SystemExit(f"{path.name}: non-regular member {ti.name}")
            payload = tf.extractfile(ti).read()
            if rel == "bag-info.txt":
                info = dict(l.split(": ", 1) for l in payload.decode("utf-8").splitlines() if ": " in l)
                checks = {
                    "license": info.get("R2R-License", "") in LICENSES,
                    "device": info.get("R2R-DeviceModel") == DEVICE_MODEL,
                    "format": info.get("R2R-FormatID") == FORMAT_ID,
                    "type": info.get("R2R-DeviceType") == "ins",
                    "cruise": info.get("R2R-CruiseID") == src["cruise_id"],
                    "fileset": info.get("R2R-FilesetID") == src["fileset_id"],
                    "raw": info.get("R2R-ProcessType", "").startswith("0"),
                    "oxum": info.get("Payload-Oxum") == src["payload_oxum"],
                }
                bad = [k for k, ok in checks.items() if not ok]
                if bad:
                    raise SystemExit(f"{path.name}: bag-info check failed {bad}: {info}")
                seen_info = True
            elif rel == "file-info.txt":
                listed = {}
                for line in payload.decode("utf-8").splitlines():
                    if line.strip():
                        _fid, md5, p, size = line.split("\t")
                        listed[p] = (int(size), md5)
                want = {p: (int(m["size_bytes"]), m["md5"]) for p, m in expected.items()}
                if listed != want:
                    raise SystemExit(f"{path.name}: file-info.txt differs from pinned members.tsv")
                seen_fileinfo = True
            elif rel.startswith("data/"):
                if not (seen_info and seen_fileinfo):
                    raise SystemExit(f"{path.name}: data member before bag-info/file-info")
                if not MEMBER_RE.match(rel) or rel not in expected:
                    raise SystemExit(f"{path.name}: unexpected data member {rel}")
                m = expected[rel]
                if len(payload) != int(m["size_bytes"]):
                    raise SystemExit(f"{path.name}: size mismatch {rel}")
                if hashlib.md5(payload).hexdigest() != m["md5"]:
                    raise SystemExit(f"{path.name}: md5 mismatch {rel}")
                seen.add(rel)
                yield m, payload
    if seen != set(expected):
        raise SystemExit(f"{path.name}: missing members {sorted(set(expected) - seen)}")


# ----------------------------------------------------------------------------
# build-side parser (bulk slicing)
#
# Grammar shared with the verify parser:
#  * the member is split on b"\n"; empty lines are ignored; a non-empty line is
#    'good' iff it is an even number of [0-9A-Fa-f] characters; any other line
#    is discarded and breaks the byte stream into separate segments
#  * each segment is the concatenation of the decoded good lines
#  * walker: in SEARCH mode it looks for the smallest offset q such that
#    framed(q) and framed(q+10) both hold (two consecutive complete frames);
#    fewer than 20 bytes left ends the segment. In SYNC mode the next frame at
#    p is accepted iff framed(p); otherwise the walker returns to SEARCH at p.
#    framed(q) := q+10 <= len and seg[q+1] == 0x90 and 0x90 <= seg[q] <= 0xAF
#  * accepted frames with status > 0x99 are dropped (non-valid); frames with
#    |roll| > 9000, |pitch| > 9000 or heading > 35999 are (heave unchecked)
#    dropped (out of range / slip garbage). Remaining roll values are kept in
#    order. Nothing is imputed.

STATUS_BYTES = bytes(range(STATUS_MIN, STATUS_MAX + 1))


def _segments_bulk(payload: bytes):
    segs, cur, bad_lines, bad_chars = [], [], 0, 0
    for line in payload.split(b"\n"):
        if not line:
            continue
        try:
            cur.append(binascii.unhexlify(line))
        except (binascii.Error, ValueError):
            bad_lines += 1
            bad_chars += len(line)
            if cur:
                segs.append(b"".join(cur))
                cur = []
    if cur:
        segs.append(b"".join(cur))
    return segs, bad_lines, bad_chars


def _framed(seg: bytes, q: int) -> bool:
    return q + 10 <= len(seg) and seg[q + 1] == SYNC2 and STATUS_MIN <= seg[q] <= STATUS_MAX


def _search_bulk(seg: bytes, p: int) -> int:
    n = len(seg)
    k = p + 1
    while True:
        k = seg.find(b"\x90", k)
        if k < 0 or k - 1 + 20 > n:
            return -1
        q = k - 1
        if _framed(seg, q) and _framed(seg, q + 10):
            return q
        k += 1


def parse_bulk(payload: bytes):
    """Return (roll array('h'), stats)."""
    roll_out = array.array("h")
    st = {"bad_lines": 0, "bad_line_chars": 0, "segments": 0, "frames": 0, "invalid_status": 0,
          "out_of_range": 0, "skipped_bytes": 0, "resyncs": 0, "reduced_accuracy": 0}
    segs, st["bad_lines"], st["bad_line_chars"] = _segments_bulk(payload)
    st["segments"] = len(segs)
    for seg in segs:
        n = len(seg)
        p = 0
        while True:
            q = _search_bulk(seg, p)
            if q < 0:
                st["skipped_bytes"] += n - p
                break
            st["skipped_bytes"] += q - p
            if p != 0 or q != 0:
                st["resyncs"] += 1
            m = (n - q) // 10
            s2 = seg[q + 1: q + 10 * m: 10]
            run = m - len(s2.lstrip(b"\x90"))
            s1 = seg[q: q + 10 * run: 10]
            run = run - len(s1.lstrip(STATUS_BYTES))
            chunk = seg[q: q + 10 * run]
            a = array.array("h", chunk)
            h = array.array("H", chunk)
            if sys.byteorder != "little":
                a.byteswap()
                h.byteswap()
            roll, pitch, hdg = a[1::5], a[2::5], h[4::5]
            status = chunk[0::10]
            st["frames"] += run
            st["reduced_accuracy"] += len(status) - len(status.translate(None, bytes(range(0x91, 0x9A))))
            if (run and max(status) <= VALID_STATUS_MAX and -MAX_ABS_ROLL <= min(roll) and max(roll) <= MAX_ABS_ROLL
                    and -MAX_ABS_PITCH <= min(pitch) and max(pitch) <= MAX_ABS_PITCH
                    and max(hdg) <= MAX_HEADING):
                roll_out.extend(roll)
            else:
                for i in range(run):
                    if status[i] > VALID_STATUS_MAX:
                        st["invalid_status"] += 1
                    elif (abs(roll[i]) > MAX_ABS_ROLL or abs(pitch[i]) > MAX_ABS_PITCH
                          or hdg[i] > MAX_HEADING):
                        st["out_of_range"] += 1
                    else:
                        roll_out.append(roll[i])
            p = q + 10 * run
            if run == m:  # fewer than 10 bytes left
                st["skipped_bytes"] += n - p
                break
    st["kept"] = len(roll_out)
    return roll_out, st


def std_ok(values) -> tuple[bool, float]:
    """Exact integer test pstdev >= MIN_STD_CENTIDEG, plus the float std for logs."""
    n = len(values)
    if n == 0:
        return False, 0.0
    s1 = sum(values)
    s2 = sum(v * v for v in values)
    num = n * s2 - s1 * s1            # = n^2 * variance
    return num >= MIN_STD_CENTIDEG ** 2 * n * n, (num ** 0.5) / n


def decide(member_path: str, kept: int, loss_units: int, std_pass: bool) -> str:
    if not DAY_RE.match(member_path):
        return "not_midnight_start_file"
    if kept < MIN_KEPT_FRAMES:
        return "partial_day_too_few_frames"
    if 5 * loss_units > kept:  # loss (in 1/20 frame units) above 1 % of kept frames
        return "garbled_over_1pct"
    if not std_pass:
        return "calm_or_in_port_std_below_0p50deg"
    return "kept"


def loss_of(st: dict) -> int:
    """Lost material in units of 1/20 frame: dropped frames (x20), unframed decoded
    bytes (x2, 10 bytes per frame), discarded hex characters (x1, 20 per frame)."""
    return 20 * (st["invalid_status"] + st["out_of_range"]) + 2 * st["skipped_bytes"] + st["bad_line_chars"]


def build_cruise(args):
    root, recipe_dir, cruise = args
    sources, by_cruise = load_tables(recipe_dir)
    src = next(s for s in sources if s["cruise_id"] == cruise)
    out = []
    for m, payload in iter_bag(bag_path(root, src), src, by_cruise[cruise]):
        roll, st = parse_bulk(payload)
        ok, std = std_ok(roll)
        reason = decide(m["member_path"], st["kept"], loss_of(st), ok)
        row = {"cruise_id": cruise, "fileset_id": src["fileset_id"], "member_path": m["member_path"],
               "member_md5": m["md5"], "member_size_bytes": int(m["size_bytes"]), "decision": reason,
               "roll_std_centideg": round(std, 3), **st}
        if roll:
            row.update({"min": min(roll), "max": max(roll)})
        if reason == "kept":
            raw = to_le_bytes(roll)
            rel = sample_rel(src, m["member_path"])
            dst = root / rel
            dst.parent.mkdir(parents=True, exist_ok=True)
            tmp = dst.with_suffix(".part")
            tmp.write_bytes(raw)
            os.replace(tmp, dst)
            row.update({"sample_path": rel, "value_count": len(roll), "sample_size_bytes": len(raw),
                        "sha256": hashlib.sha256(raw).hexdigest(), "distinct": len(set(roll))})
        out.append(row)
        print(f"{cruise} {m['member_path']} {reason} kept={st['kept']} std={std / 100:.3f}deg "
              f"bad_lines={st['bad_lines']} skipped={st['skipped_bytes']} inval={st['invalid_status']} "
              f"oor={st['out_of_range']}", flush=True)
    return out


def cmd_build(a):
    repo, recipe = Path(a.repo_root), Path(a.recipe_dir)
    root = data_root(repo, a.data_dir)
    sources, _ = load_tables(recipe)
    sample_dir = root / "samples" / DATASET_ID / SERIES_ID
    if sample_dir.exists():
        for f in sample_dir.iterdir():
            f.unlink()
    jobs = [(root, recipe, s["cruise_id"]) for s in sources]
    with ProcessPoolExecutor(max_workers=min(len(jobs), os.cpu_count() or 1)) as ex:
        results = [r for rows in ex.map(build_cruise, jobs) for r in rows]
    results.sort(key=lambda r: (r["cruise_id"], r["member_path"]))
    fdir = root / "filtered" / DATASET_ID
    fdir.mkdir(parents=True, exist_ok=True)
    with open(fdir / "member_stats.jsonl", "w") as fh:
        for r in results:
            fh.write(json.dumps(r, sort_keys=True) + "\n")
    kept = [r for r in results if "sample_path" in r]
    idir = root / "index" / DATASET_ID
    idir.mkdir(parents=True, exist_ok=True)
    with open(idir / "samples.jsonl", "w") as fh:
        for r in kept:
            fh.write(json.dumps({
                "dataset_id": DATASET_ID, "series_id": SERIES_ID, "sample_path": r["sample_path"],
                "numeric_kind": "int", "bit_width": 16, "endianness": "little",
                "element_size_bytes": 2, "sample_size_bytes": r["sample_size_bytes"],
                "value_count": r["value_count"], "cruise_id": r["cruise_id"], "fileset_id": r["fileset_id"],
                "source_member": r["member_path"], "source_member_md5": r["member_md5"],
                "frames_decoded": r["frames"], "frames_dropped_invalid_status": r["invalid_status"],
                "frames_dropped_out_of_range": r["out_of_range"], "garbled_bytes_skipped": r["skipped_bytes"],
                "bad_hex_lines": r["bad_lines"], "roll_std_centideg": r["roll_std_centideg"],
                "min": r["min"], "max": r["max"], "sha256": r["sha256"],
            }, sort_keys=True) + "\n")
    decisions: dict[str, int] = {}
    for r in results:
        decisions[r["decision"]] = decisions.get(r["decision"], 0) + 1
    print(f"members={len(results)} kept={len(kept)} values={sum(r['value_count'] for r in kept)} "
          f"bytes={sum(r['sample_size_bytes'] for r in kept)} decisions={decisions} "
          f"dropped_frames_in_kept={sum(r['invalid_status'] + r['out_of_range'] for r in kept)} "
          f"skipped_bytes_in_kept={sum(r['skipped_bytes'] for r in kept)}")


# ----------------------------------------------------------------------------
# verify-side parser (independent: regex line check, per-frame struct walk)

_FRAME = struct.Struct("<BBhhhH")


def parse_frames(payload: bytes):
    """Independent re-implementation of the same grammar.
    Returns (roll list, dropped frames, unframed bytes, discarded hex chars)."""
    segs, cur, bad_chars = [], bytearray(), 0
    for line in payload.split(b"\n"):
        if len(line) == 0:
            continue
        if HEX_LINE_RE.fullmatch(line):
            cur += bytes.fromhex(line.decode("ascii"))
        else:
            bad_chars += len(line)
            if cur:
                segs.append(bytes(cur))
                cur = bytearray()
    if cur:
        segs.append(bytes(cur))
    roll = []
    dropped = 0
    skipped = 0
    unpack = _FRAME.unpack_from
    for seg in segs:
        n = len(seg)

        def framed(q):
            if q + 10 > n:
                return False
            s1, s2 = seg[q], seg[q + 1]
            return s2 == 0x90 and 0x90 <= s1 <= 0xAF

        p = 0
        synced = False
        while True:
            if synced:
                if framed(p):
                    s1, _s2, r, pt, hv, hd = unpack(seg, p)
                    p += 10
                    if s1 > 0x99 or not (-9000 <= r <= 9000 and -9000 <= pt <= 9000 and 0 <= hd <= 35999):
                        dropped += 1
                    else:
                        roll.append(r)
                    continue
                synced = False
                if p + 10 > n:
                    skipped += n - p
                    break
            q = p
            found = False
            while q + 20 <= n:
                if framed(q) and framed(q + 10):
                    found = True
                    break
                q += 1
            if not found:
                skipped += n - p
                break
            skipped += q - p
            p = q
            synced = True
    return roll, dropped, skipped, bad_chars


DAY_NAME_RE = re.compile(r"seapath-mru_[0-9]{8}000000[.]raw")


def verify_cruise(args):
    root, recipe_dir, cruise = args
    sources, by_cruise = load_tables(recipe_dir)
    src = next(s for s in sources if s["cruise_id"] == cruise)
    out = []
    for m, payload in iter_bag(bag_path(root, src), src, by_cruise[cruise]):
        roll, dropped, skipped, bad_chars = parse_frames(payload)
        n = len(roll)
        midnight = DAY_NAME_RE.fullmatch(Path(m["member_path"]).name) is not None
        loss_frames = dropped + skipped / 10.0 + bad_chars / 20.0
        row = {"cruise_id": cruise, "member_path": m["member_path"], "n": n, "dropped": dropped,
               "skipped": skipped, "bad_chars": bad_chars}
        keep = False
        if midnight and n >= 400_000 and loss_frames <= 0.01 * n:
            mean = sum(roll) / n
            std = (sum((v - mean) ** 2 for v in roll) / n) ** 0.5
            row["std"] = std
            # exact integer form of std >= 50 centideg (avoids float edge cases)
            s1 = sum(roll)
            s2 = sum(v * v for v in roll)
            keep = (n * s2 - s1 * s1) >= 2500 * n * n
        if keep:
            raw = to_le_bytes(array.array("h", roll))
            row.update({"keep": True, "sha256": hashlib.sha256(raw).hexdigest(), "size": len(raw),
                        "sample_path": sample_rel(src, m["member_path"]), "min": min(roll), "max": max(roll),
                        "distinct": len(set(roll))})
        out.append(row)
        print(f"verify {cruise} {m['member_path']} n={n} dropped={dropped} skipped={skipped} "
              f"bad_chars={bad_chars} keep={keep}", flush=True)
    return out


def cmd_verify(a):
    repo, recipe = Path(a.repo_root), Path(a.recipe_dir)
    root = data_root(repo, a.data_dir)
    sources, _ = load_tables(recipe)
    manifest = tomllib.loads((recipe / "manifest.toml").read_text())
    stats = {}
    for l in (root / "filtered" / DATASET_ID / "member_stats.jsonl").read_text().splitlines():
        if l.strip():
            r = json.loads(l)
            stats[(r["cruise_id"], r["member_path"])] = r
    jobs = [(root, recipe, s["cruise_id"]) for s in sources]
    with ProcessPoolExecutor(max_workers=min(len(jobs), os.cpu_count() or 1)) as ex:
        results = [r for rows in ex.map(verify_cruise, jobs) for r in rows]
    errors = []
    expected = {}
    for r in results:
        bs = stats.get((r["cruise_id"], r["member_path"]))
        if bs is None:
            errors.append(f"{r['member_path']}: missing from member_stats.jsonl")
        elif (bs["kept"], bs["invalid_status"] + bs["out_of_range"], bs["skipped_bytes"], bs["bad_line_chars"]) != (
                r["n"], r["dropped"], r["skipped"], r["bad_chars"]):
            errors.append(f"{r['cruise_id']} {r['member_path']}: build/verify counts differ "
                          f"build={bs['kept']}/{bs['invalid_status'] + bs['out_of_range']}/{bs['skipped_bytes']}/"
                          f"{bs['bad_line_chars']} verify={r['n']}/{r['dropped']}/{r['skipped']}/{r['bad_chars']}")
        if r.get("keep"):
            expected[r["sample_path"]] = r
    rows = [json.loads(l) for l in (root / "index" / DATASET_ID / "samples.jsonl").read_text().splitlines() if l.strip()]
    indexed = {r["sample_path"]: r for r in rows}
    if len(indexed) != len(rows):
        errors.append("duplicate sample_path rows in index")
    if set(indexed) != set(expected):
        errors.append(f"index/sample set differs: extra={sorted(set(indexed) - set(expected))[:5]} "
                      f"missing={sorted(set(expected) - set(indexed))[:5]}")
    sdir = root / "samples" / DATASET_ID / SERIES_ID
    on_disk = {f"samples/{DATASET_ID}/{SERIES_ID}/{p.name}" for p in sdir.iterdir()} if sdir.exists() else set()
    if on_disk != set(expected):
        errors.append("files on disk differ from re-derived sample set")
    hashes = set()
    for rel, e in expected.items():
        p = root / rel
        if not p.exists():
            continue
        raw = p.read_bytes()
        h = hashlib.sha256(raw).hexdigest()
        if h != e["sha256"] or len(raw) != e["size"]:
            errors.append(f"{rel}: bytes differ from independent re-derivation")
        ix = indexed.get(rel, {})
        for k, v in (("dataset_id", DATASET_ID), ("series_id", SERIES_ID), ("numeric_kind", "int"),
                     ("bit_width", 16), ("endianness", "little"), ("element_size_bytes", 2),
                     ("sample_size_bytes", len(raw)), ("value_count", len(raw) // 2), ("sha256", h),
                     ("min", e["min"]), ("max", e["max"])):
            if ix.get(k) != v:
                errors.append(f"{rel}: index {k}={ix.get(k)!r} expected {v!r}")
        if e["distinct"] < 200 or e["std"] < 50 or e["max"] - e["min"] <= 256:
            errors.append(f"{rel}: degenerate roll series distinct={e['distinct']} std={e['std']:.1f} "
                          f"range={e['min']}..{e['max']}")
        if h in hashes:
            errors.append(f"{rel}: duplicate sample content")
        hashes.add(h)
    series = [s for s in manifest["series"] if s["id"] == SERIES_ID]
    total = sum(e["size"] for e in expected.values())
    if len(series) != 1 or len(manifest["series"]) != 1:
        errors.append("manifest must declare exactly one (roll) series")
    else:
        s = series[0]
        if s["sample_count"] != len(expected) or s["total_size_bytes"] != total:
            errors.append(f"manifest totals sample_count={s['sample_count']} total_size_bytes={s['total_size_bytes']} "
                          f"!= realized {len(expected)} / {total}")
    if total > 1_000_000_000:
        errors.append("primary output exceeds 1 GB")
    cruises = {e["sample_path"].split("/")[-1].split("__")[0] for e in expected.values()}
    missing_cruises = sorted({s["cruise_id"] for s in sources} - cruises)
    values = sum(e["size"] // 2 for e in expected.values())
    sizes = sorted(e["size"] // 2 for e in expected.values())
    median = sizes[len(sizes) // 2] if sizes else 0
    if median < 1000 or values < 10_000:
        errors.append("below acceptance floor")
    print(f"verify members={len(results)} samples={len(expected)} values={values} bytes={total} "
          f"median_values={median} cruises_contributing={len(cruises)} cruises_without_samples={missing_cruises}")
    if errors:
        for e in errors[:50]:
            print("ERROR", e)
        raise SystemExit(f"verify failed with {len(errors)} errors")
    print("verify OK")


# ----------------------------------------------------------------------------
# check (download validation)


def check_cruise(args):
    root, recipe_dir, cruise = args
    sources, by_cruise = load_tables(recipe_dir)
    src = next(s for s in sources if s["cruise_id"] == cruise)
    n = sum(1 for _ in iter_bag(bag_path(root, src), src, by_cruise[cruise]))
    return cruise, n


def cmd_check(a):
    repo, recipe = Path(a.repo_root), Path(a.recipe_dir)
    root = data_root(repo, a.data_dir)
    sources, _ = load_tables(recipe)
    jobs = [(root, recipe, s["cruise_id"]) for s in sources]
    with ProcessPoolExecutor(max_workers=max(1, min(len(jobs), os.cpu_count() or 1))) as ex:
        for cruise, n in ex.map(check_cruise, jobs):
            print(f"check {cruise}: bag-info license/device/format OK, {n} seapath-mru members size+md5 OK", flush=True)


# ----------------------------------------------------------------------------
# selftest


def cmd_selftest(_a):
    def frame(status, roll, pitch=12, heave=3, hdg=12910):
        return struct.pack("<BBhhhH", status, 0x90, roll, pitch, heave, hdg)

    body = b""
    body += bytes.fromhex("4032")                                   # tail of a frame from the previous file
    body += frame(0x90, -1) + frame(0x90, 250) + frame(0x91, -480)   # valid, reduced accuracy kept
    body += frame(0x9A, 77)                                          # non-valid status: dropped
    body += frame(0x90, 24576)                                       # slip garbage roll: dropped
    body += frame(0x90, 5, hdg=36000)                                # heading out of range: dropped
    body += b"\x12\x90\x90\x33\x44"                                  # garbage incl. a lone 0x90 0x90 pair
    body += frame(0xA3, 9) + frame(0x90, 17999 // 2)                 # sensor-error frame dropped, then 8999 kept
    seg1 = body.hex()
    seg2 = (bytes.fromhex("ffff2e00") + frame(0x90, -9000) + frame(0x90, 3000)
            + frame(0x91, 42, heave=-1270) + b"\x90\x90\x01").hex()
    seg3 = (frame(0x90, 1) + frame(0x90, 2)).hex()[:-6]              # ends in a partial frame
    lines = [seg1[i:i + 84] for i in range(0, len(seg1), 84)]
    lines.append("2e000100703290Z0")                                  # non-hex line: breaks the segment
    lines += [seg2[i:i + 84] for i in range(0, len(seg2), 84)]
    lines.append("909")                                               # odd-length line: breaks the segment
    lines.append("")                                                  # empty line: ignored
    lines += [seg3[i:i + 84] for i in range(0, len(seg3), 84)]
    payload = ("\n".join(lines) + "\n").encode()
    r1, st = parse_bulk(payload)
    r2, dropped, skipped, bad_chars = parse_frames(payload)
    assert list(r1) == [-1, 250, -480, 8999, -9000, 3000, 42], list(r1)  # heave drift kept
    assert list(r2) == list(r1), (r2, list(r1))
    assert st["invalid_status"] == 2 and st["out_of_range"] == 2 and dropped == 4, (st, dropped)
    assert st["bad_lines"] == 2 and st["segments"] == 3, st
    assert st["bad_line_chars"] == bad_chars == 19, (st, bad_chars)
    assert st["skipped_bytes"] == skipped, (st, skipped)
    assert st["reduced_accuracy"] == 2, st
    assert to_le_bytes(r1)[:6] == b"\xff\xff\xfa\x00\x20\xfe"
    ok, std = std_ok([-100, 100] * 10)
    assert ok and std == 100.0
    assert not std_ok([49, -49])[0] and std_ok([50, -50])[0]
    # real frame from SR2303 seapath-mru_20230217201122.raw
    real = bytes.fromhex("9090ffff2e0001006e32")
    assert _FRAME.unpack(real) == (0x90, 0x90, -1, 46, 1, 12910)
    rr, _ = parse_bulk((real * 3).hex().encode() + b"\n")
    assert list(rr) == [-1, -1, -1]
    print("selftest OK", st)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["check", "build", "verify", "selftest"])
    ap.add_argument("--repo-root", default=".")
    ap.add_argument("--recipe-dir", default=str(Path(__file__).resolve().parent.parent))
    ap.add_argument("--data-dir", default=".data")
    a = ap.parse_args()
    {"check": cmd_check, "build": cmd_build, "verify": cmd_verify, "selftest": cmd_selftest}[a.cmd](a)


if __name__ == "__main__":
    main()
