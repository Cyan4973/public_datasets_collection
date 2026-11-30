#!/usr/bin/env python3
"""Shared helpers for the FAIR-MAST amm (EFIT wall-model induced current) recipe.

Subcommands (pure standard library; network I/O is done by curl in the shell
scripts, this module only parses what curl fetched):

  token <listing.xml>                      print NextContinuationToken (or nothing)
  shots <listing.xml>...                   print shot numbers of level1/shots/<n>.zarr/ prefixes
  make-layout <amm_dir> <out.json>         pin the reference layout (.zarray/.zattrs) from one shot
  tcutoff <tcutoff_0>                      print tcutoff (8-byte LE double)
  objects <layout> <shot> <listing.xml>    print the pinned object rows of one shot (TSV)
  check-meta <layout> <amm_dir>            .zattrs/.zarray of the group, time, tcutoff and 21 elements
  probe <layout> <amm_dir> <rows.tsv>      light data check on time/0, tcutoff/0, incon/0.0 (+0.1)
  windows <eligible.txt> <nbins>           equal-rank windows of eligible shots
  validate-downloads ...                   per-shot layout + Blosc header checks of downloads
  build ...                                decode, trim at tcutoff, check, write samples + index
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import re
import struct
import sys
from array import array

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import blosc_lz4  # noqa: E402

DATASET_ID = "fairmast_amm_efit_vessel_induced_current_f64"
SERIES_ID = "amm_efit_vessel_induced_current_f64"
BASE = "https://s3.echo.stfc.ac.uk/mast/level1/shots"

# Fixed element order (alphabetical by zarr array name) and channel counts.
ELEMENTS = [
    ("botcol", 1), ("endcrown_l", 1), ("endcrown_u", 1), ("incon", 10),
    ("lhorw", 6), ("mid", 12), ("p2larm1", 1), ("p2larm2", 1), ("p2larm3", 1),
    ("p2ldivpl1", 1), ("p2ldivpl2", 1), ("p2uarm1", 1), ("p2uarm2", 1),
    ("p2uarm3", 1), ("p2udivpl1", 1), ("p2udivpl2", 1), ("ring", 10),
    ("rodgr", 12), ("topcol", 1), ("uhorw", 6), ("vertw", 8),
]
N_CHANNELS = sum(n for _, n in ELEMENTS)  # 78
N_TIME = 30000
DT = 2.0e-4
TCUT_MIN = 0.2          # skip shots whose EFIT cut-off is below 0.2 s (tiny / not run)
ZERO_SHARE_MAX = 0.01   # per-channel exact-zero share allowed inside the kept span
MIN_DISTINCT = 1000     # per-channel distinct values inside the kept span
LAST_NONZERO_MIN = 0.9  # share of channels non-zero at the last kept index

assert N_CHANNELS == 78


class AmmError(ValueError):
    pass


# ----------------------------------------------------------------- listings
def list_token(path: str) -> str:
    m = re.search(r"<NextContinuationToken>(.*?)</NextContinuationToken>", open(path).read())
    return m.group(1) if m else ""


def list_shots(paths: list[str]) -> list[int]:
    out = set()
    for p in paths:
        for m in re.finditer(r"<Prefix>level1/shots/(\d+)\.zarr/</Prefix>", open(p).read()):
            out.add(int(m.group(1)))
    return sorted(out)


def list_objects(path: str) -> dict[str, tuple[int, str]]:
    x = open(path).read()
    if re.search(r"<IsTruncated>true</IsTruncated>", x):
        raise AmmError("amm listing truncated")
    out = {}
    for block in re.findall(r"<Contents>(.*?)</Contents>", x, re.S):
        key = re.search(r"<Key>(.*?)</Key>", block).group(1)
        etag = re.search(r"<ETag>(.*?)</ETag>", block).group(1).replace("&quot;", "").strip('"')
        size = int(re.search(r"<Size>(\d+)</Size>", block).group(1))
        out[key.split(".zarr/amm/", 1)[1]] = (size, etag)
    return out


# ------------------------------------------------------------------- layout
def load_json(path: str):
    with open(path) as fh:
        return json.load(fh)


def element_chunk_keys(zarray: dict) -> list[str]:
    shape, chunks = zarray["shape"], zarray["chunks"]
    if len(shape) == 1:
        return [str(c) for c in range(-(-shape[0] // chunks[0]))]
    return [f"{r}.{c}" for r in range(-(-shape[0] // chunks[0])) for c in range(-(-shape[1] // chunks[1]))]


ATTR_KEYS = ("units", "label", "signal_type", "source", "dims", "shape", "rank")


def make_layout(amm_dir: str, out: str) -> None:
    group = load_json(f"{amm_dir}/.zattrs")
    lay = {"group": {k: group[k] for k in ("name", "source", "format", "signal_type", "uda_name", "description")},
           "time_zarray": load_json(f"{amm_dir}/time/.zarray"),
           "tcutoff_zarray": load_json(f"{amm_dir}/tcutoff/.zarray"),
           "elements": {}}
    for name, nch in ELEMENTS:
        za = load_json(f"{amm_dir}/{name}/.zarray")
        at = load_json(f"{amm_dir}/{name}/.zattrs")
        desc = at["channel_descriptions"] if nch > 1 else [at["description"]]
        if len(desc) != nch:
            raise AmmError(f"{name}: {len(desc)} descriptions != {nch}")
        lay["elements"][name] = {"zarray": za, "attrs": {k: at.get(k) for k in ATTR_KEYS},
                                 "channel_descriptions": desc}
    with open(out, "w") as fh:
        json.dump(lay, fh, indent=1, sort_keys=True)
        fh.write("\n")


def check_meta(lay: dict, amm_dir: str) -> None:
    group = load_json(f"{amm_dir}/.zattrs")
    for k, v in lay["group"].items():
        if group.get(k) != v:
            raise AmmError(f"group attr {k}={group.get(k)!r} != {v!r}")
    if not re.fullmatch(r"amm\d{4}\.\d{2}", str(group.get("file_name"))):
        raise AmmError(f"unexpected IDA file name {group.get('file_name')!r}")
    if load_json(f"{amm_dir}/time/.zarray") != lay["time_zarray"]:
        raise AmmError("time .zarray differs from layout")
    if load_json(f"{amm_dir}/tcutoff/.zarray") != lay["tcutoff_zarray"]:
        raise AmmError("tcutoff .zarray differs from layout")
    for name, nch in ELEMENTS:
        ref = lay["elements"][name]
        if load_json(f"{amm_dir}/{name}/.zarray") != ref["zarray"]:
            raise AmmError(f"{name} .zarray differs from layout")
        at = load_json(f"{amm_dir}/{name}/.zattrs")
        for k, v in ref["attrs"].items():
            if at.get(k) != v:
                raise AmmError(f"{name} attr {k}={at.get(k)!r} != {v!r}")
        desc = at["channel_descriptions"] if nch > 1 else [at["description"]]
        if desc != ref["channel_descriptions"]:
            raise AmmError(f"{name} channel descriptions differ from layout")


def pinned_names(lay: dict) -> list[tuple[str, str]]:
    """(kind, relative key under amm/) of every object the recipe downloads."""
    rows = [("meta", ".zattrs"), ("meta", "time/.zarray"), ("chunk", "time/0"),
            ("meta", "tcutoff/.zarray"), ("scalar", "tcutoff/0")]
    for name, _ in ELEMENTS:
        za = lay["elements"][name]["zarray"]
        rows += [("meta", f"{name}/.zarray"), ("meta", f"{name}/.zattrs")]
        rows += [("chunk", f"{name}/{k}") for k in element_chunk_keys(za)]
    return rows


def objects_rows(lay: dict, shot: int, listing: str) -> list[str]:
    objs = list_objects(listing)
    out = []
    for kind, key in pinned_names(lay):
        if key not in objs:
            raise AmmError(f"missing object amm/{key}")
        size, etag = objs[key]
        if not re.fullmatch(r"[0-9a-f]{32}", etag):
            raise AmmError(f"amm/{key} ETag {etag!r} is not a plain MD5")
        out.append(f"{kind}\t{shot}\t{key}\t{size}\t{etag}\t{BASE}/{shot}.zarr/amm/{key}")
    return out


# ------------------------------------------------------------------- decode
def read(path: str) -> bytes:
    with open(path, "rb") as fh:
        return fh.read()


def decode_chunk(path: str, typesize: int, nbytes: int, pure: bool = False) -> bytes:
    raw, h = blosc_lz4.decode(read(path), pure_python=pure)
    if h["typesize"] != typesize or h["nbytes"] != nbytes:
        raise AmmError(f"{path}: blosc typesize {h['typesize']} nbytes {h['nbytes']}, expected {typesize}/{nbytes}")
    return raw


def as_doubles(b: bytes) -> array:
    a = array("d")
    a.frombytes(b)
    if sys.byteorder != "little":
        a.byteswap()
    return a


def time_grid(amm_dir: str, pure: bool = False) -> tuple[float, float, int]:
    """Return (nominal t0, tcutoff, i_cut). Kept samples are indices 0..i_cut."""
    tb = decode_chunk(f"{amm_dir}/time/0", 4, 4 * N_TIME, pure)
    t = struct.unpack(f"<{N_TIME}f", tb)
    t0 = round(t[0] / 1e-4) * 1e-4
    if abs(t[0] - t0) > 2e-6 or abs((t[1] - t[0]) - DT) > 1e-6:
        raise AmmError(f"time base t0={t[0]} dt={t[1] - t[0]} is not the pinned 0.2 ms grid")
    if abs(t0 + 2.0) > 1.5e-4:
        raise AmmError(f"time origin {t0} not near -2.0 s")
    tc_raw = read(f"{amm_dir}/tcutoff/0")
    if len(tc_raw) != 8:
        raise AmmError("tcutoff/0 is not 8 bytes")
    (tc,) = struct.unpack("<d", tc_raw)
    if not math.isfinite(tc):
        raise AmmError("tcutoff not finite")
    k = (tc - t0) / DT
    i_cut = round(k)
    if abs(k - i_cut) > 0.01:
        raise AmmError(f"tcutoff {tc} is off the {t0} + n*{DT} grid (n={k:.3f})")
    if not 0 < i_cut < N_TIME:
        raise AmmError(f"tcutoff index {i_cut} out of range")
    return t0, tc, i_cut


def load_element_rows(amm_dir: str, za: dict, nch: int, pure: bool = False) -> list[bytes]:
    """Full-length (30000) raw little-endian float64 rows of one element."""
    shape, chunks = za["shape"], za["chunks"]
    if len(shape) == 1:
        if shape != [N_TIME] or nch != 1:
            raise AmmError("unexpected 1-D layout")
        parts = []
        for c in range(-(-N_TIME // chunks[0])):
            n = chunks[0]
            raw = decode_chunk(f"{amm_dir}/{c}", 8, 8 * n, pure)
            parts.append(raw)
        return [b"".join(parts)[:8 * N_TIME]]
    if shape != [nch, N_TIME]:
        raise AmmError(f"unexpected 2-D shape {shape}")
    cr, cc = chunks
    rows = [bytearray() for _ in range(nch)]
    for r in range(-(-nch // cr)):
        for c in range(-(-N_TIME // cc)):
            raw = decode_chunk(f"{amm_dir}/{r}.{c}", 8, 8 * cr * cc, pure)
            for k in range(cr):
                ch = r * cr + k
                if ch >= nch:
                    break  # edge-chunk padding rows are not part of the array
                rows[ch] += raw[8 * cc * k:8 * cc * (k + 1)]
    return [bytes(r[:8 * N_TIME]) for r in rows]


def load_shot(amm_dir: str, lay: dict, pure: bool = False):
    t0, tc, i_cut = time_grid(amm_dir, pure)
    channels = []
    for name, nch in ELEMENTS:
        sub = f"{amm_dir}/{name}"
        rows = load_element_rows(sub, lay["elements"][name]["zarray"], nch, pure)
        for k, row in enumerate(rows):
            channels.append((name, k, row))
    return t0, tc, i_cut, channels


def channel_stats(row: bytes, n_keep: int) -> dict:
    a = as_doubles(row)
    kept = a[:n_keep]
    nan = sum(1 for x in a if x != x or x in (math.inf, -math.inf))
    tail_nonzero = sum(1 for x in a[n_keep:] if x != 0.0)
    tail_negzero = row[8 * n_keep:].count(b"\x80")  # sign byte of -0.0
    zeros = sum(1 for x in kept if x == 0.0)
    distinct = len(set(row[8 * i:8 * i + 8] for i in range(n_keep)))
    return {"nan": nan, "tail_nonzero": tail_nonzero, "tail_negzero_bytes": tail_negzero,
            "zeros": zeros, "distinct": distinct, "min": min(kept), "max": max(kept),
            "last": kept[n_keep - 1]}


def check_channels(stats: list[dict], n_keep: int) -> None:
    for i, s in enumerate(stats):
        if s["nan"]:
            raise AmmError(f"channel {i}: {s['nan']} NaN/inf values")
        if s["tail_nonzero"] or s["tail_negzero_bytes"]:
            raise AmmError(f"channel {i}: {s['tail_nonzero']} non-zero values past the cut-off")
        if s["zeros"] > ZERO_SHARE_MAX * n_keep:
            raise AmmError(f"channel {i}: exact-zero share {s['zeros'] / n_keep:.4f} > {ZERO_SHARE_MAX}")
        if s["distinct"] < MIN_DISTINCT:
            raise AmmError(f"channel {i}: only {s['distinct']} distinct values")
    nz_last = sum(1 for s in stats if s["last"] != 0.0)
    if nz_last < LAST_NONZERO_MIN * len(stats):
        raise AmmError(f"only {nz_last}/{len(stats)} channels non-zero at the cut-off index")


# -------------------------------------------------------------------- probe
def probe(lay: dict, amm_dir: str, rows_tsv: str) -> str:
    """Light discovery check: time grid, cut-off, incon rows 0-2 and chunk sizes."""
    t0, tc, i_cut = time_grid(amm_dir)
    n_keep = i_cut + 1
    if tc < TCUT_MIN:
        raise AmmError(f"tcutoff {tc:.4f} < {TCUT_MIN}")
    za = lay["elements"]["incon"]["zarray"]
    cr, cc = za["chunks"]
    raw = decode_chunk(f"{amm_dir}/incon/0.0", 8, 8 * cr * cc)
    if n_keep > cc:
        raw1 = decode_chunk(f"{amm_dir}/incon/0.1", 8, 8 * cr * cc)
    stats = []
    for k in range(cr):
        row = raw[8 * cc * k:8 * cc * (k + 1)]
        if n_keep > cc:
            row += raw1[8 * cc * k:8 * cc * (k + 1)]
        else:
            row += bytes(8 * (N_TIME - cc))  # columns past chunk 0 not fetched here
        stats.append(channel_stats(row, n_keep))
    check_channels(stats, n_keep)
    # Compressed-size sanity: every first-column chunk must carry real data
    # (>= 3 bytes per computed value covered; all-zero chunks are ~1.5 kB).
    for line in open(rows_tsv):
        kind, _, key, size, _, _ = line.rstrip("\n").split("\t")
        if kind != "chunk" or key.startswith("time/"):
            continue
        name, ck = key.split("/")
        z = lay["elements"][name]["zarray"]
        if len(z["shape"]) == 1:
            cover = 1 * min(n_keep, z["chunks"][0])
        else:
            r, c = (int(x) for x in ck.split("."))
            rows_in = min(z["chunks"][0], z["shape"][0] - r * z["chunks"][0])
            cover = rows_in * max(0, min(n_keep - c * z["chunks"][1], z["chunks"][1]))
        if cover and int(size) < 3 * cover:
            raise AmmError(f"chunk {key} only {size} bytes for {cover} computed values")
    zshare = max(s["zeros"] for s in stats) / n_keep
    return f"t0={t0:.4f} tcutoff={tc:.6f} n_keep={n_keep} incon_max_zero_share={zshare:.5f} incon_min_distinct={min(s['distinct'] for s in stats)}"


def windows(path: str, nbins: int) -> list[str]:
    shots = [int(x) for x in open(path).read().split()]
    n = len(shots)
    out = []
    for b in range(nbins):
        lo, hi = (b * n) // nbins, ((b + 1) * n) // nbins
        out.append(f"{b} " + " ".join(str(s) for s in shots[lo:hi]))
    return out


# --------------------------------------------------------------- downloads
def read_sources(path: str) -> dict[int, list[tuple[str, str, int, str]]]:
    per = {}
    with open(path) as fh:
        next(fh)
        for line in fh:
            kind, shot, key, size, md5, _ = line.rstrip("\n").split("\t")
            per.setdefault(int(shot), []).append((kind, key, int(size), md5))
    return per


def read_shots(path: str) -> list[int]:
    with open(path) as fh:
        hdr = next(fh).rstrip("\n").split("\t")
        i = hdr.index("shot")
        return [int(line.split("\t")[i]) for line in fh if line.strip()]


def validate_downloads(args) -> None:
    lay = load_json(args.layout)
    shots = read_shots(args.shots)
    src = read_sources(args.sources)
    if len(shots) != args.expected_shots or sorted(src) != sorted(shots):
        raise SystemExit("selected_shots.tsv and sources.tsv disagree")
    expected = [k for _, k in pinned_names(lay)]
    for shot in shots:
        d = f"{args.download_dir}/shots/{shot}/amm"
        if [k for _, k, _, _ in src[shot]] != expected:
            raise SystemExit(f"shot {shot}: sources rows differ from the pinned object list")
        check_meta(lay, d)
        time_grid(d)
        for kind, key, size, _ in src[shot]:
            if kind != "chunk":
                continue
            h = blosc_lz4.parse_header(read(f"{d}/{key}")[:16])
            name = key.split("/")[0]
            z = lay["time_zarray"] if name == "time" else lay["elements"][name]["zarray"]
            ts = 4 if name == "time" else 8
            nb = ts
            for c in z["chunks"]:
                nb *= c
            if (h["version"], h["typesize"], h["nbytes"], h["cbytes"], h["compcode"]) != (2, ts, nb, size, 1):
                raise SystemExit(f"shot {shot} {key}: unexpected Blosc header {h}")
    print(f"validate-downloads ok shots={len(shots)} objects_per_shot={len(expected)}")


# ------------------------------------------------------------------- build
def build(args) -> None:
    lay = load_json(args.layout)
    shots = read_shots(args.shots)
    dl = f"{args.data_dir}/downloads/{DATASET_ID}/shots"
    out_dir = f"{args.data_dir}/samples/{DATASET_ID}/{SERIES_ID}"
    idx_dir = f"{args.data_dir}/index/{DATASET_ID}"
    os.makedirs(out_dir, exist_ok=True)
    os.makedirs(idx_dir, exist_ok=True)
    keep = {f"shot_{s:05d}.bin" for s in shots}
    for f in os.listdir(out_dir):
        if f not in keep:
            os.remove(os.path.join(out_dir, f))
    rows = []
    for shot in shots:
        d = f"{dl}/{shot}/amm"
        check_meta(lay, d)
        t0, tc, i_cut, channels = load_shot(d, lay)
        n_keep = i_cut + 1
        stats = [channel_stats(row, n_keep) for _, _, row in channels]
        try:
            check_channels(stats, n_keep)
        except AmmError as exc:
            raise SystemExit(f"shot {shot}: {exc}")
        payload = b"".join(row[:8 * n_keep] for _, _, row in channels)
        rel = f"samples/{DATASET_ID}/{SERIES_ID}/shot_{shot:05d}.bin"
        with open(f"{args.data_dir}/{rel}.part", "wb") as fh:
            fh.write(payload)
        os.replace(f"{args.data_dir}/{rel}.part", f"{args.data_dir}/{rel}")
        vals = as_doubles(payload)
        row = {
            "dataset_id": DATASET_ID, "series_id": SERIES_ID, "sample_path": rel,
            "numeric_kind": "float", "bit_width": 64, "endianness": "little",
            "element_size_bytes": 8, "sample_size_bytes": len(payload),
            "value_count": len(vals), "shot": shot, "n_channels": N_CHANNELS,
            "n_time": n_keep, "t0_s": round(t0, 4), "dt_s": DT, "tcutoff_s": tc,
            "min": min(vals), "max": max(vals),
            "zero_count": sum(s["zeros"] for s in stats),
            "min_channel_distinct": min(s["distinct"] for s in stats),
            "trimmed_zero_tail_values": N_CHANNELS * (N_TIME - n_keep),
            "sha256": hashlib.sha256(payload).hexdigest(),
        }
        rows.append(row)
        print(f"shot={shot} n_time={n_keep} tcutoff={tc:.6f} t0={t0:.4f} values={len(vals)} "
              f"range=[{row['min']:.5g},{row['max']:.5g}] zeros={row['zero_count']} "
              f"min_ch_distinct={row['min_channel_distinct']}", flush=True)
    with open(f"{idx_dir}/samples.jsonl.part", "w") as fh:
        for r in rows:
            fh.write(json.dumps(r, sort_keys=True) + "\n")
    os.replace(f"{idx_dir}/samples.jsonl.part", f"{idx_dir}/samples.jsonl")
    summary = {
        "samples": len(rows), "values": sum(r["value_count"] for r in rows),
        "bytes": sum(r["sample_size_bytes"] for r in rows),
        "n_time_min": min(r["n_time"] for r in rows), "n_time_max": max(r["n_time"] for r in rows),
        "min": min(r["min"] for r in rows), "max": max(r["max"] for r in rows),
        "zero_values": sum(r["zero_count"] for r in rows),
        "trimmed_zero_tail_values": sum(r["trimmed_zero_tail_values"] for r in rows),
        "channel_order": [f"{n}[{k}]" for n, c in ELEMENTS for k in range(c)],
    }
    with open(f"{idx_dir}/build_summary.json", "w") as fh:
        json.dump(summary, fh, indent=1)
        fh.write("\n")
    print("build summary " + json.dumps({k: v for k, v in summary.items() if k != "channel_order"}))


def main() -> None:
    argv = sys.argv[1:]
    if not argv:
        raise SystemExit(__doc__)
    cmd, rest = argv[0], argv[1:]
    try:
        if cmd == "token":
            print(list_token(rest[0]))
        elif cmd == "shots":
            print("\n".join(str(s) for s in list_shots(rest)))
        elif cmd == "make-layout":
            make_layout(rest[0], rest[1])
        elif cmd == "tcutoff":
            print(repr(struct.unpack("<d", read(rest[0]))[0]))
        elif cmd == "objects":
            print("\n".join(objects_rows(load_json(rest[0]), int(rest[1]), rest[2])))
        elif cmd == "check-meta":
            check_meta(load_json(rest[0]), rest[1])
            print("meta_ok")
        elif cmd == "probe":
            print(probe(load_json(rest[0]), rest[1], rest[2]))
        elif cmd == "windows":
            print("\n".join(windows(rest[0], int(rest[1]))))
        elif cmd in ("validate-downloads", "build"):
            ap = argparse.ArgumentParser(prog=f"amm_common.py {cmd}")
            ap.add_argument("--layout", required=True)
            ap.add_argument("--shots", required=True)
            if cmd == "build":
                ap.add_argument("--data-dir", required=True)
                build(ap.parse_args(rest))
            else:
                ap.add_argument("--sources", required=True)
                ap.add_argument("--download-dir", required=True)
                ap.add_argument("--expected-shots", type=int, required=True)
                validate_downloads(ap.parse_args(rest))
        else:
            raise SystemExit(f"unknown command {cmd}")
    except AmmError as exc:
        print(f"FAIL {exc}")
        raise SystemExit(1)


if __name__ == "__main__":
    main()
