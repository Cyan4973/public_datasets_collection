#!/usr/bin/env python3
"""commaCarSegments TOYOTA_RAV4_TSS2 WHEEL_SPEEDS front-left extraction.

Subcommands (all pure standard library; no network I/O, curl does that):

  selftest         synthetic Cap'n Proto messages through the reader
  select           derive the deterministic segment selection from database.json
  merge-paths-info turn HF paths-info JSON pages into segments.tsv rows
  check-small      check the pinned small evidence files and the schema/DBC lines
  check-plan       re-derive the selection and compare it with segments.tsv
  pending          list segments of segments.tsv that are not present+valid
  validate         validate downloaded rlogs (size, sha256, zstd, decode)
  build            emit samples + index + stats
"""

import argparse
import hashlib
import json
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import capnp_rlog as C  # noqa: E402

try:
    from compression import zstd as _zstd
except ImportError:  # pragma: no cover
    _zstd = None

DATASET_ID = "hf_commaai_ccs_toyota_rav4_tss2_wheel_speed_fl_u16"
SERIES_ID = "rav4_tss2_wheel_speed_fl_u16"
PLATFORM = "TOYOTA_RAV4_TSS2"
HF_REVISION = "edb6480d0e0b5775fde7150c01bcdd5b78d0ad32"
DATABASE_SHA256 = "aa7b9a1691223074cc98da41b4f3b49c3730bfff7477cbd218c511e90f9252e2"
SELECT_SALT = "openzl-ccs-rav4-tss2-fl-v1:"
MAX_PER_DEVICE = 10
WHEEL_SPEEDS = 0xAA  # 170
SPEED = 0xB4  # 180, used only for the plausibility cross-check
KEEP_SRC = 0
STANDSTILL_CODE = 6767  # 0.01*6767 - 67.67 = 0 km/h
FILL_DROP_FRACTION = 0.80
MIN_VALUES = 1000
BAD_FRAME_DROP_FRACTION = 0.01
SEG_RE = re.compile(r"^([0-9a-f]{16})/([0-9a-f]{8}--[0-9a-f]{10})/(\d+)/s$")
PLATFORM_TEXT = PLATFORM.encode() + b"\x00"
ZSTD_MAGIC = b"\x28\xb5\x2f\xfd"

REQUIRED_SCHEMA_LINES = [
    "struct CanData {",
    "  address @0 :UInt32;",
    "  dat     @2 :Data;",
    "  src     @3 :UInt8;",
    "    busTime @1 :UInt16;",
    "struct Event {",
    "  logMonoTime @0 :UInt64;  # nanoseconds",
    "  valid @67 :Bool = true;",
    "    initData @1 :InitData;",
    "    can @5 :List(CanData);",
    "    sendcan @17 :List(CanData);",
    "    pandaStates @81 :List(PandaState);",
    "    carParams @69: Car.CarParams;",
]
REQUIRED_DBC_LINES = {
    "_toyota_2017.dbc": [
        "BO_ 170 WHEEL_SPEEDS: 8 XXX",
        ' SG_ WHEEL_SPEED_FL_FAULT : 23|1@0+ (1,0) [0|0] "" AFS,FCM,MAV',
        ' SG_ WHEEL_SPEED_FL : 22|15@0+ (0.01,-67.67) [0|0] "km/h" AFS,BSR,DS1,FCM,KSS,MAV,SCS',
        "BO_ 180 SPEED: 8 XXX",
        ' SG_ SPEED : 47|16@0+ (0.01,0) [0|250] "km/h" XXX',
    ],
    "toyota_nodsu_pt.dbc": ['CM_ "IMPORT _toyota_2017.dbc";'],
    "toyota_values.py": [
        "  TOYOTA_RAV4_TSS2 = ToyotaTSS2PlatformConfig(",
        "  dbc_dict: dict = field(default_factory=lambda: dbc_dict('toyota_nodsu_pt_generated', 'toyota_tss2_adas'))",
    ],
    "hf_README.md": ["license: mit", "| TOYOTA_RAV4_TSS2 | 11387 | 189.78 | 298 | 6457 |"],
    "openpilot_LICENSE": ["Copyright (c) 2018, Comma.ai, Inc."],
    "opendbc_LICENSE": ["Copyright (c) 2020, Comma.ai, Inc."],
}


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def die(msg, code=1):
    print(f"FATAL: {msg}", file=sys.stderr)
    sys.exit(code)


