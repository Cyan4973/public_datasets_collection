#!/usr/bin/env python3
"""Pure-stdlib Slippi (.slp) walker and builder for raw analog-stick X (int8).

.slp layout (Project Slippi replay spec): UBJSON object header
b'{U\\x03raw[$U#l' + big-endian u32 length L, then L bytes of the raw event
stream, then the UBJSON 'metadata' element. The raw stream starts with the
0x35 Event Payloads event: one byte N (size of this payload), then (N-1)/3
entries of (command u8, payload size u16 BE). Every later event is a command
byte followed by exactly its table payload size, so unknown commands (0x10
message splitter, 0x3A item update, 0x3C frame bookend, 0x3D gecko list, ...)
are skipped by size.

Fields used (payload offsets, i.e. spec offset minus the command byte):
  0x36 Game Start   payload[0:3] version major/minor/build;
                    payload[0x65 + 0x24*i] player type (0 human, 1 CPU, 3 empty)
  0x37 Pre-Frame    payload[0:4] frame (i32 BE); payload[4] port (0-3);
                    payload[5] follower flag (1 = Nana); payload[0x3A] raw X (s8)
"""
import argparse
import collections
import hashlib
import json
import os
import struct
import sys

DATASET_ID = "hf_slippi_melee_gcc_raw_stick_x_i8"
SERIES_ID = "gcc_raw_stick_x_i8"
HEADER = b"{U\x03raw[$U#l"
RAW_X_OFFSET = 0x3A
MIN_PRE_FRAME_SIZE = RAW_X_OFFSET + 1
MIN_VALUES = 1000
MAX_TOP_SHARE = 0.60
# Digital (box/keyboard-style) controllers emit a handful of fixed codes
# (observed 3-19 distinct values, e.g. 0/+-80); analog sticks emit 100+.
MIN_DISTINCT = 64


class SlpError(Exception):
    pass


def walk(data: bytes):
    """Return (version, player_types, frames) where frames maps
    port -> {frame: raw_x}; later pre-frame events for the same (frame, port)
    (netplay rollback re-sends) replace earlier ones."""
    if data[:11] != HEADER:
        raise SlpError("bad_header")
    raw_len = struct.unpack(">I", data[11:15])[0]
    start = 15
    end = start + raw_len if raw_len else len(data)  # 0 = unfinalized replay
    if end > len(data):
        raise SlpError("raw_truncated")
    if data[start] != 0x35:
        raise SlpError("no_payload_table")
    n = data[start + 1]
    if n < 1 or (n - 1) % 3:
        raise SlpError("bad_payload_table")
    sizes = {}
    for i in range(start + 2, start + 1 + n, 3):
        sizes[data[i]] = struct.unpack(">H", data[i + 1:i + 3])[0]
    if 0x37 not in sizes or 0x36 not in sizes:
        raise SlpError("missing_event_sizes")
    pre_size = sizes[0x37]
    pos = start + 1 + n
    version = None
    types = None
    frames: dict[int, dict[int, int]] = {}
    duplicates = 0
    followers = 0
    game_end = False
    while pos < end:
        cmd = data[pos]
        size = sizes.get(cmd)
        if size is None:
            if raw_len:
                raise SlpError(f"unknown_command_0x{cmd:02x}")
            break  # unfinalized stream ran into the metadata element
        if pos + 1 + size > end:
            if raw_len:
                raise SlpError("event_truncated")
            break
        if cmd == 0x37:
            if version is None:
                raise SlpError("pre_frame_before_game_start")
            if pre_size < MIN_PRE_FRAME_SIZE:
                raise SlpError("pre_frame_without_raw_x")
            p = pos + 1
            frame = struct.unpack(">i", data[p:p + 4])[0]
            port = data[p + 4]
            if data[p + 5]:
                followers += 1
            else:
                per = frames.setdefault(port, {})
                if frame in per:
                    duplicates += 1
                per[frame] = struct.unpack("b", data[p + RAW_X_OFFSET:p + RAW_X_OFFSET + 1])[0]
        elif cmd == 0x36:
            p = pos + 1
            version = tuple(data[p:p + 3])
            types = [data[p + 0x65 + 0x24 * i] for i in range(4)]
        elif cmd == 0x39:
            game_end = True
        pos += 1 + size
    if version is None:
        raise SlpError("no_game_start")
    return {"version": version, "player_types": types, "frames": frames,
            "rollback_duplicates": duplicates, "follower_events": followers,
            "game_end": game_end, "pre_frame_size": pre_size}


