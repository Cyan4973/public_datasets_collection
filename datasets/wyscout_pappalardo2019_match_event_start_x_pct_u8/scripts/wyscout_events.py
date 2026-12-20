#!/usr/bin/env python3
"""Wyscout (Pappalardo et al. 2019) event start-x extraction, pure stdlib.

Subcommands:
  check-download  validate the two pinned zip archives (members, sizes, CRCs)
  build           emit one uint8 sample per match: positions[0].x of every
                  event that has a position, in stored event order
  verify          independently re-derive every sample with a streaming
                  JSON array parser and compare byte-for-byte
  selftest        exercise the streaming parser on synthetic inputs
"""

from __future__ import annotations

import argparse
import hashlib
import io
import json
import re
import sys
import tomllib
import zipfile
from collections import Counter
from pathlib import Path

DATASET_ID = "wyscout_pappalardo2019_match_event_start_x_pct_u8"
SERIES_ID = "wyscout_event_start_x_pct_u8"

# Central directories read from the pinned objects (2026-12-20):
# member -> (uncompressed size, CRC-32)
EVENT_MEMBERS = {
    "events_England.json": (188888614, 0x25709809),
    "events_European_Championship.json": (22954338, 0x13C071BE),
    "events_France.json": (186374196, 0x3F9CC9F4),
    "events_Germany.json": (152916631, 0x42255529),
    "events_Italy.json": (190544685, 0xC18CE239),
    "events_Spain.json": (184164406, 0x69E227DD),
    "events_World_Cup.json": (29981214, 0x053E0AE8),
}
MATCH_MEMBERS = {
    "matches_England.json": (1694720, 0x7B5BC03A),
    "matches_European_Championship.json": (312151, 0x9E64A3D4),
    "matches_France.json": (1707222, 0x20C1D49E),
    "matches_Germany.json": (1377328, 0x81E5A574),
    "matches_Italy.json": (2019196, 0x9FD7B180),
    "matches_Spain.json": (1705380, 0x7CDEDEA1),
    "matches_World_Cup.json": (395677, 0x649719A9),
}
# Match counts per competition (mirror index / Scientific Data Table 1).
EXPECTED_MATCHES = {
    "England": 380,
    "European_Championship": 51,
    "France": 380,
    "Germany": 306,
    "Italy": 380,
    "Spain": 380,
    "World_Cup": 64,
}
EXPECTED_TOTAL_MATCHES = 1941
# Scientific Data article: "a total of 1,941 matches, 3,251,294 events".
EXPECTED_TOTAL_EVENTS = 3251294
MIN_SAMPLE_VALUES = 500
# The only out-of-domain start x in all 3,251,294 source events (a full-archive
# scan found exactly this one): an Italy 'Others on the ball / Touch' event
# with positions [{x:-1,y:47},{x:69,y:12}]. It is pinned by (member, array
# index) -> (matchId, x), skipped as a missing location, counted in the index
# (events_invalid_x_skipped), and must be encountered exactly as pinned. Any
# other out-of-range or non-integral x stays fatal.
KNOWN_INVALID_X = {("events_Italy.json", 140843): (2576042, -1)}


def fail(msg: str) -> None:
    print(f"ERROR: {msg}", file=sys.stderr)
    raise SystemExit(1)


def paths(repo_root: str, data_dir: str) -> dict[str, Path]:
    root = Path(repo_root) / data_dir
    return {
        "root": root,
        "downloads": root / "downloads" / DATASET_ID,
        "samples": root / "samples" / DATASET_ID / SERIES_ID,
        "index": root / "index" / DATASET_ID / "samples.jsonl",
        "filtered": root / "filtered" / DATASET_ID,
    }


def check_members(zf: zipfile.ZipFile, expected: dict[str, tuple[int, int]], label: str) -> None:
    infos = {i.filename: i for i in zf.infolist()}
    if set(infos) != set(expected):
        fail(f"{label}: member set {sorted(infos)} != expected {sorted(expected)}")
    for name, (size, crc) in expected.items():
        info = infos[name]
        if info.file_size != size or info.CRC != crc:
            fail(f"{label}:{name}: size/crc {info.file_size}/{info.CRC:08x} != {size}/{crc:08x}")