# ---------------------------------------------------------------------------
# Selection


def select_segments(database_path):
    if sha256_file(database_path) != DATABASE_SHA256:
        die(f"database.json sha256 mismatch (expected {DATABASE_SHA256})")
    with open(database_path, "rb") as f:
        db = json.load(f)
    entries = db.get(PLATFORM)
    if not isinstance(entries, list) or not entries:
        die(f"database.json has no {PLATFORM} list")
    if len(entries) != len(set(entries)):
        die("duplicate segment entries in database.json")
    best_per_route = {}
    for e in entries:
        m = SEG_RE.match(e)
        if not m:
            die(f"unexpected segment entry {e!r}")
        dev, route, seg = m.group(1), m.group(2), int(m.group(3))
        key = hashlib.sha256((SELECT_SALT + e).encode()).hexdigest()
        cur = best_per_route.get((dev, route))
        if cur is None or key < cur[0]:
            best_per_route[(dev, route)] = (key, dev, route, seg)
    per_device = {}
    for v in best_per_route.values():
        per_device.setdefault(v[1], []).append(v)
    chosen = []
    for dev, lst in per_device.items():
        lst.sort()
        chosen.extend(lst[:MAX_PER_DEVICE])
    chosen.sort(key=lambda v: (v[1], v[2], v[3]))
    stats = {
        "platform_segments": len(entries),
        "platform_routes": len(best_per_route),
        "platform_devices": len(per_device),
        "selected_segments": len(chosen),
        "selected_devices": len({v[1] for v in chosen}),
    }
    return [f"{v[1]}/{v[2]}/{v[3]}" for v in chosen], stats


def cmd_select(a):
    paths, stats = select_segments(a.database)
    with open(a.out, "w") as f:
        for p in paths:
            f.write(p + "\n")
    print(json.dumps(stats))


def cmd_merge_paths_info(a):
    with open(a.selection) as f:
        wanted = [line.strip() for line in f if line.strip()]
    info = {}
    for name in sorted(os.listdir(a.pages_dir)):
        if not name.endswith(".json"):
            continue
        with open(os.path.join(a.pages_dir, name)) as f:
            for item in json.load(f):
                info[item["path"]] = item
    rows = []
    for p in wanted:
        item = info.get(f"segments/{p}/rlog.zst")
        if item is None:
            die(f"paths-info has no entry for {p}")
        lfs = item.get("lfs") or {}
        sha = lfs.get("oid", "")
        size = int(item.get("size", -1))
        if not re.fullmatch(r"[0-9a-f]{64}", sha) or size <= 0 or lfs.get("size") != size:
            die(f"bad paths-info entry for {p}: {item}")
        rows.append((p, size, sha))
    with open(a.out, "w") as f:
        f.write("segment\tsize_bytes\tsha256\n")
        for p, size, sha in rows:
            f.write(f"{p}\t{size}\t{sha}\n")
    print(f"segments={len(rows)} total_bytes={sum(r[1] for r in rows)}")


def read_plan(path):
    rows = []
    with open(path) as f:
        header = f.readline().rstrip("\n").split("\t")
        if header != ["segment", "size_bytes", "sha256"]:
            die(f"unexpected segments.tsv header {header}")
        for line in f:
            p, size, sha = line.rstrip("\n").split("\t")
            rows.append((p, int(size), sha))
    return rows


def cmd_check_plan(a):
    paths, stats = select_segments(a.database)
    plan = read_plan(a.plan)
    if [r[0] for r in plan] != paths:
        die("segments.tsv does not match the selection re-derived from database.json")
    print(json.dumps({**stats, "plan_bytes": sum(r[1] for r in plan)}))


