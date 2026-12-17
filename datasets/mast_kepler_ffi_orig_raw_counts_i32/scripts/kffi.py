#!/usr/bin/env python3
"""Kepler ffi-orig helper: discovery selection, payload checks and sample build.

Pure standard library. Subcommands:
  pick-ffis       listing.html + primary-header probes -> the 8 pinned FFIs (stem, quarter, season)
  discover        pick-ffis + per-channel header probes (SKYGROUP) -> selection.tsv on stdout
  check-primary   validate a fetched primary header (first 17,280 bytes) of one FFI
  check-hdu       validate a fetched channel HDU piece (header + data, no padding)
  build           emit little-endian int32 samples + samples.jsonl + ingest stats
"""
from __future__ import annotations

import argparse
import array
import hashlib
import json
import re
import sys
from pathlib import Path

DATASET_ID = "mast_kepler_ffi_orig_raw_counts_i32"
SERIES_ID = "kepler_ffi_orig_raw_counts_i32"
BLOCK = 2880
PRIMARY_BYTES = 6 * BLOCK            # 17,280: primary header, NAXIS = 0
EXT_HEADER_BYTES = 4 * BLOCK         # 11,520: per-channel IMAGE header
NAXIS1, NAXIS2 = 1132, 1070
VALUES = NAXIS1 * NAXIS2             # 1,211,240
DATA_BYTES = VALUES * 4              # 4,844,960
DATA_PADDED = -(-DATA_BYTES // BLOCK) * BLOCK  # 4,847,040
HDU_STRIDE = EXT_HEADER_BYTES + DATA_PADDED    # 4,858,560
PIECE_BYTES = EXT_HEADER_BYTES + DATA_BYTES    # 4,856,480 fetched per channel
FILE_BYTES = PRIMARY_BYTES + 84 * HDU_STRIDE   # 408,136,320
NUM_FRAMES = 270

# Per-FFI channel sets are chosen by skygroup (see select_channels): every one
# of the 84 skygroups exactly once, never on module 3 (channels 5-8, failed
# January 2010), at most 11 channels per FFI. One view per skygroup because
# Kepler's 4-fold focal-plane symmetry puts a skygroup on the same pixel
# orientation in every season (same CD matrix, CRVAL within ~7 px), so a second
# view would be a near pixel-aligned re-exposure of the same sky.
CHANNELS_PER_FFI = 11
DEAD_CHANNELS = {5, 6, 7, 8}
# Quarters kept: two per season (season = QUARTER mod 4 cycle), 2009-2012.
QUARTERS = [2, 4, 5, 7, 10, 12, 13, 15]

# Kepler module numbering skips the four corner positions (1, 5, 21, 25).
MODULES = [2, 3, 4, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15, 16, 17, 18, 19, 20, 22, 23, 24]


def module_output(channel: int) -> tuple[int, int]:
    return MODULES[(channel - 1) // 4], (channel - 1) % 4 + 1


def hdu_offset(channel: int) -> int:
    return PRIMARY_BYTES + (channel - 1) * HDU_STRIDE


def parse_header(raw: bytes, limit: int) -> tuple[dict, int]:
    """Return (keyword -> raw value string, header length in bytes)."""
    cards: dict[str, str] = {}
    for pos in range(0, min(len(raw), limit), 80):
        card = raw[pos:pos + 80].decode("ascii")
        key = card[:8].rstrip()
        if key == "END":
            return cards, -(-(pos + 80) // BLOCK) * BLOCK
        if card[8:10] == "= ":
            value = card[10:]
            if value.lstrip().startswith("'"):
                m = re.match(r"\s*'((?:[^']|'')*)'", value)
                value = m.group(1).replace("''", "'").rstrip() if m else value
            else:
                value = value.split("/", 1)[0].strip()
            cards.setdefault(key, value)
    raise ValueError("END card not found within header limit")


def as_int(cards: dict, key: str) -> int:
    if key not in cards:
        raise ValueError(f"missing keyword {key}")
    return int(cards[key])


def check_primary(raw: bytes, quarter: int | None = None) -> dict:
    if len(raw) != PRIMARY_BYTES:
        raise ValueError(f"primary piece is {len(raw)} bytes, expected {PRIMARY_BYTES}")
    cards, hlen = parse_header(raw, PRIMARY_BYTES)
    want = {"SIMPLE": "T", "BITPIX": "8", "NAXIS": "0", "NEXTEND": "84", "TELESCOP": "Kepler",
            "DATATYPE": "ffi", "NUM_FFI": "270", "OBSMODE": "full frame image"}
    for key, val in want.items():
        if cards.get(key) != val:
            raise ValueError(f"primary {key}={cards.get(key)!r}, expected {val!r}")
    if hlen != PRIMARY_BYTES:
        raise ValueError(f"primary header spans {hlen} bytes, expected {PRIMARY_BYTES}")
    if quarter is not None and as_int(cards, "QUARTER") != quarter:
        raise ValueError(f"primary QUARTER={cards.get('QUARTER')} expected {quarter}")
    return cards


def check_hdu_header(raw: bytes, channel: int, skygroup: int | None = None) -> dict:
    cards, hlen = parse_header(raw, EXT_HEADER_BYTES)
    if hlen != EXT_HEADER_BYTES:
        raise ValueError(f"channel header spans {hlen} bytes, expected {EXT_HEADER_BYTES}")
    module, output = module_output(channel)
    want = {"XTENSION": "IMAGE", "BITPIX": "32", "NAXIS": "2", "NAXIS1": str(NAXIS1), "NAXIS2": str(NAXIS2),
            "PCOUNT": "0", "GCOUNT": "1", "EXTNAME": "CHANNEL", "CHANNEL": str(channel), "MODULE": str(module),
            "OUTPUT": str(output), "NUM_FRM": str(NUM_FRAMES)}
    for key, val in want.items():
        if cards.get(key) != val:
            raise ValueError(f"channel {channel} header {key}={cards.get(key)!r}, expected {val!r}")
    for key in ("BZERO", "BSCALE", "BLANK"):
        if key in cards:
            raise ValueError(f"channel {channel} header carries unexpected {key}={cards[key]}")
    if skygroup is not None and as_int(cards, "SKYGROUP") != skygroup:
        raise ValueError(f"channel {channel} header SKYGROUP={cards.get('SKYGROUP')}, selection says {skygroup}")
    return cards


def decode_data(raw: bytes) -> array.array:
    if len(raw) != DATA_BYTES:
        raise ValueError(f"data block is {len(raw)} bytes, expected {DATA_BYTES}")
    values = array.array("i")
    if values.itemsize != 4:
        raise SystemExit("platform int is not 32-bit")
    values.frombytes(raw)
    if sys.byteorder == "little":
        values.byteswap()  # FITS is big-endian
    return values


def stats(values) -> dict:
    lo = min(values)
    hi = max(values)
    nonpos = sum(1 for v in values if v <= 0)
    above24 = sum(1 for v in values if v >= 1 << 24)
    above16 = sum(1 for v in values if v >= 1 << 16)
    distinct = len(set(values))
    n = len(values)
    mean = sum(values) / n
    return {"min": lo, "max": hi, "mean": round(mean, 3), "distinct_values": distinct,
            "nonpositive_values": nonpos, "fraction_ge_2p16": round(above16 / n, 6),
            "fraction_ge_2p24": round(above24 / n, 8)}


def validate_stats(st: dict, label: str) -> None:
    if st["min"] < 0:
        raise ValueError(f"{label}: negative raw count {st['min']} (raw co-adds cannot be negative)")
    if st["nonpositive_values"] > VALUES // 100:
        raise ValueError(f"{label}: {st['nonpositive_values']} zero values (>1%)")
    if st["min"] == st["max"] or st["distinct_values"] < 1000:
        raise ValueError(f"{label}: degenerate ({st['distinct_values']} distinct values)")
    if st["max"] < 1 << 17:
        raise ValueError(f"{label}: hollow int32 sample (max {st['max']} < 2^17)")


def read_selection(path: Path) -> list[dict]:
    rows = []
    lines = path.read_text().splitlines()
    head = lines[0].split("\t")
    for line in lines[1:]:
        if line.strip():
            rows.append(dict(zip(head, line.split("\t"))))
    for r in rows:
        for k in ("quarter", "season", "channel", "skygroup", "module", "output", "file_bytes", "range_start",
                  "range_bytes"):
            r[k] = int(r[k])
    return rows


def piece_name(row: dict) -> str:
    return f"{row['stem']}_ch{row['channel']:02d}.hdu"


def sample_name(row: dict) -> str:
    return f"{row['stem']}_q{row['quarter']:02d}_ch{row['channel']:02d}.bin"


# --------------------------------------------------------------------------- discover
def pick_ffis(listing_path: str, probe_dir: str) -> list[tuple[str, int, int, int]]:
    """The middle paired science FFI (timestamp order) of each kept quarter."""
    listing = Path(listing_path).read_text(errors="replace")
    orig = set(re.findall(r"(kplr\d{13})_ffi-orig\.fits", listing))
    cal = set(re.findall(r"(kplr\d{13})_ffi-cal\.fits", listing))
    science = sorted(orig & cal)
    print(f"# listing: {len(orig)} ffi-orig, {len(cal)} ffi-cal, {len(science)} paired", file=sys.stderr)
    by_quarter: dict[int, list[tuple[str, int, int]]] = {}
    for stem in science:
        raw = (Path(probe_dir) / f"{stem}.primary").read_bytes()
        cards = check_primary(raw)
        resp = (Path(probe_dir) / f"{stem}.headers").read_text(errors="replace")
        m = re.findall(r"(?im)^content-range:\s*bytes\s+0-17279/(\d+)", resp)
        if not m:
            raise SystemExit(f"{stem}: no Content-Range total in probe response")
        q = as_int(cards, "QUARTER")
        by_quarter.setdefault(q, []).append((stem, as_int(cards, "SEASON"), int(m[-1])))
    picked = []
    for q in QUARTERS:
        group = sorted(by_quarter.get(q, []))
        if not group:
            raise SystemExit(f"no paired science FFI for quarter {q}")
        stem, season, total = group[len(group) // 2]
        if total != FILE_BYTES:
            raise SystemExit(f"{stem}: file size {total} != {FILE_BYTES}")
        picked.append((stem, q, season, total))
    seasons = [p[2] for p in picked]
    if any(seasons.count(x) != 2 for x in seasons):
        raise SystemExit(f"kept quarters do not give two FFIs per season: {seasons}")
    return picked


def select_channels(skymaps: list[dict[int, int]]) -> list[dict[int, int]]:
    """Deterministic per-FFI channel choice; returns, per FFI, {channel: skygroup}.

    skymaps[f] maps channel -> SKYGROUP for FFI f (FFIs in QUARTERS order).
    Each skygroup 1..84 is placed exactly once: g goes to FFI (g-1) mod 8, or
    to the next FFI in cyclic order when g sits on module 3 in that FFI's
    season or the FFI already holds CHANNELS_PER_FFI channels.
    """
    n = len(skymaps)
    inv = []
    for m in skymaps:
        if sorted(m) != list(range(1, 85)) or sorted(m.values()) != list(range(1, 85)):
            raise SystemExit("channel -> SKYGROUP map is not a permutation of 1..84")
        inv.append({g: c for c, g in m.items()})
    taken: list[dict[int, int]] = [{} for _ in range(n)]

    def ok(f: int, g: int) -> bool:
        return inv[f][g] not in DEAD_CHANNELS and len(taken[f]) < CHANNELS_PER_FFI

    for g in range(1, 85):
        for k in range(n):
            f = (g - 1 + k) % n
            if ok(f, g):
                taken[f][inv[f][g]] = g
                break
        else:
            raise SystemExit(f"skygroup {g} could not be placed")
    return taken


def cmd_pick_ffis(args) -> int:
    for stem, q, season, _ in pick_ffis(args.listing, args.probe_dir):
        print(f"{stem}\t{q}\t{season}")
    return 0


def cmd_discover(args) -> int:
    picked = pick_ffis(args.listing, args.probe_dir)
    skymaps = []
    for stem, _, _, _ in picked:
        m = {}
        for ch in range(1, 85):
            raw = (Path(args.channel_probe_dir) / f"{stem}_ch{ch:02d}.hdr").read_bytes()
            if len(raw) != EXT_HEADER_BYTES:
                raise SystemExit(f"{stem} ch{ch}: header probe is {len(raw)} bytes")
            cards, _ = parse_header(raw, EXT_HEADER_BYTES)
            if as_int(cards, "CHANNEL") != ch or cards.get("EXTNAME") != "CHANNEL":
                raise SystemExit(f"{stem} ch{ch}: probe is not that channel's header")
            m[ch] = as_int(cards, "SKYGROUP")
        skymaps.append(m)
    chosen = select_channels(skymaps)
    distinct = {g for t in chosen for g in t.values()}
    print(f"# {sum(len(t) for t in chosen)} samples, {len(distinct)} distinct skygroups", file=sys.stderr)
    print("stem\tquarter\tseason\tchannel\tskygroup\tmodule\toutput\tfile_bytes\trange_start\trange_bytes")
    for (stem, q, season, total), t in zip(picked, chosen):
        for ch in sorted(t):
            module, output = module_output(ch)
            print(f"{stem}\t{q}\t{season}\t{ch}\t{t[ch]}\t{module}\t{output}\t{total}\t{hdu_offset(ch)}\t{PIECE_BYTES}")
    return 0


# --------------------------------------------------------------------------- checks
def cmd_check_primary(args) -> int:
    cards = check_primary(Path(args.path).read_bytes(), args.quarter)
    print(f"primary ok {Path(args.path).name} QUARTER={cards['QUARTER']} SEASON={cards.get('SEASON')} DATE-OBS={cards.get('DATE-OBS')}")
    return 0


def cmd_check_hdu(args) -> int:
    raw = Path(args.path).read_bytes()
    if len(raw) != PIECE_BYTES:
        raise SystemExit(f"{args.path}: {len(raw)} bytes, expected {PIECE_BYTES}")
    check_hdu_header(raw[:EXT_HEADER_BYTES], args.channel, args.skygroup)
    values = decode_data(raw[EXT_HEADER_BYTES:])
    st = stats(values)
    validate_stats(st, Path(args.path).name)
    print(f"hdu ok {Path(args.path).name} min={st['min']} max={st['max']} distinct={st['distinct_values']}")
    return 0


# --------------------------------------------------------------------------- build
def cmd_build(args) -> int:
    rows = read_selection(Path(args.selection))
    hdu_dir = Path(args.hdu_dir)
    data_root = Path(args.data_root)
    series_dir = Path(args.samples_dir) / SERIES_ID
    series_dir.mkdir(parents=True, exist_ok=True)
    for old in series_dir.glob("*.bin"):
        old.unlink()
    index_path = Path(args.index)
    index_path.parent.mkdir(parents=True, exist_ok=True)
    stats_path = Path(args.stats)
    stats_path.parent.mkdir(parents=True, exist_ok=True)
    inventory = {}
    for line in Path(args.inventory).read_text().splitlines()[1:]:
        parts = line.split("\t")
        inventory[parts[0]] = parts
    out_rows = []
    total_bytes = 0
    global_max = 0
    global_above24 = 0
    for row in rows:
        primary = check_primary((hdu_dir / f"{row['stem']}.primary").read_bytes(), row["quarter"])
        name = piece_name(row)
        raw = (hdu_dir / name).read_bytes()
        if len(raw) != row["range_bytes"] or len(raw) != PIECE_BYTES:
            raise SystemExit(f"{name}: size {len(raw)} != {PIECE_BYTES}")
        sha = hashlib.sha256(raw).hexdigest()
        if name not in inventory or inventory[name][2] != sha:
            raise SystemExit(f"{name}: sha256 not matching download inventory")
        cards = check_hdu_header(raw[:EXT_HEADER_BYTES], row["channel"], row["skygroup"])
        values = decode_data(raw[EXT_HEADER_BYTES:])
        st = stats(values)
        validate_stats(st, name)
        out = values.tobytes() if sys.byteorder == "little" else _swap(values)
        sample = series_dir / sample_name(row)
        sample.write_bytes(out)
        total_bytes += len(out)
        global_max = max(global_max, st["max"])
        global_above24 += round(st["fraction_ge_2p24"] * VALUES)
        rec = {
            "dataset_id": DATASET_ID,
            "series_id": SERIES_ID,
            "sample_path": str(sample.relative_to(data_root)),
            "numeric_kind": "int",
            "bit_width": 32,
            "endianness": "little",
            "element_size_bytes": 4,
            "sample_size_bytes": len(out),
            "value_count": VALUES,
            "shape": [NAXIS2, NAXIS1],
            "axes": ["ccd_row", "ccd_column"],
            "source_file": f"{row['stem']}_ffi-orig.fits",
            "source_hdu_offset": row["range_start"],
            "source_piece_sha256": sha,
            "quarter": row["quarter"],
            "season": row["season"],
            "date_obs": primary.get("DATE-OBS"),
            "channel": row["channel"],
            "module": row["module"],
            "output": row["output"],
            "skygroup": as_int(cards, "SKYGROUP"),
            "num_frm": NUM_FRAMES,
            "sha256": hashlib.sha256(out).hexdigest(),
        }
        rec.update(st)
        out_rows.append(rec)
        print(f"sample {sample.name} q={row['quarter']} ch={row['channel']} min={st['min']} max={st['max']} "
              f"distinct={st['distinct_values']} frac>=2^24={st['fraction_ge_2p24']}")
    with open(index_path, "w") as fh:
        for rec in out_rows:
            fh.write(json.dumps(rec, sort_keys=True) + "\n")
    summary = {"dataset_id": DATASET_ID, "samples": len(out_rows), "values": len(out_rows) * VALUES,
               "bytes": total_bytes, "max": global_max, "values_ge_2p24": global_above24,
               "files": sorted({r["stem"] for r in rows}),
               "distinct_skygroups": len({r["skygroup"] for r in rows}),
               "channels_per_file": {s: [r["channel"] for r in rows if r["stem"] == s]
                                     for s in sorted({r["stem"] for r in rows})}}
    stats_path.write_text(json.dumps(summary, indent=2) + "\n")
    print(f"built samples={len(out_rows)} bytes={total_bytes} max={global_max} values_ge_2^24={global_above24}")
    return 0


def _swap(values: array.array) -> bytes:
    copy = array.array("i", values)
    copy.byteswap()
    return copy.tobytes()


def main() -> int:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("pick-ffis")
    p.add_argument("--listing", required=True)
    p.add_argument("--probe-dir", required=True)
    p = sub.add_parser("discover")
    p.add_argument("--listing", required=True)
    p.add_argument("--probe-dir", required=True)
    p.add_argument("--channel-probe-dir", required=True)
    p = sub.add_parser("check-primary")
    p.add_argument("path")
    p.add_argument("--quarter", type=int)
    p = sub.add_parser("check-hdu")
    p.add_argument("path")
    p.add_argument("--channel", type=int, required=True)
    p.add_argument("--skygroup", type=int)
    p = sub.add_parser("build")
    for k in ("selection", "hdu-dir", "inventory", "samples-dir", "index", "stats", "data-root"):
        p.add_argument(f"--{k}", required=True)
    args = ap.parse_args()
    try:
        return {"pick-ffis": cmd_pick_ffis, "discover": cmd_discover, "check-primary": cmd_check_primary,
                "check-hdu": cmd_check_hdu, "build": cmd_build}[args.cmd](args)
    except ValueError as exc:
        raise SystemExit(f"error: {exc}")


if __name__ == "__main__":
    sys.exit(main())