def competition_of(member: str) -> str:
    m = re.fullmatch(r"(?:events|matches)_(.+)\.json", member)
    if not m:
        fail(f"unexpected member name {member}")
    return m.group(1)


def start_x(event: dict, where: str) -> int | None:
    """Return positions[0].x as an int, None if the event has no position."""
    positions = event.get("positions")
    if positions is None:
        fail(f"{where}: event without 'positions' key")
    if not isinstance(positions, list):
        fail(f"{where}: positions is not a list")
    if not positions:
        return None
    first = positions[0]
    if not isinstance(first, dict) or "x" not in first:
        fail(f"{where}: malformed positions[0] {first!r}")
    x = first["x"]
    if isinstance(x, bool) or not isinstance(x, (int, float)):
        fail(f"{where}: non-numeric x {x!r}")
    if isinstance(x, float):
        if not x.is_integer():
            fail(f"{where}: non-integral x {x!r}")
        x = int(x)
    if not 0 <= x <= 100:
        fail(f"{where}: x {x} outside [0, 100]")
    return x


def load_matches(matches_zip: Path) -> dict[int, str]:
    out: dict[int, str] = {}
    with zipfile.ZipFile(matches_zip) as zf:
        check_members(zf, MATCH_MEMBERS, "matches.zip")
        for member in sorted(MATCH_MEMBERS):
            comp = competition_of(member)
            data = json.loads(zf.read(member).decode("latin-1"))
            if not isinstance(data, list):
                fail(f"{member}: top level is not a list")
            if len(data) != EXPECTED_MATCHES[comp]:
                fail(f"{member}: {len(data)} matches, expected {EXPECTED_MATCHES[comp]}")
            for match in data:
                wy = match["wyId"]
                if not isinstance(wy, int) or wy in out:
                    fail(f"{member}: bad or duplicate wyId {wy!r}")
                out[wy] = comp
    if len(out) != EXPECTED_TOTAL_MATCHES:
        fail(f"matches: {len(out)} != {EXPECTED_TOTAL_MATCHES}")
    return out


def sample_name(comp: str, match_id: int) -> str:
    return f"{comp}_{match_id}.bin"


# --------------------------------------------------------------------------
# check-download


def cmd_check_download(args: argparse.Namespace) -> None:
    p = paths(args.repo_root, args.data_dir)
    for zname, expected in (("events.zip", EVENT_MEMBERS), ("matches.zip", MATCH_MEMBERS)):
        zpath = p["downloads"] / zname
        with zipfile.ZipFile(zpath) as zf:
            check_members(zf, expected, zname)
            bad = zf.testzip()
            if bad is not None:
                fail(f"{zname}: CRC failure in {bad}")
        print(f"zip_ok file={zname} members={len(expected)}")


# --------------------------------------------------------------------------
# build (whole-member json.loads)