# ---------------------------------------------------------------------------
# Small evidence files


def read_small_table(path):
    rows = []
    with open(path) as f:
        for line in f:
            if line.startswith("name\t"):
                continue
            name, size, sha, url = line.rstrip("\n").split("\t")
            rows.append((name, int(size), sha, url))
    return rows


def cmd_check_small(a):
    for name, size, sha, _url in read_small_table(a.table):
        p = os.path.join(a.dir, name)
        if not os.path.isfile(p) or os.path.getsize(p) != size:
            die(f"small file {name} missing or wrong size")
        if sha256_file(p) != sha:
            die(f"small file {name} sha256 mismatch")
    check_semantics(a.dir)
    print("small files OK")


def check_semantics(small_dir):
    with open(os.path.join(small_dir, "log.capnp")) as f:
        lines = f.read().split("\n")
    for want in REQUIRED_SCHEMA_LINES:
        if want not in lines:
            die(f"log.capnp lacks required line {want!r}")
    check_union_order(os.path.join(small_dir, "log.capnp"))
    for name, wants in REQUIRED_DBC_LINES.items():
        with open(os.path.join(small_dir, name), encoding="utf-8") as f:
            lines = f.read().split("\n")
        for want in wants:
            if want not in lines:
                die(f"{name} lacks required line {want!r}")


def check_union_order(capnp_path):
    """Re-derive the Event union discriminants from the schema text."""
    src = open(capnp_path, encoding="utf-8").read()
    src = re.sub(r"#[^\n]*", "", src)

    def block(s, i):
        depth = 0
        for j in range(i, len(s)):
            if s[j] == "{":
                depth += 1
            elif s[j] == "}":
                depth -= 1
                if depth == 0:
                    return s[i:j + 1]
        die("unbalanced braces in log.capnp")

    body = block(src, src.index("struct Event {"))
    union = block(body, body.index("union {"))
    if union.count("{") != 1:
        die("Event union contains nested groups; discriminant derivation not valid")
    members = sorted((int(o), n) for n, o in re.findall(r"(\w+)\s*@(\d+)\s*:", union))
    outside = re.findall(r"(\w+)\s*@(\d+)\s*:", body.replace(union, ""))
    if sorted((n, int(o)) for n, o in outside) != [("logMonoTime", 0), ("valid", 67)]:
        die(f"unexpected non-union Event fields {outside}")
    order = {n: k for k, (_o, n) in enumerate(members)}
    if members[0] != (1, "initData") or members[1][0] != 2:
        die("Event union does not start with initData @1 and an @2 member")
    if order.get("can") != C.DISC_CAN or order.get("sendcan") != C.DISC_SENDCAN:
        die(f"discriminant mismatch: can={order.get('can')} sendcan={order.get('sendcan')}")
    # all union members must be pointer types for the shared slot 0 argument
    prim = {"Bool", "Int8", "Int16", "Int32", "Int64", "UInt8", "UInt16", "UInt32",
            "UInt64", "Float32", "Float64", "Void"}
    for n, t in re.findall(r"(\w+)\s*@\d+\s*:\s*([\w.()]+)", union):
        if t in prim:
            die(f"Event union member {n} is primitive ({t})")
    return order


# ---------------------------------------------------------------------------
# rlog decoding


def rlog_path(downloads, seg):
    return os.path.join(downloads, "rlogs", seg, "rlog.zst")


