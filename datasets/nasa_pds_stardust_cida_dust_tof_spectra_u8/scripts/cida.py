#!/usr/bin/env python3
"""Stardust CIDA dust-impact TOF traces: download validation and build.

Pure standard library. Reads the two whole-volume PDS3 tarballs from the PDS
Small Bodies Node (SDCIDA_0001 = CIDA-1 1999-2004, SDCIDA_0002 = NExT
2005-2011) without extracting them, selects the science EDFs listed in each
volume's index.tab, and writes the native 8-bit AD channel traces as raw
uint8 samples, one per (event, channel type).

Subcommands:
  validate --download-dir D            semantic check of downloaded payloads
  build    --data-dir R                emit samples, index, build summary
  selftest                             synthetic parser/policy self-test
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import io
import json
import re
import statistics
import sys
import tarfile
from collections import Counter
from pathlib import Path

DATASET_ID = "nasa_pds_stardust_cida_dust_tof_spectra_u8"
ROWS = 8192
HALF = 4096
TARGET_MEDIAN_MIN = 30      # target-half baseline sanity check (CIDA-1 split); NExT ground truth: TARGET medians >= 34, low-gain first halves <= 16
NEAR_CONSTANT_MODE_SHARE = 0.95

SERIES = [
    "cida_high_straight_u8",
    "cida_high_delayed_u8",
    "cida_low_straight_u8",
    "cida_low_delayed_u8",
    "cida_target_u8",
]

VOLUMES = [
    {
        "key": "cida1",
        "volume_dir": "sdu-c_d-cida-1-edf_hk-v1.0",
        "tarball": "sdcida_0001.tgz",
        "index": "cida1_index.tab",
        "data_set_id": "SDU-C/D-CIDA-1-EDF/HK-V1.0",
        "index_target_col": 2,
        "path_prefixes": ("DATA/EDFASCII/",),
        "science_targets": ("81P/WILD 2 (1978 A2)", "INTERSTELLAR PARTICLES"),
        "expected_science": 76,
        "expected_index_rows": 549,
        "ad_columns": ["HIGH_DIRECT", "HIGH_DELAYED", "LOW_DIRECT", "LOW_DELAYED"],
        "row_bytes": 17,
        "event_columns": 4,
        # archived column -> series (the CIDA-1 "DIRECT" columns are the
        # hardware "straight" channels: header fields HI_SENS_STRAIGHT etc.)
        "series_of": {
            "HIGH_DIRECT": "cida_high_straight_u8",
            "HIGH_DELAYED": "cida_high_delayed_u8",
            "LOW_DIRECT": "cida_low_straight_u8",
            "LOW_DELAYED": "cida_low_delayed_u8",
        },
    },
    {
        "key": "next",
        "volume_dir": "sdu-c_d-cida-2_3-next-tempel1-v1.0",
        "tarball": "sdcida_0002.tgz",
        "index": "next_index.tab",
        "data_set_id": "SDU-C/D-CIDA-2/3-NEXT-TEMPEL1-V1.0",
        "index_target_col": 8,
        "path_prefixes": ("DATA/TEMPEL1/", "DATA/ISP/"),
        "science_targets": ("9P/TEMPEL 1 (1867 G1)", "INTERSTELLAR PARTICLES"),
        "expected_science": 117,
        "expected_index_rows": 710,
        "ad_columns": ["TARGET", "HIGH_STRAIGHT", "HIGH_DELAYED", "LOW_STRAIGHT", "LOW_DELAYED"],
        "row_bytes": 92,
        "event_columns": 13,
        "series_of": {
            "TARGET": "cida_target_u8",
            "HIGH_STRAIGHT": "cida_high_straight_u8",
            "HIGH_DELAYED": "cida_high_delayed_u8",
            "LOW_STRAIGHT": "cida_low_straight_u8",
            "LOW_DELAYED": "cida_low_delayed_u8",
        },
    },
]


class Fatal(Exception):
    pass


# ---------------------------------------------------------------- parsing

def read_index(path: Path, vol: dict) -> list[dict]:
    """Science rows of a volume index.tab, in index order."""
    rows = list(csv.reader(io.StringIO(path.read_text("ascii"))))
    if len(rows) != vol["expected_index_rows"]:
        raise Fatal(f"{path.name}: {len(rows)} rows, expected {vol['expected_index_rows']}")
    out = []
    for r in rows:
        spec = r[0].strip()
        target = r[vol["index_target_col"]].strip()
        if not spec.upper().startswith(vol["path_prefixes"]):
            continue
        if target not in vol["science_targets"]:
            continue
        out.append({"spec": spec, "target": target})
    if len(out) != vol["expected_science"]:
        raise Fatal(f"{path.name}: {len(out)} science EDFs, expected {vol['expected_science']}")
    if len({o["spec"].lower() for o in out}) != len(out):
        raise Fatal(f"{path.name}: duplicate science paths")
    return out


def member_name(vol: dict, spec: str) -> str:
    return f"{vol['volume_dir']}/{spec.lower()}"


def fmt_names(fmt_text: str) -> list[str]:
    return re.findall(r"^\s*NAME\s*=\s*(\S+)", fmt_text, re.M)


def label_object(label: str, name: str) -> dict:
    m = re.search(r"OBJECT\s*=\s*%s\b(.*?)END_OBJECT\s*=\s*%s\b" % (name, name), label, re.S)
    if not m:
        raise Fatal(f"label lacks OBJECT {name}")
    out = {}
    for k in ("ROWS", "ROW_BYTES", "COLUMNS"):
        mm = re.search(r"\b%s\s*=\s*(\d+)" % k, m.group(1))
        out[k] = int(mm.group(1)) if mm else None
    mm = re.search(r'\^STRUCTURE\s*=\s*"([^"]+)"', m.group(1))
    out["STRUCTURE"] = mm.group(1) if mm else None
    return out


def parse_product(raw: bytes, vol: dict, header_names: list[str]) -> dict:
    """Parse one EDF spectrum product; returns label info, header dict and
    the AD columns as lists of ints (missing constant -1 preserved)."""
    m = re.search(rb"\^EVENT_TABLE\s*=\s*(\d+)\s*<BYTES>", raw)
    h = re.search(rb"\^HEADER_TABLE\s*=\s*(\d+)\s*<BYTES>", raw)
    if not m or not h:
        raise Fatal("missing ^EVENT_TABLE/^HEADER_TABLE byte pointer")
    off = int(m.group(1)) - 1          # PDS3 <BYTES> pointers are 1-based
    hoff = int(h.group(1)) - 1
    label = raw[: min(off, hoff)].decode("ascii")
    ds = re.search(r'DATA_SET_ID\s*=\s*"([^"]+)"', label)
    if not ds or ds.group(1) != vol["data_set_id"]:
        raise Fatal(f"DATA_SET_ID {ds and ds.group(1)!r} != {vol['data_set_id']}")
    tn = re.search(r'TARGET_NAME\s*=\s*"([^"]+)"', label)
    pid = re.search(r'PRODUCT_ID\s*=\s*"([^"]+)"', label)
    mode = re.search(r'INSTRUMENT_MODE_ID\s*=\s*"([^"]+)"', label)
    start = re.search(r"START_TIME\s*=\s*(\S+)", label)
    ev = label_object(label, "EVENT_TABLE")
    if ev["ROWS"] != ROWS or ev["ROW_BYTES"] != vol["row_bytes"] or ev["COLUMNS"] != vol["event_columns"]:
        raise Fatal(f"EVENT_TABLE geometry {ev} unexpected")
    if (ev["STRUCTURE"] or "").upper() != "CIDA_EVENT.FMT":
        raise Fatal(f"EVENT_TABLE structure {ev['STRUCTURE']!r}")
    table = raw[off:]
    if len(table) != ROWS * vol["row_bytes"]:
        raise Fatal(f"event table is {len(table)} bytes, expected {ROWS * vol['row_bytes']}")
    lines = table.split(b"\r\n")
    if lines[-1] != b"" or len(lines) != ROWS + 1:
        raise Fatal("event table is not 8192 CRLF rows")
    n = len(vol["ad_columns"])
    cols = [[0] * ROWS for _ in range(n)]
    for i, line in enumerate(lines[:-1]):
        fields = line.split(b",")
        if len(fields) != vol["event_columns"]:
            raise Fatal(f"row {i}: {len(fields)} fields")
        for j in range(n):
            v = int(fields[j])
            if v < -1 or v > 255:
                raise Fatal(f"row {i} column {vol['ad_columns'][j]}: value {v} outside -1..255")
            cols[j][i] = v
    hline = raw[hoff: raw.index(b"\r\n", hoff)].decode("ascii").split(",")
    if len(hline) != len(header_names):
        raise Fatal(f"header has {len(hline)} fields, fmt declares {len(header_names)}")
    header = {k: v.strip() for k, v in zip(header_names, hline)}
    return {
        "product_id": pid.group(1) if pid else None,
        "target_name": tn.group(1) if tn else None,
        "instrument_mode": mode.group(1) if mode else None,
        "start_time": start.group(1) if start else None,
        "header": header,
        "columns": dict(zip(vol["ad_columns"], cols)),
    }


# ---------------------------------------------------------------- policy

def is_constant(vals: list[int]) -> bool:
    return len(vals) == 0 or min(vals) == max(vals)


def mode_share(vals: list[int]) -> tuple[int, float]:
    v, c = Counter(vals).most_common(1)[0]
    return v, c / len(vals)


def segments_for_event(vol: dict, cols: dict, header: dict, stats: Counter) -> list[dict]:
    """Apply the channel policy to one event. Returns candidate traces:
    {series, column, rows: (a, b), values}. Rejected traces are counted."""
    out = []

    def emit(series, column, a, b, vals):
        if any(v < 0 for v in vals):
            raise Fatal(f"internal: -1 left in {column}[{a}:{b}]")
        if is_constant(vals):
            stats[f"dropped_constant:{series}"] += 1
            return
        _, share = mode_share(vals)
        if share > NEAR_CONSTANT_MODE_SHARE:
            stats[f"dropped_near_constant:{series}"] += 1
            return
        out.append({"series": series, "column": column, "rows": [a, b], "values": vals})

    if vol["key"] == "next":
        tgt = cols["TARGET"]
        n_tgt_missing = tgt.count(-1)
        carriers = []
        for c in vol["ad_columns"]:
            vals = cols[c]
            nmiss = vals.count(-1)
            series = vol["series_of"][c]
            if nmiss == ROWS:
                stats[f"inactive_all_missing:{series}"] += 1
                continue
            if c == "TARGET":
                if nmiss == HALF and all(v == -1 for v in vals[HALF:]) and all(v >= 0 for v in vals[:HALF]):
                    emit(series, c, 0, HALF, vals[:HALF])
                else:
                    stats[f"dropped_bad_missing_pattern:{series}"] += 1
                continue
            if nmiss == 0:
                emit(series, c, 0, ROWS, vals)
                continue
            if c.startswith("LOW_") and nmiss == HALF and all(v == -1 for v in vals[:HALF]) \
                    and all(v >= 0 for v in vals[HALF:]):
                carriers.append(c)
                emit(series, c, HALF, ROWS, vals[HALF:])
                continue
            stats[f"dropped_bad_missing_pattern:{series}"] += 1
        # Cross-check the carrier rule later applied to CIDA-1 (target data
        # sit in LOW_DELAYED when that channel is active, else LOW_STRAIGHT).
        target_present = n_tgt_missing == HALF
        if target_present:
            stats["next_events_with_target"] += 1
            delayed_active = any(v >= 0 for v in cols["LOW_DELAYED"])
            predicted = "LOW_DELAYED" if delayed_active else "LOW_STRAIGHT"
            if carriers == [predicted]:
                stats["next_carrier_rule_agree"] += 1
            else:
                stats["next_carrier_rule_mismatch"] += 1
            if header.get("FDAQ_TARGET") == "1":
                stats["next_target_with_fdaq_target_1"] += 1
            med = statistics.median(tgt[:HALF])
            if med < TARGET_MEDIAN_MIN:
                stats["next_target_median_below_threshold"] += 1
        else:
            if carriers:
                stats["next_carrier_without_target"] += 1
            if header.get("FDAQ_TARGET") == "1":
                stats["next_no_target_but_fdaq_target_1"] += 1
        return out

    # CIDA-1: no TARGET column; the half-rate target signal occupies rows
    # 0..4095 of the carrier low channel when FDAQ_TARGET = 1.
    for c in vol["ad_columns"]:
        if -1 in cols[c]:
            raise Fatal(f"CIDA-1 column {c} contains the missing constant -1")
    carrier = None
    if header.get("FDAQ_TARGET") == "1":
        stats["cida1_events_fdaq_target_1"] += 1
        if not is_constant(cols["LOW_DELAYED"]):
            carrier = "LOW_DELAYED"
        elif not is_constant(cols["LOW_DIRECT"]):
            carrier = "LOW_DIRECT"
        else:
            stats["cida1_target_enabled_no_active_low"] += 1
        if carrier is not None:
            med = statistics.median(cols[carrier][:HALF])
            if med < TARGET_MEDIAN_MIN:
                stats["cida1_split_check_failed"] += 1
                stats[f"cida1_split_check_failed_dropped:{carrier}"] += 1
                # Ambiguous: neither half is emitted for this channel.
                for c in vol["ad_columns"]:
                    if c != carrier:
                        emit(vol["series_of"][c], c, 0, ROWS, cols[c])
                return out
            stats[f"cida1_carrier:{carrier}"] += 1
    else:
        stats["cida1_events_fdaq_target_0"] += 1
    for c in vol["ad_columns"]:
        series = vol["series_of"][c]
        if c == carrier:
            emit("cida_target_u8", c, 0, HALF, cols[c][:HALF])
            emit(series, c, HALF, ROWS, cols[c][HALF:])
        else:
            emit(series, c, 0, ROWS, cols[c])
    return out


# ---------------------------------------------------------------- tar I/O

def scan_tarball(tgz: Path, vol: dict, wanted: set[str]) -> tuple[dict, dict]:
    """One streaming pass: return {member: bytes} for wanted products and
    {dir: {'event': text, 'header': text}} for the fmt files of their dirs."""
    dirs = {w.rsplit("/", 1)[0] for w in wanted}
    products: dict[str, bytes] = {}
    fmts: dict[str, dict] = {d: {} for d in dirs}
    with tarfile.open(tgz, mode="r|gz") as tf:
        for m in tf:
            name = m.name
            if name.startswith("/") or ".." in name.split("/"):
                raise Fatal(f"unsafe member name {name!r}")
            if not m.isfile():
                continue
            d, base = name.rsplit("/", 1) if "/" in name else ("", name)
            if name in wanted:
                products[name] = tf.extractfile(m).read()
            elif d in dirs and base in ("cida_event.fmt", "cida_header.fmt"):
                fmts[d]["event" if base == "cida_event.fmt" else "header"] = \
                    tf.extractfile(m).read().decode("ascii")
    missing = wanted - set(products)
    if missing:
        raise Fatal(f"{tgz.name}: {len(missing)} selected products absent, e.g. {sorted(missing)[:3]}")
    for d, f in fmts.items():
        if "event" not in f or "header" not in f:
            raise Fatal(f"{tgz.name}: fmt files missing in {d}")
        names = fmt_names(f["event"])
        if names[: len(vol["ad_columns"])] != vol["ad_columns"]:
            raise Fatal(f"{d}/cida_event.fmt AD columns {names[:5]} != {vol['ad_columns']}")
    return products, fmts


def iter_events(download_dir: Path, stats: Counter):
    """Yield (vol, index_row, member, parsed) for every science EDF."""
    for vol in VOLUMES:
        idx = read_index(download_dir / vol["index"], vol)
        wanted = {member_name(vol, r["spec"]): r for r in idx}
        products, fmts = scan_tarball(download_dir / vol["tarball"], vol, set(wanted))
        for member in sorted(wanted):
            row = wanted[member]
            d = member.rsplit("/", 1)[0]
            parsed = parse_product(products.pop(member), vol, fmt_names(fmts[d]["header"]))
            if parsed["target_name"] != row["target"]:
                raise Fatal(f"{member}: label TARGET_NAME {parsed['target_name']!r} != index {row['target']!r}")
            stats[f"events:{vol['key']}"] += 1
            yield vol, row, member, parsed


# ---------------------------------------------------------------- commands

def cmd_validate(download_dir: Path) -> None:
    stats: Counter = Counter()
    n_traces = 0
    for vol, row, member, parsed in iter_events(download_dir, stats):
        segs = segments_for_event(vol, parsed["columns"], parsed["header"], stats)
        n_traces += len(segs)
    for vol in VOLUMES:
        if stats[f"events:{vol['key']}"] != vol["expected_science"]:
            raise Fatal(f"{vol['key']}: parsed {stats[f'events:'+vol['key']]} events")
    if n_traces < 300:
        raise Fatal(f"only {n_traces} usable channel traces")
    print(f"validate ok: events={stats['events:cida1']}+{stats['events:next']} traces={n_traces}")
    print(json.dumps(dict(sorted(stats.items())), indent=1))


def cmd_build(data_root: Path) -> None:
    download_dir = data_root / "downloads" / DATASET_ID
    sample_root = data_root / "samples" / DATASET_ID
    index_dir = data_root / "index" / DATASET_ID
    filt_dir = data_root / "filtered" / DATASET_ID
    for p in (index_dir, filt_dir):
        p.mkdir(parents=True, exist_ok=True)
    if sample_root.exists():
        for f in sample_root.rglob("*.bin"):
            f.unlink()
    stats: Counter = Counter()
    rows_out = []
    for vol, row, member, parsed in iter_events(download_dir, stats):
        segs = segments_for_event(vol, parsed["columns"], parsed["header"], stats)
        stem = f"{vol['key']}_{member.rsplit('/', 1)[1][:-4].lower()}"
        for s in segs:
            out_dir = sample_root / s["series"]
            out_dir.mkdir(parents=True, exist_ok=True)
            payload = bytes(s["values"])
            path = out_dir / f"{stem}.bin"
            if path.exists():
                raise Fatal(f"duplicate sample {path}")
            path.write_bytes(payload)
            mv, share = mode_share(s["values"])
            rows_out.append({
                "dataset_id": DATASET_ID,
                "series_id": s["series"],
                "sample_path": str(path.relative_to(data_root)),
                "numeric_kind": "uint",
                "bit_width": 8,
                "endianness": "little",
                "element_size_bytes": 1,
                "sample_size_bytes": len(payload),
                "value_count": len(payload),
                "sha256": hashlib.sha256(payload).hexdigest(),
                "volume": vol["key"],
                "source_member": member,
                "product_id": parsed["product_id"],
                "target_name": parsed["target_name"],
                "instrument_mode": parsed["instrument_mode"],
                "start_time": parsed["start_time"],
                "source_column": s["column"],
                "source_rows": s["rows"],
                "fdaq_target": parsed["header"].get("FDAQ_TARGET"),
                "min": min(s["values"]),
                "max": max(s["values"]),
                "distinct": len(set(s["values"])),
                "mode_value": mv,
                "mode_share": round(share, 6),
            })
    rows_out.sort(key=lambda r: (SERIES.index(r["series_id"]), r["sample_path"]))
    with open(index_dir / "samples.jsonl", "w") as fh:
        for r in rows_out:
            fh.write(json.dumps(r, sort_keys=True) + "\n")
    per_series = {}
    for sid in SERIES:
        rs = [r for r in rows_out if r["series_id"] == sid]
        per_series[sid] = {
            "sample_count": len(rs),
            "total_size_bytes": sum(r["sample_size_bytes"] for r in rs),
            "max_mode_share": max((r["mode_share"] for r in rs), default=None),
            "median_mode_share": statistics.median([r["mode_share"] for r in rs]) if rs else None,
        }
    summary = {"stats": dict(sorted(stats.items())), "series": per_series,
               "samples": len(rows_out), "bytes": sum(r["sample_size_bytes"] for r in rows_out)}
    (filt_dir / "build_summary.json").write_text(json.dumps(summary, indent=1, sort_keys=True) + "\n")
    print(json.dumps(summary, indent=1, sort_keys=True))


def cmd_selftest() -> None:
    """Synthetic products exercising label parsing, the 1-based pointer, and
    the -1 / carrier policies of both volumes."""
    hnames = [f"H{i}" for i in range(26)] + ["FDAQ_TARGET"] + [f"G{i}" for i in range(32)]

    def product(vol, cols, fdaq_target="1", target="INTERSTELLAR PARTICLES"):
        hdr = ",".join(["2001-01-01T00:00:00 "] + ["0"] * 25 + [fdaq_target] + ["0"] * 32)
        lines = []
        for i in range(ROWS):
            ad = ",".join(f"{c[i]:3d}" for c in cols)
            if vol["key"] == "next":
                ad += "," + ",".join(["-9999.999"] * 6) + ",0,-999.999"
            line = ad.encode()
            assert len(line) + 2 == vol["row_bytes"], (len(line), vol["row_bytes"])
            lines.append(line + b"\r\n")
        table = b"".join(lines)
        def lab(ho, eo):
            return (f'PDS_VERSION_ID = PDS3\r\nDATA_SET_ID = "{vol["data_set_id"]}"\r\n'
                    f'PRODUCT_ID = "T1.TAB"\r\nTARGET_NAME = "{target}"\r\n'
                    f'INSTRUMENT_MODE_ID = "POSITIVE ION MODE"\r\nSTART_TIME = 2001-01-01T00:00:00\r\n'
                    f"^HEADER_TABLE = {ho:5d}<BYTES>\r\n^EVENT_TABLE = {eo:6d}<BYTES>\r\n"
                    f"OBJECT = EVENT_TABLE\r\n ^STRUCTURE = \"CIDA_EVENT.FMT\"\r\n"
                    f" ROW_BYTES = {vol['row_bytes']}\r\n ROWS = {ROWS}\r\n COLUMNS = {vol['event_columns']}\r\n"
                    f"END_OBJECT = EVENT_TABLE\r\nEND\r\n").encode()
        l0 = lab(0, 0)
        ho = len(l0) + 1
        eo = ho + len(hdr) + 2
        l1 = lab(ho, eo)
        assert len(l1) == len(l0)
        return l1 + hdr.encode() + b"\r\n" + table

    import random
    rnd = random.Random(1)
    noise = lambda base: [max(0, min(255, base + rnd.randint(-2, 2) + (40 if i % 997 == 5 else 0))) for i in range(ROWS)]
    c1 = VOLUMES[0]
    nx = VOLUMES[1]
    # CIDA-1, single board, target on LOW_DIRECT.
    low = noise(122)[:HALF] + noise(15)[HALF:]
    raw = product(c1, [noise(15), [0] * ROWS, low, [0] * ROWS])
    p = parse_product(raw, c1, hnames)
    assert p["columns"]["LOW_DIRECT"] == low and p["header"]["FDAQ_TARGET"] == "1"
    st: Counter = Counter()
    segs = segments_for_event(c1, p["columns"], p["header"], st)
    got = {(s["series"], tuple(s["rows"])) for s in segs}
    assert got == {("cida_high_straight_u8", (0, ROWS)), ("cida_target_u8", (0, HALF)),
                   ("cida_low_straight_u8", (HALF, ROWS))}, got
    assert st["cida1_carrier:LOW_DIRECT"] == 1 and st["dropped_constant:cida_high_delayed_u8"] == 1
    # CIDA-1, all four active, target on LOW_DELAYED.
    lowd = noise(200)[:HALF] + noise(20)[HALF:]
    p = parse_product(product(c1, [noise(40), noise(41), noise(16), lowd]), c1, hnames)
    segs = segments_for_event(c1, p["columns"], p["header"], st)
    assert {(s["series"], tuple(s["rows"])) for s in segs} == {
        ("cida_high_straight_u8", (0, ROWS)), ("cida_high_delayed_u8", (0, ROWS)),
        ("cida_low_straight_u8", (0, ROWS)), ("cida_target_u8", (0, HALF)),
        ("cida_low_delayed_u8", (HALF, ROWS))}
    # CIDA-1 split check failure: carrier first half looks like low-gain data.
    p = parse_product(product(c1, [noise(40), [0] * ROWS, noise(15), [0] * ROWS]), c1, hnames)
    st2: Counter = Counter()
    segs = segments_for_event(c1, p["columns"], p["header"], st2)
    assert {s["series"] for s in segs} == {"cida_high_straight_u8"} and st2["cida1_split_check_failed"] == 1
    # NExT: target in TARGET[0:4096], removed from LOW_STRAIGHT[0:4096].
    m1 = [-1] * ROWS
    tgt = noise(124)[:HALF] + [-1] * HALF
    ls = [-1] * HALF + noise(15)[HALF:]
    p = parse_product(product(nx, [tgt, noise(16), m1, ls, m1]), nx, hnames)
    st3: Counter = Counter()
    segs = segments_for_event(nx, p["columns"], p["header"], st3)
    assert {(s["series"], tuple(s["rows"])) for s in segs} == {
        ("cida_target_u8", (0, HALF)), ("cida_high_straight_u8", (0, ROWS)),
        ("cida_low_straight_u8", (HALF, ROWS))}
    assert st3["next_carrier_rule_agree"] == 1 and st3["inactive_all_missing:cida_high_delayed_u8"] == 1
    for s in segs:
        assert min(s["values"]) >= 0
    # NExT: scattered -1 in a HIGH channel -> that trace dropped, counted.
    hs = noise(16)
    hs[100] = -1
    p = parse_product(product(nx, [tgt, hs, m1, ls, m1]), nx, hnames)
    st4: Counter = Counter()
    segs = segments_for_event(nx, p["columns"], p["header"], st4)
    assert st4["dropped_bad_missing_pattern:cida_high_straight_u8"] == 1
    assert "cida_high_straight_u8" not in {s["series"] for s in segs}
    # Out-of-range value is fatal; wrong row count is fatal.
    bad = noise(15)
    bad[7] = 256
    try:
        parse_product(product(c1, [bad, [0] * ROWS, low, [0] * ROWS]), c1, hnames)
        raise AssertionError("256 accepted")
    except Fatal:
        pass
    raw = product(c1, [noise(15), [0] * ROWS, low, [0] * ROWS])
    try:
        parse_product(raw[:-17], c1, hnames)
        raise AssertionError("short table accepted")
    except Fatal:
        pass
    print("selftest ok")


def main() -> int:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    v = sub.add_parser("validate")
    v.add_argument("--download-dir", type=Path, required=True)
    b = sub.add_parser("build")
    b.add_argument("--data-dir", type=Path, required=True)
    sub.add_parser("selftest")
    a = ap.parse_args()
    try:
        if a.cmd == "validate":
            cmd_validate(a.download_dir)
        elif a.cmd == "build":
            cmd_build(a.data_dir)
        else:
            cmd_selftest()
    except Fatal as e:
        print(f"FATAL: {e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
