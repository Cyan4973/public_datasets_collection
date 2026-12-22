#!/usr/bin/env python3
"""Pure-stdlib Slippi (.slp) walker and builder for per-frame damage percent (float32).

.slp layout (Project Slippi replay spec): UBJSON object header
b'{U\\x03raw[$U#l' + big-endian u32 length L, then L bytes of the raw event
stream, then the UBJSON 'metadata' element (player tags etc., never read).
The raw stream starts with the 0x35 Event Payloads event: one byte N (size of
this payload), then (N-1)/3 entries of (command u8, payload size u16 BE).
Every later event is a command byte followed by exactly its table payload
size, so other commands (0x37 pre-frame, 0x10 message splitter, 0x3A item
update, 0x3C frame bookend, 0x3D gecko list, ...) are skipped by size.

Fields used (payload offsets = spec offset minus the command byte):
  0x36 Game Start   payload[0:3] version major/minor/build;
                    payload[0x65 + 0x24*i] player type (0 human, 1 CPU, 2 demo, 3 empty)
  0x38 Post-Frame   payload[0:4] frame (i32 BE); payload[4] port (0-3);
                    payload[5] follower flag (1 = Nana);
                    payload[0x15:0x19] percent (float32 BE; spec offset 0x16)

Percent is copied bit-exactly: the 4 big-endian bytes are reversed to
little-endian, never round-tripped through a Python float.
"""
import argparse
import collections
import hashlib
import json
import math
import os
import struct
import sys

DATASET_ID = "hf_slippi_melee_post_frame_damage_percent_f32"
SERIES_ID = "damage_percent_f32"
HEADER = b"{U\x03raw[$U#l"
PERCENT_OFFSET = 0x15
MIN_POST_FRAME_SIZE = PERCENT_OFFSET + 4
MIN_VALUES = 1000
MAX_PERCENT = 999.0  # the in-game counter caps at 999%


class SlpError(Exception):
    pass


def walk(data: bytes):
    """Return dict with version, player_types and frames (port -> {frame: 4 BE bytes});
    a later post-frame event for the same (frame, port) (netplay rollback re-send)
    replaces the earlier one."""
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
    if 0x38 not in sizes or 0x36 not in sizes:
        raise SlpError("missing_event_sizes")
    post_size = sizes[0x38]
    if post_size < MIN_POST_FRAME_SIZE:
        raise SlpError("post_frame_without_percent")
    pos = start + 1 + n
    version = None
    types = None
    frames: dict[int, dict[int, bytes]] = {}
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
        if cmd == 0x38:
            if version is None:
                raise SlpError("post_frame_before_game_start")
            p = pos + 1
            frame = struct.unpack(">i", data[p:p + 4])[0]
            port = data[p + 4]
            if data[p + 5]:
                followers += 1
            else:
                per = frames.setdefault(port, {})
                if frame in per:
                    duplicates += 1
                per[frame] = data[p + PERCENT_OFFSET:p + PERCENT_OFFSET + 4]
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
            "game_end": game_end, "post_frame_size": post_size}


def f16_recoverable(v: float) -> bool:
    try:
        return struct.unpack("<e", struct.pack("<e", v))[0] == v
    except OverflowError:
        return False


def stats(le: bytes):
    vals = struct.unpack(f"<{len(le) // 4}f", le)
    counts = collections.Counter(le[i:i + 4] for i in range(0, len(le), 4))
    runs = 1 + sum(1 for a, b in zip(vals, vals[1:]) if a != b)
    return {
        "min": min(vals), "max": max(vals),
        "top_value_share": round(counts.most_common(1)[0][1] / len(vals), 6),
        "distinct_values": len(counts), "runs": runs,
        "f16_recoverable_fraction": round(sum(1 for v in vals if f16_recoverable(v)) / len(vals), 6),
        "integer_fraction": round(sum(1 for v in vals if v == int(v)) / len(vals), 6),
    }


def extract(data: bytes):
    """Apply the recipe policy to one replay. Returns (info, samples, rejects):
    samples = [(port, le_bytes, first_frame, last_frame)], rejects = [(port, reason)]."""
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
        if len(order) < MIN_VALUES:
            rejects.append((port, "too_short"))
            continue
        be = b"".join(per[f] for f in order)
        le = b"".join(be[i:i + 4][::-1] for i in range(0, len(be), 4))
        vals = struct.unpack(f"<{len(order)}f", le)
        if any(not math.isfinite(v) or v < 0.0 or v > MAX_PERCENT for v in vals):
            # never observed; a corrupt payload would show up here
            rejects.append((port, "percent_out_of_range"))
            continue
        if len(set(vals)) < 2:
            rejects.append((port, "constant"))
            continue
        samples.append((port, le, order[0], order[-1]))
    for port in humans:
        if port not in info["frames"]:
            rejects.append((port, "human_port_without_frames"))
    return info, samples, rejects