def decode_rlog(path):
    """Decode one rlog.zst and return a dict with the FL codes and counters."""
    with open(path, "rb") as f:
        comp = f.read()
    if comp[:4] != ZSTD_MAGIC:
        raise C.CapnpError("not a zstd frame")
    raw = _zstd.decompress(comp)
    fl = []
    st = {"events": 0, "can_events": 0, "sendcan_events": 0, "carparams_events": 0,
          "platform_text_hits": 0, "aa_src_counts": {}, "aa_src0_bad_length": 0,
          "fl_fault_frames": 0, "speed_sum": 0, "speed_n": 0, "raw_bytes": len(raw)}
    src_counts = {}
    for msg in C.iter_messages(raw):
        disc, root = C.event_root(msg)
        st["events"] += 1
        if disc == C.DISC_CAN:
            st["can_events"] += 1
            for _addr, src, dat in C.iter_can_frames(msg, root, WHEEL_SPEEDS):
                src_counts[src] = src_counts.get(src, 0) + 1
                if src != KEEP_SRC:
                    continue
                if len(dat) != 8:
                    st["aa_src0_bad_length"] += 1
                    continue
                if dat[2] & 0x80:
                    st["fl_fault_frames"] += 1
                fl.append(((dat[2] & 0x7F) << 8) | dat[3])
            for _addr, src, dat in C.iter_can_frames(msg, root, SPEED):
                if src == KEEP_SRC and len(dat) == 8:
                    st["speed_sum"] += (dat[5] << 8) | dat[6]
                    st["speed_n"] += 1
        elif disc == C.DISC_SENDCAN:
            st["sendcan_events"] += 1
        elif disc == CARPARAMS_DISC:
            st["carparams_events"] += 1
            st["platform_text_hits"] += count_aligned_text(msg, PLATFORM_TEXT)
    st["aa_src_counts"] = {str(k): v for k, v in sorted(src_counts.items())}
    return fl, st


CARPARAMS_DISC = 67  # carParams @69 (valid @67 lies outside the union)


def count_aligned_text(msg, needle):
    hits = 0
    for off, nwords in msg.segs:
        seg = msg.buf[off:off + 8 * nwords]
        start = 0
        while True:
            i = seg.find(needle, start)
            if i < 0:
                break
            if i % 8 == 0:
                hits += 1
            start = i + 1
    return hits


def classify(fl, st):
    """Shared keep/drop rule (verify re-implements it independently)."""
    n = len(fl)
    selected = n + st["aa_src0_bad_length"]
    if st["platform_text_hits"] < 1:
        return "drop_no_platform_carparams"
    # integer forms of "> 1% bad frames" and ">= 80% standstill code"
    if selected and 100 * st["aa_src0_bad_length"] > selected:
        return "drop_bad_frames"
    if n < MIN_VALUES:
        return "drop_below_1000_values"
    if 5 * fl.count(STANDSTILL_CODE) >= 4 * n:
        return "drop_standstill_ge_80pct"
    if min(fl) == max(fl):
        return "drop_constant"
    return "keep"


# ---------------------------------------------------------------------------
# Download validation


def cmd_pending(a):
    plan = read_plan(a.plan)
    out = []
    for p, size, sha in plan:
        f = rlog_path(a.downloads, p)
        if os.path.isfile(f) and os.path.getsize(f) == size:
            continue
        out.append((p, size, sha))
    if a.count:
        print(len(out))
        return
    for p, size, sha in out:
        print(p, size)