def extract(data: bytes):
    """Apply the recipe policy to one replay. Returns (info, samples, rejects)
    where samples is a list of (port, bytes) and rejects a list of
    (port_or_None, reason)."""
    info = walk(data)
    samples, rejects = [], []
    humans = [i for i, t in enumerate(info["player_types"]) if t == 0]
    for port in sorted(info["frames"]):
        if port not in humans:
            rejects.append((port, "non_human_port"))
            continue
        per = info["frames"][port]
        order = sorted(per)
        if order[-1] - order[0] + 1 != len(order):
            rejects.append((port, "frame_gap"))
            continue
        values = bytes((per[f] & 0xFF) for f in order)
        if len(values) < MIN_VALUES:
            rejects.append((port, "too_short"))
            continue
        counts = collections.Counter(values)
        if len(counts) < 2:
            rejects.append((port, "constant"))
            continue
        if len(counts) < MIN_DISTINCT:
            rejects.append((port, "digital_controller"))
            continue
        if counts.most_common(1)[0][1] / len(values) > MAX_TOP_SHARE:
            rejects.append((port, "idle_dominant_value"))
            continue
        samples.append((port, values, order[0], order[-1]))
    for port in humans:
        if port not in info["frames"]:
            rejects.append((port, "human_port_without_frames"))
    return info, samples, rejects


def synthetic_slp(version=(3, 7, 0), pre_size=0x3F, rollback=True, unknown=True):
    """Build a tiny .slp with two human ports, a Nana follower, a message
    splitter and a gecko-list event, plus a rolled-back duplicate frame."""
    table = [(0x36, 0x1A0), (0x37, pre_size), (0x38, 0x30), (0x39, 2), (0x10, 516), (0x3D, 7)]
    ev = bytearray([0x35, 1 + 3 * len(table)])
    for c, s in table:
        ev += bytes([c]) + struct.pack(">H", s)
    gs = bytearray(0x1A0)
    gs[0:3] = bytes(version)
    for i, t in enumerate([0, 3, 0, 3]):
        gs[0x65 + 0x24 * i] = t
    ev += b"\x36" + gs
    if unknown:
        ev += b"\x10" + bytes(516) + b"\x3d" + bytes(7)
    expect = {0: [], 2: []}
    for frame in range(-123, -123 + 1500):
        for port in (0, 2):
            x = ((frame * (port + 3)) % 211) - 105
            pf = bytearray(pre_size)
            pf[0:4] = struct.pack(">i", frame)
            pf[4] = port
            if pre_size > RAW_X_OFFSET:
                pf[RAW_X_OFFSET] = x & 0xFF
            if rollback and frame == 100 and port == 2 and pre_size > RAW_X_OFFSET:
                stale = bytearray(pf)
                stale[RAW_X_OFFSET] = 0x7F
                ev += b"\x37" + stale
            ev += b"\x37" + pf
            expect[port].append(x)
            if port == 0:  # Nana follower of port 0 with a junk raw X
                nana = bytearray(pf)
                nana[5] = 1
                if pre_size > RAW_X_OFFSET:
                    nana[RAW_X_OFFSET] = 0x55
                ev += b"\x37" + nana
            ev += b"\x38" + bytes(0x30)
    ev += b"\x39" + bytes(2)
    data = HEADER + struct.pack(">I", len(ev)) + bytes(ev) + b"U\x08metadata{}}"
    return data, expect


def selftest() -> None:
    data, expect = synthetic_slp()
    info, samples, rejects = extract(data)
    assert not rejects, rejects
    assert info["rollback_duplicates"] == 1 and info["follower_events"] == 1500
    assert [s[0] for s in samples] == [0, 2]
    for port, values, first, last in samples:
        assert first == -123 and last == 1376
        assert list(struct.unpack(f"{len(values)}b", values)) == expect[port]
    # unfinalized replay (raw length 0) must decode identically
    unfinal = data[:11] + b"\x00\x00\x00\x00" + data[15:]
    _, s2, _ = extract(unfinal)
    assert [x[1] for x in s2] == [x[1] for x in samples]
    # pre-frame payload too short for raw X must be rejected
    old, _ = synthetic_slp(version=(1, 0, 0), pre_size=0x34)
    try:
        extract(old)
        raise AssertionError("short pre-frame accepted")
    except SlpError as exc:
        assert str(exc) == "pre_frame_without_raw_x"
    # unknown command not in the table must be fatal for finalized replays
    bad = bytearray(data)
    bad[15 + 2 + 3 * 6 + 1 + 0x1A0] = 0x77
    try:
        walk(bytes(bad))
        raise AssertionError("unknown command accepted")
    except SlpError as exc:
        assert str(exc).startswith("unknown_command")
    print("selftest ok")


def read_sources(path):
    rows = []
    with open(path, encoding="utf-8") as fh:
        header = fh.readline().rstrip("\n").split("\t")
        for line in fh:
            rows.append(dict(zip(header, line.rstrip("\n").split("\t"))))
    return rows