def synthetic_slp(version=(3, 7, 0), post_size=0x48, rollback=True, unknown=True, cpu_port=True):
    """Tiny .slp: human ports 0 and 2, optional CPU port 1, a Nana follower of
    port 0, pre-frame, message-splitter and gecko events, and a rolled-back
    duplicate post-frame whose stale percent must be replaced."""
    table = [(0x36, 0x1A0), (0x37, 0x40), (0x38, post_size), (0x39, 2), (0x10, 516), (0x3D, 7)]
    ev = bytearray([0x35, 1 + 3 * len(table)])
    for c, s in table:
        ev += bytes([c]) + struct.pack(">H", s)
    gs = bytearray(0x1A0)
    gs[0:3] = bytes(version)
    for i, t in enumerate([0, 1 if cpu_port else 3, 0, 3]):
        gs[0x65 + 0x24 * i] = t
    ev += b"\x36" + gs
    if unknown:
        ev += b"\x10" + bytes(516) + b"\x3d" + bytes(7)
    ports = (0, 1, 2) if cpu_port else (0, 2)
    expect = {0: [], 2: []}
    for frame in range(-123, -123 + 1500):
        for port in ports:
            pre = bytearray(0x40)
            pre[0:4] = struct.pack(">i", frame)
            pre[4] = port
            pre[0x15:0x19] = struct.pack(">f", 77.0)  # decoy in the pre-frame event
            ev += b"\x37" + pre
            # staircase with stale-move fractions, reset to 0 at frame 700
            pct = 0.0 if frame < 0 else float(struct.unpack(">f", struct.pack(">f", ((frame % 700) // 50) * (4.5523 + port)))[0])
            pf = bytearray(max(post_size, 0x20))
            pf[0:4] = struct.pack(">i", frame)
            pf[4] = port
            pf[0x14] = 0xAB  # neighbour bytes must not leak in
            pf[PERCENT_OFFSET:PERCENT_OFFSET + 4] = struct.pack(">f", pct)
            pf[0x19] = 0xCD
            pf = pf[:post_size]
            if rollback and frame == 100 and port == 2:
                stale = bytearray(pf)
                stale[PERCENT_OFFSET:PERCENT_OFFSET + 4] = struct.pack(">f", 555.5)
                ev += b"\x38" + stale
            ev += b"\x38" + pf
            if port in expect:
                expect[port].append(pct)
            if port == 0:  # Nana follower of port 0 with junk percent
                nana = bytearray(pf)
                nana[5] = 1
                nana[PERCENT_OFFSET:PERCENT_OFFSET + 4] = struct.pack(">f", 321.0)
                ev += b"\x38" + nana
    ev += b"\x39" + bytes(2)
    data = HEADER + struct.pack(">I", len(ev)) + bytes(ev) + b"U\x08metadata{}}"
    return data, expect


def selftest() -> None:
    data, expect = synthetic_slp()
    info, samples, rejects = extract(data)
    assert rejects == [(1, "non_human_port")], rejects
    assert info["rollback_duplicates"] == 1 and info["follower_events"] == 1500
    assert [s[0] for s in samples] == [0, 2]
    for port, le, first, last in samples:
        assert first == -123 and last == 1376
        got = list(struct.unpack(f"<{len(le) // 4}f", le))
        assert got == expect[port], port
        assert 321.0 not in got and 555.5 not in got and 77.0 not in got
    # exact byte layout of one known value
    assert samples[0][1][4 * 173:4 * 174] == struct.pack("<f", 4.5523)
    # unfinalized replay (raw length 0) must decode identically
    unfinal = data[:11] + b"\x00\x00\x00\x00" + data[15:]
    _, s2, _ = extract(unfinal)
    assert [x[1] for x in s2] == [x[1] for x in samples]
    # post-frame payload too short for percent must be rejected
    short, _ = synthetic_slp(post_size=0x14, cpu_port=False)
    try:
        extract(short)
        raise AssertionError("short post-frame accepted")
    except SlpError as exc:
        assert str(exc) == "post_frame_without_percent"
    # unknown command not in the table must be fatal for finalized replays
    bad = bytearray(data)
    bad[15 + 2 + 3 * 6 + 1 + 0x1A0] = 0x77
    try:
        walk(bytes(bad))
        raise AssertionError("unknown command accepted")
    except SlpError as exc:
        assert str(exc).startswith("unknown_command")
    # f16 helper sanity
    assert f16_recoverable(17.0) and f16_recoverable(0.0) and not f16_recoverable(float(struct.unpack("<f", struct.pack("<f", 4.5523))[0]))
    print("selftest ok")


def read_sources(path):
    rows = []
    with open(path, encoding="utf-8") as fh:
        header = fh.readline().rstrip("\n").split("\t")
        for line in fh:
            rows.append(dict(zip(header, line.rstrip("\n").split("\t"))))
    return rows


def quantiles(xs):
    xs = sorted(xs)
    if not xs:
        return {}
    pick = lambda q: xs[min(len(xs) - 1, int(q * (len(xs) - 1) + 0.5))]
    return {"min": xs[0], "p10": pick(0.1), "median": pick(0.5), "p90": pick(0.9), "max": xs[-1]}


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
    f16_total = 0
    int_total = 0
    for src in read_sources(sources):
        sha = src["sha256"]
        key = sha[:16]
        with open(os.path.join(dl, sha + ".slp"), "rb") as fh:
            data = fh.read()
        try:
            info, samples, rejects = extract(data)
        except SlpError as exc:
            reasons[f"game:{exc}"] += 1
            games.append({"replay": key, "status": f"rejected:{exc}"})
            continue
        ver = ".".join(map(str, info["version"]))
        versions[ver] += 1
        for port, why in rejects:
            reasons[f"port:{why}"] += 1
        kept = []
        for port, le, first, last in samples:
            digest = hashlib.sha256(le).hexdigest()
            if digest in seen:
                reasons["port:duplicate_stream"] += 1
                continue
            seen[digest] = key
            name = f"{key}_p{port + 1}.f32"
            with open(os.path.join(out_dir, name), "wb") as fh:
                fh.write(le)
            st = stats(le)
            n = len(le) // 4
            f16_total += round(st["f16_recoverable_fraction"] * n)
            int_total += round(st["integer_fraction"] * n)
            rows.append({
                "dataset_id": DATASET_ID, "series_id": SERIES_ID,
                "sample_path": os.path.relpath(os.path.join(out_dir, name), data_dir),
                "numeric_kind": "float", "bit_width": 32, "endianness": "little",
                "float_format": "ieee754", "element_size_bytes": 4,
                "sample_size_bytes": len(le), "value_count": n,
                "replay_sha256_prefix": key, "port": port + 1,
                "first_frame": first, "last_frame": last, "slippi_version": ver,
                **st, "sha256": digest,
            })
            kept.append(port + 1)
        games.append({"replay": key, "status": "ok" if kept else "no_samples", "version": ver,
                      "ports_kept": kept, "rollback_duplicates": info["rollback_duplicates"],
                      "follower_events": info["follower_events"], "game_end": info["game_end"]})
    rows.sort(key=lambda r: r["sample_path"])
    with open(os.path.join(index_dir, "samples.jsonl"), "w", encoding="utf-8") as fh:
        for r in rows:
            fh.write(json.dumps(r, sort_keys=True) + "\n")
    with open(os.path.join(filt_dir, "games.jsonl"), "w", encoding="utf-8") as fh:
        for g in games:
            fh.write(json.dumps(g, sort_keys=True) + "\n")
    counts = [r["value_count"] for r in rows]
    total = sum(counts)
    summary = {
        "replays": len(games), "samples": len(rows), "total_values": total,
        "total_bytes": 4 * total, "value_count": quantiles(counts),
        "reject_reasons": dict(sorted(reasons.items())),
        "slippi_versions": dict(sorted(versions.items())),
        "rollback_duplicate_events": sum(g.get("rollback_duplicates", 0) for g in games),
        "nana_follower_events_skipped": sum(g.get("follower_events", 0) for g in games),
        "top_value_share": quantiles([r["top_value_share"] for r in rows]),
        "samples_top_share_ge_0.8": sum(1 for r in rows if r["top_value_share"] >= 0.8),
        "f16_recoverable_fraction_per_sample": quantiles([r["f16_recoverable_fraction"] for r in rows]),
        "samples_f16_recoverable_gt_0.9": sum(1 for r in rows if r["f16_recoverable_fraction"] > 0.9),
        "f16_recoverable_fraction_overall": round(f16_total / total, 6) if total else None,
        "integer_fraction_overall": round(int_total / total, 6) if total else None,
        "runs_per_sample": quantiles([r["runs"] for r in rows]),
        "distinct_values_per_sample": quantiles([r["distinct_values"] for r in rows]),
        "max_percent": max((r["max"] for r in rows), default=None),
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
            print(os.path.basename(path)[:16], info["version"], info["player_types"], info["post_frame_size"],
                  "dups", info["rollback_duplicates"], "nana", info["follower_events"], "end", info["game_end"], rejects)
            for port, le, first, last in samples:
                print("  port", port + 1, len(le) // 4, first, last, json.dumps(stats(le)))


if __name__ == "__main__":
    sys.exit(main())