def cmd_validate(a):
    plan = read_plan(a.plan)
    cache_path = os.path.join(a.downloads, "validated.tsv")
    cache = {}
    if os.path.isfile(cache_path):
        with open(cache_path) as f:
            for line in f:
                p, sha, aa = line.rstrip("\n").split("\t")
                cache[p] = (sha, int(aa))
    missing = 0
    bad = 0
    total = 0
    aa_total = 0
    new_cache = {}
    for p, size, sha in plan:
        f = rlog_path(a.downloads, p)
        if not os.path.isfile(f) or os.path.getsize(f) != size:
            missing += 1
            continue
        total += size
        if cache.get(p, ("", 0))[0] == sha:
            new_cache[p] = cache[p]
            aa_total += cache[p][1]
            continue
        got = sha256_file(f)
        if got != sha:
            # transport corruption: the only case a refetch can fix
            print(f"invalid rlog {p}: sha256 {got} != {sha}; deleting for refetch")
            os.remove(f)
            bad += 1
            continue
        # The bytes equal the pinned LFS object, so a refetch cannot change
        # them. A pinned file that is not a decodable rlog is fatal.
        try:
            fl, st = decode_rlog(f)
        except Exception as e:  # noqa: BLE001
            die(f"pinned rlog {p} (sha256 OK) does not decode: {e}")
        if st["can_events"] == 0:
            die(f"pinned rlog {p} (sha256 OK) holds no Event.can messages")
        aa = sum(st["aa_src_counts"].values())
        if aa == 0:
            # genuine source content (e.g. 5d1810b71a682032/00000054--024677785c/8:
            # 6001 can events, platform carParams, no 0xAA on any bus); kept on
            # disk and dropped by the build rule (drop_below_1000_values)
            print(f"note: pinned rlog {p} has no WHEEL_SPEEDS (0xAA) frames; "
                  "accepted as source content, build will drop it")
        new_cache[p] = (sha, aa)
        aa_total += aa
    with open(cache_path + ".tmp", "w") as f:
        for p, (sha, aa) in new_cache.items():
            f.write(f"{p}\t{sha}\t{aa}\n")
    os.replace(cache_path + ".tmp", cache_path)
    summary = {"planned": len(plan), "valid": len(new_cache), "missing": missing,
               "invalid_deleted": bad, "valid_bytes": total, "aa_frames_all_src": aa_total,
               "segments_without_aa": sum(1 for _s, n in new_cache.values() if n == 0)}
    with open(a.summary, "w") as f:
        json.dump(summary, f, indent=1)
    print(json.dumps(summary))
    if missing or bad:
        sys.exit(3)
    # Semantic check at plan level: nearly every pinned segment must carry
    # WHEEL_SPEEDS frames (cached entries with aa == 0 are counted too).
    zero = sum(1 for _sha, n in new_cache.values() if n == 0)
    if aa_total == 0 or 100 * zero > len(plan):
        die(f"{zero} of {len(plan)} pinned rlogs hold no 0xAA frames (> 1%)")


# ---------------------------------------------------------------------------
# Build