def cmd_build(args: argparse.Namespace) -> None:
    p = paths(args.repo_root, args.data_dir)
    match_comp = load_matches(p["downloads"] / "matches.zip")

    out_dir = p["samples"]
    if out_dir.exists():
        for f in out_dir.iterdir():
            f.unlink()
    out_dir.mkdir(parents=True, exist_ok=True)
    p["index"].parent.mkdir(parents=True, exist_ok=True)
    p["filtered"].mkdir(parents=True, exist_ok=True)

    rows = []
    seen: set[int] = set()
    total_events = 0
    total_skipped = 0
    global_hist: Counter[int] = Counter()
    per_comp: dict[str, dict[str, int]] = {}

    hit_invalid: set[tuple[str, int]] = set()

    def flush(comp: str, match_id: int, values: bytearray, n_events: int, n_skipped: int, n_invalid: int) -> None:
        if match_id in seen:
            fail(f"matchId {match_id} appears in more than one contiguous run")
        seen.add(match_id)
        if match_comp.get(match_id) != comp:
            fail(f"matchId {match_id} from events_{comp} not listed in matches_{comp}")
        if len(values) < MIN_SAMPLE_VALUES:
            fail(f"match {match_id}: only {len(values)} positioned events")
        if len(set(values)) < 2:
            fail(f"match {match_id}: constant series")
        rel = Path("samples") / DATASET_ID / SERIES_ID / sample_name(comp, match_id)
        (p["root"] / rel).write_bytes(bytes(values))
        rows.append({
            "dataset_id": DATASET_ID,
            "series_id": SERIES_ID,
            "sample_path": rel.as_posix(),
            "numeric_kind": "uint",
            "bit_width": 8,
            "endianness": "little",
            "element_size_bytes": 1,
            "sample_size_bytes": len(values),
            "value_count": len(values),
            "competition": comp,
            "match_id": match_id,
            "source_event_count": n_events,
            "events_without_position": n_skipped,
            "events_invalid_x_skipped": n_invalid,
            "min": min(values),
            "max": max(values),
            "distinct_values": len(set(values)),
            "sha256": hashlib.sha256(values).hexdigest(),
        })

    with zipfile.ZipFile(p["downloads"] / "events.zip") as zf:
        check_members(zf, EVENT_MEMBERS, "events.zip")
        for member in sorted(EVENT_MEMBERS):
            comp = competition_of(member)
            data = json.loads(zf.read(member).decode("latin-1"))
            if not isinstance(data, list):
                fail(f"{member}: top level is not a list")
            cur_id = None
            values = bytearray()
            n_events = n_skipped = n_invalid = 0
            c_events = c_skipped = c_matches = 0
            for k, ev in enumerate(data):
                if not isinstance(ev, dict):
                    fail(f"{member}[{k}]: event is not an object")
                mid = ev.get("matchId")
                if not isinstance(mid, int) or isinstance(mid, bool):
                    fail(f"{member}[{k}]: bad matchId {mid!r}")
                if mid != cur_id:
                    if cur_id is not None:
                        flush(comp, cur_id, values, n_events, n_skipped, n_invalid)
                        c_matches += 1
                    cur_id, values, n_events, n_skipped, n_invalid = mid, bytearray(), 0, 0, 0
                n_events += 1
                pinned = KNOWN_INVALID_X.get((member, k))
                if pinned is not None:
                    px = (ev.get("positions") or [{}])[0].get("x")
                    if (mid, px) != pinned:
                        fail(f"{member}[{k}]: pinned anomaly mismatch: got ({mid}, {px!r}) want {pinned}")
                    hit_invalid.add((member, k))
                    n_invalid += 1
                    continue
                x = start_x(ev, f"{member}[{k}]")
                if x is None:
                    n_skipped += 1
                else:
                    values.append(x)
                    global_hist[x] += 1
            if cur_id is not None:
                flush(comp, cur_id, values, n_events, n_skipped, n_invalid)
                c_matches += 1
            c_events = len(data)
            c_skipped = sum(r["events_without_position"] for r in rows if r["competition"] == comp)
            if c_matches != EXPECTED_MATCHES[comp]:
                fail(f"{member}: {c_matches} matches, expected {EXPECTED_MATCHES[comp]}")
            total_events += c_events
            total_skipped += c_skipped
            per_comp[comp] = {"matches": c_matches, "events": c_events, "events_without_position": c_skipped}
            print(f"member={member} matches={c_matches} events={c_events} without_position={c_skipped}", flush=True)
            del data

    if hit_invalid != set(KNOWN_INVALID_X):
        fail(f"pinned invalid-x events not all encountered: {sorted(set(KNOWN_INVALID_X) - hit_invalid)}")
    if seen != set(match_comp):
        fail(f"event matches != listed matches (missing {len(set(match_comp) - seen)}, extra {len(seen - set(match_comp))})")
    if total_events != EXPECTED_TOTAL_EVENTS:
        fail(f"total events {total_events} != published {EXPECTED_TOTAL_EVENTS}")
    hashes = Counter(r["sha256"] for r in rows)
    dup = [h for h, c in hashes.items() if c > 1]
    if dup:
        fail(f"{len(dup)} duplicate sample payloads")

    with open(p["index"], "w") as fh:
        for r in rows:
            fh.write(json.dumps(r, sort_keys=True) + "\n")
    total_values = sum(r["value_count"] for r in rows)
    lengths = sorted(r["value_count"] for r in rows)
    stats = {
        "dataset_id": DATASET_ID,
        "series_id": SERIES_ID,
        "sample_count": len(rows),
        "total_values": total_values,
        "total_size_bytes": total_values,
        "source_events": total_events,
        "events_without_position": total_skipped,
        "events_invalid_x_skipped": sum(r["events_invalid_x_skipped"] for r in rows),
        "known_invalid_x": [{"member": m, "index": i, "match_id": v[0], "x": v[1]} for (m, i), v in sorted(KNOWN_INVALID_X.items())],
        "median_sample_values": lengths[len(lengths) // 2],
        "min_sample_values": lengths[0],
        "max_sample_values": lengths[-1],
        "global_distinct_values": len(global_hist),
        "global_min": min(global_hist),
        "global_max": max(global_hist),
        "per_competition": per_comp,
        "global_histogram": {str(k): global_hist[k] for k in sorted(global_hist)},
    }
    (p["filtered"] / "ingest_stats.json").write_text(json.dumps(stats, indent=1, sort_keys=True) + "\n")
    print(json.dumps({k: v for k, v in stats.items() if k != "global_histogram"}, sort_keys=True))


# --------------------------------------------------------------------------
# verify (independent streaming parser)

_WS = re.compile(r"[ \t\n\r]*")


def iter_json_array(fh: io.TextIOBase, chunk: int = 1 << 22):
    """Yield the elements of one top-level JSON array of objects, streaming."""
    dec = json.JSONDecoder()
    buf = ""
    pos = 0
    eof = False

    def fill() -> None:
        nonlocal buf, pos, eof
        data = fh.read(chunk)
        if not data:
            eof = True
        buf = buf[pos:] + data
        pos = 0

    def skip_ws() -> None:
        nonlocal pos
        while True:
            pos = _WS.match(buf, pos).end()
            if pos < len(buf) or eof:
                return
            fill()

    fill()
    skip_ws()
    if pos >= len(buf) or buf[pos] != "[":
        raise ValueError("stream does not start with '['")
    pos += 1
    skip_ws()
    if pos < len(buf) and buf[pos] == "]":
        pos += 1
    else:
        while True:
            skip_ws()
            while True:
                try:
                    obj, end = dec.raw_decode(buf, pos)
                    break
                except json.JSONDecodeError:
                    if eof:
                        raise
                    fill()
            if not isinstance(obj, dict):
                raise ValueError("array element is not an object")
            pos = end
            yield obj
            skip_ws()
            if pos >= len(buf):
                raise ValueError("unterminated array")
            c = buf[pos]
            pos += 1
            if c == "]":
                break
            if c != ",":
                raise ValueError(f"unexpected {c!r} between elements")
    skip_ws()
    if pos < len(buf):
        raise ValueError("trailing data after array")


def cmd_verify(args: argparse.Namespace) -> None:
    p = paths(args.repo_root, args.data_dir)
    manifest = tomllib.loads(Path(args.manifest).read_text())
    series = [s for s in manifest["series"] if s["id"] == SERIES_ID]
    if len(series) != 1 or len(manifest["series"]) != 1:
        fail("manifest must declare exactly one series")
    mseries = series[0]

    rows = [json.loads(line) for line in p["index"].read_text().splitlines() if line.strip()]
    by_path = {}
    for r in rows:
        for key, want in (("dataset_id", DATASET_ID), ("series_id", SERIES_ID), ("numeric_kind", "uint"),
                          ("bit_width", 8), ("endianness", "little"), ("element_size_bytes", 1)):
            if r.get(key) != want:
                fail(f"index row {r.get('sample_path')}: {key}={r.get(key)!r}")
        if r["sample_size_bytes"] != r["value_count"]:
            fail(f"index row {r['sample_path']}: size/value mismatch")
        if r["sample_path"] in by_path:
            fail(f"duplicate index path {r['sample_path']}")
        by_path[r["sample_path"]] = r

    # Independent match listing straight from matches.zip (streamed).
    listed: dict[int, str] = {}
    with zipfile.ZipFile(p["downloads"] / "matches.zip") as zf:
        for member in sorted(MATCH_MEMBERS):
            comp = competition_of(member)
            with zf.open(member) as raw:
                for m in iter_json_array(io.TextIOWrapper(raw, encoding="latin-1")):
                    listed[m["wyId"]] = comp
    if len(listed) != EXPECTED_TOTAL_MATCHES:
        fail(f"listed matches {len(listed)} != {EXPECTED_TOTAL_MATCHES}")

    derived: dict[str, bytes] = {}
    order: list[str] = []
    total_events = 0
    invalid_seen: dict[str, int] = {}
    with zipfile.ZipFile(p["downloads"] / "events.zip") as zf:
        for member in sorted(EVENT_MEMBERS):
            comp = competition_of(member)
            cur = None
            vals = bytearray()
            with zf.open(member) as raw:
                for k, ev in enumerate(iter_json_array(io.TextIOWrapper(raw, encoding="latin-1"))):
                    total_events += 1
                    mid = ev["matchId"]
                    if mid != cur:
                        if cur is not None:
                            key = f"samples/{DATASET_ID}/{SERIES_ID}/{sample_name(comp, cur)}"
                            if key in derived:
                                fail(f"match {cur} non-contiguous")
                            derived[key] = bytes(vals)
                            order.append(key)
                        cur, vals = mid, bytearray()
                    pos = ev["positions"]
                    if pos:
                        x = pos[0]["x"]
                        if type(x) is float and x == int(x):
                            x = int(x)
                        if type(x) is not int or x < 0 or x > 100:
                            if KNOWN_INVALID_X.get((member, k)) == (mid, x):
                                key = f"samples/{DATASET_ID}/{SERIES_ID}/{sample_name(comp, mid)}"
                                invalid_seen[key] = invalid_seen.get(key, 0) + 1
                                continue
                            fail(f"{member}[{k}]: invalid x {x!r}")
                        vals.append(x)
                    elif (member, k) in KNOWN_INVALID_X:
                        fail(f"{member}[{k}]: pinned anomaly has no position")
            if cur is not None:
                key = f"samples/{DATASET_ID}/{SERIES_ID}/{sample_name(comp, cur)}"
                if key in derived:
                    fail(f"match {cur} non-contiguous")
                derived[key] = bytes(vals)
                order.append(key)
            print(f"verified_member={member}", flush=True)

    if total_events != EXPECTED_TOTAL_EVENTS:
        fail(f"streamed events {total_events} != {EXPECTED_TOTAL_EVENTS}")
    expected_keys = {f"samples/{DATASET_ID}/{SERIES_ID}/{sample_name(c, m)}" for m, c in listed.items()}
    if set(derived) != expected_keys:
        fail("derived match set differs from matches.zip listing")
    if set(by_path) != set(derived):
        fail(f"index paths differ from derived samples ({len(by_path)} vs {len(derived)})")
    if [r["sample_path"] for r in rows] != order:
        fail("index order differs from stored event order")
    on_disk = {f"samples/{DATASET_ID}/{SERIES_ID}/{f.name}" for f in p["samples"].iterdir()}
    if on_disk != set(derived):
        fail("sample directory contains unexpected or missing files")

    if sum(invalid_seen.values()) != len(KNOWN_INVALID_X):
        fail(f"pinned invalid-x events seen {sum(invalid_seen.values())} != {len(KNOWN_INVALID_X)}")
    for r in rows:
        if r.get("events_invalid_x_skipped") != invalid_seen.get(r["sample_path"], 0):
            fail(f"{r['sample_path']}: events_invalid_x_skipped mismatch")
    hashes = set()
    total = 0
    global_vals: set[int] = set()
    lengths = []
    for key in order:
        want = derived[key]
        got = (p["root"] / key).read_bytes()
        if got != want:
            fail(f"{key}: bytes differ from independent derivation")
        r = by_path[key]
        if r["value_count"] != len(got) or r["sha256"] != hashlib.sha256(got).hexdigest():
            fail(f"{key}: index count/hash mismatch")
        if len(got) < MIN_SAMPLE_VALUES:
            fail(f"{key}: below {MIN_SAMPLE_VALUES} values")
        distinct = set(got)
        if len(distinct) < 20:
            fail(f"{key}: degenerate ({len(distinct)} distinct values)")
        if max(Counter(got).values()) > 0.5 * len(got):
            fail(f"{key}: one value fills more than half the sample")
        if r["min"] != min(got) or r["max"] != max(got):
            fail(f"{key}: index min/max mismatch")
        h = hashlib.sha256(got).hexdigest()
        if h in hashes:
            fail(f"{key}: duplicate payload")
        hashes.add(h)
        total += len(got)
        global_vals |= distinct
        lengths.append(len(got))

    if len(global_vals) < 90 or min(global_vals) != 0 or max(global_vals) != 100:
        fail(f"global value domain unexpected: {len(global_vals)} distinct, {min(global_vals)}..{max(global_vals)}")
    if mseries["sample_count"] != len(order):
        fail(f"manifest sample_count {mseries['sample_count']} != {len(order)}")
    if mseries["total_size_bytes"] != total:
        fail(f"manifest total_size_bytes {mseries['total_size_bytes']} != {total}")
    lengths.sort()
    median = lengths[len(lengths) // 2]
    if total < 10000 or median < 1000:
        fail(f"below floor: total={total} median={median}")
    print(json.dumps({"verified_samples": len(order), "total_values": total, "median_values": median,
                      "global_distinct": len(global_vals), "source_events": total_events}))


# --------------------------------------------------------------------------
# selftest


def cmd_selftest(_args: argparse.Namespace) -> None:
    import random

    rng = random.Random(7)
    for trial in range(200):
        items = []
        for _ in range(rng.randrange(0, 30)):
            items.append({
                "matchId": rng.randrange(5),
                "positions": [{"x": rng.randrange(101), "y": rng.randrange(101)}] * rng.randrange(3),
                "s": "caf\u00e9 \"q\" ]},[" * rng.randrange(3),
                "f": rng.random(),
            })
        text = json.dumps(items, indent=rng.choice([None, 1, 2]), ensure_ascii=rng.random() < 0.5)
        if rng.random() < 0.3:
            text = "\n  " + text + " \n"
        for chunk in (1, 2, 7, 64, 1 << 20):
            got = list(iter_json_array(io.StringIO(text), chunk=chunk))
            if got != items:
                fail(f"selftest mismatch trial={trial} chunk={chunk}")
    for bad in ("[{}, 1]", "[{} {}]", "[{}", "{}", "[{}] x", "[{},]"):
        try:
            list(iter_json_array(io.StringIO(bad), chunk=2))
        except (ValueError, json.JSONDecodeError):
            continue
        fail(f"selftest accepted malformed input {bad!r}")
    for ev, want in (({"positions": []}, None), ({"positions": [{"x": 0}]}, 0),
                     ({"positions": [{"x": 100.0}, {"x": 3}]}, 100)):
        if start_x(ev, "selftest") != want:
            fail(f"start_x selftest {ev}")
    print("selftest ok")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("command", choices=["check-download", "build", "verify", "selftest"])
    ap.add_argument("--repo-root", default=".")
    ap.add_argument("--data-dir", default=".data")
    ap.add_argument("--manifest", default="")
    args = ap.parse_args()
    {"check-download": cmd_check_download, "build": cmd_build, "verify": cmd_verify,
     "selftest": cmd_selftest}[args.command](args)


if __name__ == "__main__":
    main()