def build(data_dir: str, sources: str) -> None:
    dl = os.path.join(data_dir, "downloads", DATASET_ID, "slp")
    out_dir = os.path.join(data_dir, "samples", DATASET_ID, SERIES_ID)
    index_dir = os.path.join(data_dir, "index", DATASET_ID)
    filt_dir = os.path.join(data_dir, "filtered", DATASET_ID)
    for d in (out_dir, index_dir, filt_dir):
        os.makedirs(d, exist_ok=True)
    for name in os.listdir(out_dir):
        os.remove(os.path.join(out_dir, name))
    reasons = collections.Counter()
    versions = collections.Counter()
    seen = {}
    rows = []
    games = []
    for src in read_sources(sources):
        key = src["replay_key"]
        with open(os.path.join(dl, src["sha256"] + ".slp"), "rb") as fh:
            data = fh.read()
        try:
            info, samples, rejects = extract(data)
        except SlpError as exc:
            reasons[f"game:{exc}"] += 1
            games.append({"replay_key": key, "status": f"rejected:{exc}"})
            continue
        versions[".".join(map(str, info["version"]))] += 1
        for port, why in rejects:
            reasons[f"port:{why}"] += 1
        kept = []
        for port, values, first, last in samples:
            digest = hashlib.sha256(values).hexdigest()
            if digest in seen:
                reasons["port:duplicate_stream"] += 1
                continue
            seen[digest] = key
            name = f"{key}_p{port + 1}.i8"
            with open(os.path.join(out_dir, name), "wb") as fh:
                fh.write(values)
            signed = struct.unpack(f"{len(values)}b", values)
            top = collections.Counter(values).most_common(1)[0][1] / len(values)
            rows.append({
                "dataset_id": DATASET_ID, "series_id": SERIES_ID,
                "sample_path": os.path.relpath(os.path.join(out_dir, name), data_dir),
                "numeric_kind": "int", "bit_width": 8, "endianness": "little",
                "element_size_bytes": 1, "sample_size_bytes": len(values),
                "value_count": len(values), "replay_key": key, "port": port + 1,
                "first_frame": first, "last_frame": last,
                "slippi_version": ".".join(map(str, info["version"])),
                "min": min(signed), "max": max(signed),
                "top_value_share": round(top, 6), "sha256": digest,
            })
            kept.append(port + 1)
        games.append({"replay_key": key, "status": "ok" if kept else "no_samples",
                      "version": ".".join(map(str, info["version"])), "ports_kept": kept,
                      "rollback_duplicates": info["rollback_duplicates"],
                      "follower_events": info["follower_events"], "game_end": info["game_end"]})
    rows.sort(key=lambda r: r["sample_path"])
    with open(os.path.join(index_dir, "samples.jsonl"), "w", encoding="utf-8") as fh:
        for r in rows:
            fh.write(json.dumps(r, sort_keys=True) + "\n")
    with open(os.path.join(filt_dir, "games.jsonl"), "w", encoding="utf-8") as fh:
        for g in games:
            fh.write(json.dumps(g, sort_keys=True) + "\n")
    counts = sorted(r["value_count"] for r in rows)
    summary = {
        "replays": len(games), "samples": len(rows), "total_values": sum(counts),
        "median_values": counts[len(counts) // 2] if counts else 0,
        "min_values": counts[0] if counts else 0, "max_values": counts[-1] if counts else 0,
        "reject_reasons": dict(sorted(reasons.items())),
        "slippi_versions": dict(sorted(versions.items())),
        "rollback_duplicate_events": sum(g.get("rollback_duplicates", 0) for g in games),
    }
    with open(os.path.join(filt_dir, "build_summary.json"), "w", encoding="utf-8") as fh:
        json.dump(summary, fh, indent=1, sort_keys=True)
    print(json.dumps(summary, indent=1, sort_keys=True))
    if not rows:
        raise SystemExit("no samples built")


def main() -> None:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("selftest")
    b = sub.add_parser("build")
    b.add_argument("--data-dir", required=True)
    b.add_argument("--sources", required=True)
    i = sub.add_parser("inspect")
    i.add_argument("files", nargs="+")
    args = ap.parse_args()
    if args.cmd == "selftest":
        selftest()
    elif args.cmd == "build":
        build(args.data_dir, args.sources)
    else:
        for path in args.files:
            with open(path, "rb") as fh:
                data = fh.read()
            info, samples, rejects = extract(data)
            print(os.path.basename(path), info["version"], info["player_types"], info["pre_frame_size"],
                  "dups", info["rollback_duplicates"], "nana", info["follower_events"], "end", info["game_end"], rejects)
            for port, values, first, last in samples:
                c = collections.Counter(struct.unpack(f"{len(values)}b", values))
                print("  port", port + 1, len(values), first, last, "top", c.most_common(3),
                      round(c.most_common(1)[0][1] / len(values), 3), min(c), max(c))


if __name__ == "__main__":
    sys.exit(main())