def cmd_build(a):
    import struct as _struct
    plan = read_plan(a.plan)
    series_dir = os.path.join(a.samples_dir, SERIES_ID)
    os.makedirs(series_dir, exist_ok=True)
    for name in os.listdir(series_dir):
        if name.endswith(".bin"):
            os.remove(os.path.join(series_dir, name))
    os.makedirs(os.path.dirname(a.index), exist_ok=True)
    os.makedirs(os.path.dirname(a.stats), exist_ok=True)
    rows = []
    reasons = {}
    seen_hash = {}
    total_values = 0
    total_6767 = 0
    speed_check = []
    for p, size, sha in plan:
        f = rlog_path(a.downloads, p)
        if not os.path.isfile(f) or os.path.getsize(f) != size:
            die(f"missing local rlog {p}; run download.sh")
        fl, st = decode_rlog(f)
        verdict = classify(fl, st)
        reasons[verdict] = reasons.get(verdict, 0) + 1
        if verdict != "keep":
            continue
        payload = _struct.pack(f"<{len(fl)}H", *fl)
        h = hashlib.sha256(payload).hexdigest()
        if h in seen_hash:
            die(f"duplicate payload: {p} == {seen_hash[h]}")
        seen_hash[h] = p
        dev, route, seg = p.split("/")
        name = f"{dev}_{route}_seg{int(seg):03d}.bin"
        out = os.path.join(series_dir, name)
        with open(out + ".tmp", "wb") as g:
            g.write(payload)
        os.replace(out + ".tmp", out)
        fl_kmh = sum(fl) / len(fl) * 0.01 - 67.67
        spd_kmh = st["speed_sum"] / st["speed_n"] * 0.01 if st["speed_n"] else None
        if spd_kmh is not None:
            speed_check.append(abs(fl_kmh - spd_kmh))
        total_values += len(fl)
        n6767 = fl.count(STANDSTILL_CODE)
        total_6767 += n6767
        rows.append({
            "dataset_id": DATASET_ID,
            "series_id": SERIES_ID,
            "sample_path": os.path.relpath(out, a.data_root),
            "numeric_kind": "uint",
            "bit_width": 16,
            "endianness": "little",
            "element_size_bytes": 2,
            "sample_size_bytes": len(payload),
            "value_count": len(fl),
            "min": min(fl),
            "max": max(fl),
            "standstill_6767_fraction": round(n6767 / len(fl), 6),
            "sha256": h,
            "source_segment": p,
            "source_rlog_sha256": sha,
            "aa_src_counts": st["aa_src_counts"],
            "fl_fault_frames": st["fl_fault_frames"],
            "mean_fl_kmh": round(fl_kmh, 3),
            "mean_speed_0xb4_kmh": None if spd_kmh is None else round(spd_kmh, 3),
        })
    if not rows:
        die("no samples kept")
    with open(a.index + ".tmp", "w") as g:
        for r in rows:
            g.write(json.dumps(r, sort_keys=True) + "\n")
    os.replace(a.index + ".tmp", a.index)
    speed_check.sort()
    vc = sorted(r["value_count"] for r in rows)
    stats = {
        "planned_segments": len(plan),
        "verdicts": dict(sorted(reasons.items())),
        "kept_samples": len(rows),
        "kept_devices": len({r["source_segment"].split("/")[0] for r in rows}),
        "total_values": total_values,
        "total_bytes": 2 * total_values,
        "median_values": vc[len(vc) // 2],
        "min_values": vc[0],
        "max_values": vc[-1],
        "aggregate_standstill_6767_fraction": round(total_6767 / total_values, 6),
        "fl_vs_speed_0xb4_abs_diff_kmh_median": speed_check[len(speed_check) // 2] if speed_check else None,
        "fl_vs_speed_0xb4_abs_diff_kmh_p95": speed_check[int(0.95 * (len(speed_check) - 1))] if speed_check else None,
    }
    with open(a.stats, "w") as g:
        json.dump(stats, g, indent=1, sort_keys=True)
    print(json.dumps(stats, sort_keys=True))


# ---------------------------------------------------------------------------
# Self-test


def cmd_selftest(_a):
    import struct as _struct
    if _zstd is None:
        die("compression.zstd unavailable (needs Python 3.14+)")
    frames = [
        (0xAA, 0, bytes([0x1A, 0x6F, 0x1A, 0x6F, 0x1A, 0x6F, 0x1A, 0x6F])),
        (0x123, 0, b"\x01\x02"),
        (0xAA, 130, bytes([0, 0, 0x45, 0x6B, 0, 0, 0, 0])),
        (0xAA, 0, bytes([0, 0, 0xC5, 0x6B, 0, 0, 0, 0])),
        (0xB4, 0, bytes([0, 0, 0, 0, 0, 0x29, 0xD2, 0])),
    ]
    for mode in ("near", "far"):
        for extra in (0, 1):
            buf = C.build_synthetic_event(frames, mode=mode, extra_dw=extra)
            buf2 = buf + C.build_synthetic_event(frames[:1], disc=C.DISC_SENDCAN, mode=mode)
            msgs = list(C.iter_messages(buf2))
            assert len(msgs) == 2, mode
            d0, r0 = C.event_root(msgs[0])
            d1, _ = C.event_root(msgs[1])
            assert (d0, d1) == (C.DISC_CAN, C.DISC_SENDCAN), (d0, d1)
            got = list(C.iter_can_frames(msgs[0], r0))
            assert got == frames, (mode, extra, got)
            aa = list(C.iter_can_frames(msgs[0], r0, WHEEL_SPEEDS))
            assert [x[1] for x in aa] == [0, 130, 0]
            # FL code of the frames: 0x1A6F = 6767, 0x456B&0x7FFF, fault bit set on the last
            codes = [((d[2] & 0x7F) << 8) | d[3] for _, s, d in aa if s == 0]
            assert codes == [6767, 0x456B], codes
    # truncated stream must fail
    try:
        list(C.iter_messages(C.build_synthetic_event(frames)[:-8]))
        raise AssertionError("truncation not detected")
    except C.CapnpError:
        pass
    # out-of-segment pointer must fail
    bad = bytearray(C.build_synthetic_event(frames))
    _struct.pack_into("<Q", bad, 8 + 8 * 3, 1 | (0x100000 << 2) | (7 << 32) | (4 << 35))
    try:
        m = next(C.iter_messages(bytes(bad)))
        d, r = C.event_root(m)
        list(C.iter_can_frames(m, r))
        raise AssertionError("bad pointer not detected")
    except C.CapnpError:
        pass
    # zstd round trip through decode_rlog with platform text inside a carParams event
    import tempfile
    cp = C._Builder(1)
    rp = cp.alloc(0, 1)
    ev = cp.alloc(0, 3)
    cp.set_word(0, rp, cp.struct_ptr(rp, ev, 2, 1))
    cp.set_word(0, ev + 1, CARPARAMS_DISC)
    t = cp.alloc(0, 3)
    txt = PLATFORM_TEXT + b"\0" * (24 - len(PLATFORM_TEXT))
    for j in range(3):
        cp.set_word(0, t + j, _struct.unpack_from("<Q", txt, 8 * j)[0])
    cp.set_word(0, ev + 2, cp.list_ptr(ev + 2, t, 2, len(PLATFORM_TEXT)))
    stream = cp.serialize()
    seq = [(0xAA, 0, bytes([0, 0, (v >> 8) & 0x7F, v & 0xFF, 0, 0, 0, 0])) for v in range(7000, 8200)]
    for k in range(0, len(seq), 3):
        stream += C.build_synthetic_event(seq[k:k + 3], mode="far" if k % 2 else "near")
    with tempfile.TemporaryDirectory() as td:
        p = os.path.join(td, "rlog.zst")
        with open(p, "wb") as f:
            f.write(_zstd.compress(stream))
        fl, st = decode_rlog(p)
    assert fl == list(range(7000, 8200)), fl[:5]
    assert st["platform_text_hits"] == 1 and st["carparams_events"] == 1
    assert classify(fl, st) == "keep"
    assert classify([6767] * 900 + list(range(7000, 7200)), st) == "drop_standstill_ge_80pct"
    assert classify([7000] * 999, st) == "drop_below_1000_values"
    assert classify([7000] * 1500, st) == "drop_constant"
    print("selftest OK")


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("selftest")
    s.set_defaults(fn=cmd_selftest)
    s = sub.add_parser("select")
    s.add_argument("--database", required=True)
    s.add_argument("--out", required=True)
    s.set_defaults(fn=cmd_select)
    s = sub.add_parser("merge-paths-info")
    s.add_argument("--selection", required=True)
    s.add_argument("--pages-dir", required=True)
    s.add_argument("--out", required=True)
    s.set_defaults(fn=cmd_merge_paths_info)
    s = sub.add_parser("check-plan")
    s.add_argument("--database", required=True)
    s.add_argument("--plan", required=True)
    s.set_defaults(fn=cmd_check_plan)
    s = sub.add_parser("check-small")
    s.add_argument("--table", required=True)
    s.add_argument("--dir", required=True)
    s.set_defaults(fn=cmd_check_small)
    s = sub.add_parser("pending")
    s.add_argument("--plan", required=True)
    s.add_argument("--downloads", required=True)
    s.add_argument("--count", action="store_true")
    s.set_defaults(fn=cmd_pending)
    s = sub.add_parser("validate")
    s.add_argument("--plan", required=True)
    s.add_argument("--downloads", required=True)
    s.add_argument("--summary", required=True)
    s.set_defaults(fn=cmd_validate)
    s = sub.add_parser("build")
    s.add_argument("--plan", required=True)
    s.add_argument("--downloads", required=True)
    s.add_argument("--samples-dir", required=True)
    s.add_argument("--index", required=True)
    s.add_argument("--stats", required=True)
    s.add_argument("--data-root", required=True)
    s.set_defaults(fn=cmd_build)
    a = ap.parse_args()
    a.fn(a)


if __name__ == "__main__":
    main()
