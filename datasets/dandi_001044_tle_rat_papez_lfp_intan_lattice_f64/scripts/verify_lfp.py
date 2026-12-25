#!/usr/bin/env python3
"""Independent verification of the DANDI:001044 R_CA1 LFP samples.

Re-derives everything from the cached downloads with code paths separate from lfp.py:
  * pins: own TSV parsing; cached version metadata and listing re-checked (license, version, sizes, etags);
  * layout: re-walks the HDF5 metadata (shared low-level reader nwb_hdf5.py, own validation) and requires the
    pinned '<kind>1' segment, its (0, 2, 0) chunk B-tree entry and electrodes-table group_name R_CA1 at column
    2 to equal the pins;
  * decode: zlib.decompress (lfp.py uses decompressobj + exact framing) and struct.unpack (lfp.py uses
    array.frombytes); every kept sample must be byte-identical to the inflated chunk;
  * lattice: ADC code derived exactly with fractions.Fraction (lfp.py uses float division), then the stored
    double must equal the IEEE double product code * 0.195 bit for bit;
  * rules: finite, lattice, distinct >= 1000, float32-exact <= 5% (via array('f') round trip), mode share
    <= 80%, byte-identical and shifted-overlap (independent anchor scheme, bit-exact run confirmation) verdicts
    re-applied; samples.jsonl rows, min/max of the stored doubles, file set,
    and manifest sample_count / total_size_bytes checked.
"""

from __future__ import annotations

import argparse
import array
import collections
import csv
import hashlib
import json
import math
import struct
import sys
import tomllib
import zlib
from fractions import Fraction
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import nwb_hdf5 as H  # noqa: E402

DATASET_ID = "dandi_001044_tle_rat_papez_lfp_intan_lattice_f64"
SERIES_ID = "r_ca1_lfp_microvolts"
VERSION = "0.240905.0159"
ROWS = 600_000
COLS = 12
COLUMN = 2
RATE_HZ = 1000.0
STEP_FRACTION = Fraction(195, 1000)
INDEX_KEYS = {"dataset_id", "series_id", "sample_path", "numeric_kind", "bit_width", "float_format", "endianness",
              "element_size_bytes", "sample_size_bytes", "value_count"}
MIN_KEPT = 60
RATS = 15
EXCLUDED_PATH = "sub-RatC13/sub-RatC13_ses-20231219-ictal1_ecephys.nwb"


class VerifyError(Exception):
    pass


def check(condition: bool, message: str) -> None:
    if not condition:
        raise VerifyError(message)


def read_tsv(path: Path) -> list[dict[str, str]]:
    with open(path, newline="", encoding="utf-8") as handle:
        return list(csv.DictReader(handle, delimiter="\t"))


# ------------------------------------------------------------------------- layout
def small_column(f: H.H5File, address: int) -> list:
    info = f.dataset(address)
    (count,) = tuple(info["shape"])
    if info["layout_class"] == 1:
        data = f.read(int(info["contiguous_address"]), int(info["contiguous_size"]))
    else:
        check(info["layout_class"] == 0, "electrodes column is chunked")
        data = bytes(info["compact_data"])
    step = len(data) // count
    return [f._decode_attribute_value(bytes(info["datatype"]), (), data[i * step:(i + 1) * step]) for i in range(count)]


def walk(f: H.H5File, session: dict[str, str]) -> dict[str, object]:
    """Re-walk one pinned session; return what the pins must equal."""
    kind = session["session"].split("-")[1].rstrip("0123456789")
    segment = session["segment"]
    check(segment.endswith(f"-{kind}1"), f"pinned segment {segment} is not the '{kind}1' segment")
    members = f.group_links(f.resolve("/acquisition"))
    check(segment in members, f"segment {segment} missing from /acquisition")
    check(not any(m.endswith(f"-{kind}1") and m != segment for m in members), "two '<kind>1' segments")
    links = f.group_links(f.resolve(f"/acquisition/{segment}"))
    info = f.dataset(links["data"])
    check(tuple(info["shape"]) == (ROWS, COLS), f"data shape {info['shape']}")
    dtype = bytes(info["datatype"])
    check(dtype[:len(H.H5T_IEEE_F64LE)] == H.H5T_IEEE_F64LE and not any(dtype[len(H.H5T_IEEE_F64LE):]),
          "data is not H5T_IEEE_F64LE")
    check(info["layout_class"] == 2 and tuple(info["chunk_shape"]) == (ROWS, 1), "data chunking")
    check([(fid, tuple(v)) for fid, _fl, v in info["filters"]] == [(1, (4,))], f"filters {info['filters']}")
    attrs = info["attributes"]
    check((attrs.get("unit"), attrs.get("conversion"), attrs.get("offset")) == ("microvolts", 1.0, 0.0),
          f"data attributes {attrs}")
    st = f.dataset(links["starting_time"])
    check(st["attributes"].get("rate") == RATE_HZ, f"rate {st['attributes'].get('rate')}")
    check(small_column(f, links["electrodes"]) == list(range(COLS)), "electrodes region is not 0..11")
    table = f.group_links(f.resolve("/general/extracellular_ephys/electrodes"))
    names = small_column(f, table["group_name"])
    check(len(names) == COLS and names[COLUMN] == "R_CA1", f"group_name column {COLUMN} = {names[COLUMN]!r}")
    check(names.count("R_CA1") == 1, "R_CA1 appears more than once in group_name")
    target = [c for c in f.chunks(int(info["chunk_btree"]), 2) if tuple(c["offsets"]) == (0, COLUMN, 0)]
    check(len(target) == 1 and int(target[0]["filter_mask"]) == 0, "R_CA1 chunk entry missing or filtered")
    return {"chunk_address": int(target[0]["address"]), "chunk_stored_bytes": int(target[0]["stored_bytes"]),
            "data_btree": int(info["chunk_btree"])}


# ------------------------------------------------------------------------- decode
def decode_chunk(stored: bytes) -> bytes:
    raw = zlib.decompress(stored)
    check(len(raw) == ROWS * 8, f"inflated {len(raw)} bytes, expected {ROWS * 8}")
    return raw


def on_lattice(x: float) -> bool:
    if not math.isfinite(x):
        return False
    q = Fraction(x) / STEP_FRACTION
    k = math.floor(q + Fraction(1, 2))
    return struct.pack("<d", float(k) * 0.195) == struct.pack("<d", x)


def stats(raw: bytes) -> dict[str, object]:
    values = struct.unpack(f"<{ROWS}d", raw)
    counts = collections.Counter(values)
    check(all(math.isfinite(x) for x in counts), "non-finite value")
    narrowed = array.array("f", values)
    f32_exact = sum(1 for a, b in zip(values, narrowed) if a == b)
    return {
        "distinct": len(counts),
        "off": sum(c for x, c in counts.items() if not on_lattice(x)),
        "f32": round(f32_exact / ROWS, 6),
        "mode": round(max(counts.values()) / ROWS, 6),
        "min": min(counts), "max": max(counts),
    }


def keep(s: dict[str, object]) -> bool:
    return s["off"] == 0 and s["distinct"] >= 1000 and s["f32"] <= 0.05 and s["mode"] <= 0.80


# ------------------------------------------------------------------------- overlap (shifted duplicates)
# Independent of lfp.py's rule (24-code windows chosen by a code polynomial, blake2b keys): here the anchor
# selector is crc32 of the raw 24 stored bytes at a position, the window is 32 stored doubles, the key is the
# raw 256 window bytes themselves, and a window with fewer than 4 distinct doubles is skipped. Every flagged
# pair must then be confirmed bit-exact: at the dominant offset, a run of >= 50% of the sample must be equal.
V_WINDOW = 32
V_MASK = 63
V_MIN_SHARE = 0.01
V_MIN_RUN = 0.5


def v_anchors(raw: bytes) -> dict[bytes, int]:
    words = memoryview(raw).cast("Q")
    n = len(words)
    out: dict[bytes, int] = {}
    for i in range(n - V_WINDOW + 1):
        if zlib.crc32(raw[8 * i:8 * i + 24]) & V_MASK:
            continue
        if len(set(words[i:i + V_WINDOW])) < 4:
            continue
        out.setdefault(raw[8 * i:8 * (i + V_WINDOW)], i)
    return out


def longest_equal_run(a: bytes, b: bytes, offset: int) -> int:
    """Longest run of bit-identical doubles with a[j] == b[j - offset]."""
    wa, wb = memoryview(a).cast("Q"), memoryview(b).cast("Q")
    best = run = 0
    for j in range(max(0, offset), min(len(wa), len(wb) + offset)):
        if wa[j] == wb[j - offset]:
            run += 1
            best = max(best, run)
        else:
            run = 0
    return best


def v_overlap(raw: bytes, anchors: dict[bytes, int], kept: list[tuple[str, bytes, dict[bytes, int]]]) -> str | None:
    """None when the candidate is new, else a description of the confirmed overlap with an earlier kept sample."""
    for name, other_raw, other in kept:
        offsets = collections.Counter(i - other[key] for key, i in anchors.items() if key in other)
        shared = sum(offsets.values())
        if not anchors or shared < V_MIN_SHARE * len(anchors) or not shared:
            continue
        offset = offsets.most_common(1)[0][0]
        run = longest_equal_run(raw, other_raw, offset)
        values = len(raw) // 8
        check(run >= V_MIN_RUN * values,
              f"anchor overlap with {name} at offset {offset} not confirmed bit-exact (run {run} of {values})")
        return f"overlaps {name}: {shared}/{len(anchors)} anchors, offset {offset}, bit-exact run {run}"
    return None


# ------------------------------------------------------------------------- main
def verify(data_root: Path, recipe_dir: Path) -> None:
    download = data_root / "downloads" / DATASET_ID
    version = json.loads((download / "metadata" / "dandiset_version.json").read_text(encoding="utf-8"))
    check(version.get("version") == VERSION and version.get("license") == ["spdx:CC-BY-4.0"],
          "cached version metadata does not show 0.240905.0159 / CC-BY-4.0")
    listing = {r["asset_id"]: r for r in json.loads(
        (download / "metadata" / "assets_listing.json").read_text(encoding="utf-8"))["results"]}
    sessions = read_tsv(recipe_dir / "sessions.tsv")
    check(len(sessions) >= MIN_KEPT, f"only {len(sessions)} pinned sessions")
    check(all(s["path"] != EXCLUDED_PATH for s in sessions), "excluded session is pinned")
    subjects = {s["subject"] for s in sessions}
    check(len(subjects) == RATS, f"pinned sessions cover {len(subjects)} rats, expected {RATS}")
    expected: dict[str, bytes] = {}
    seen: set[str] = set()
    kept_overlap: list[tuple[str, bytes, dict[bytes, int]]] = []
    overlaps: list[str] = []
    for s in sessions:
        r = listing.get(s["asset_id"])
        check(r is not None and r["path"] == s["path"] and r["size"] == int(s["size_bytes"])
              and r["metadata"]["digest"]["dandi:dandi-etag"] == s["dandi_etag"], f"listing mismatch {s['path']}")
        store = H.BlockStore(download / "files" / s["asset_id"] / "meta", int(s["size_bytes"]))
        got = walk(H.H5File(store, int(s["size_bytes"])), s)
        for key, value in got.items():
            check(value == int(s[key]), f"{s['path']}: re-walked {key} {value} != pinned {s[key]}")
        start, size = int(s["chunk_address"]), int(s["chunk_stored_bytes"])
        stored = (download / "files" / s["asset_id"] / f"r_ca1_chunk_{start}_{start + size - 1}.bin").read_bytes()
        check(len(stored) == size, f"{s['path']}: chunk size")
        check(s["chunk_sha256"] in ("-", hashlib.sha256(stored).hexdigest()), f"{s['path']}: chunk sha256")
        check(s["chunk_sha256"] != "-", f"{s['path']}: chunk sha256 not pinned")
        raw = decode_chunk(stored)
        st = stats(raw)
        digest = hashlib.sha256(raw).hexdigest()
        name = f"samples/{DATASET_ID}/{SERIES_ID}/sub-{s['subject']}_ses-{s['session']}.bin"
        note = ""
        if keep(st) and digest not in seen:
            anchors = v_anchors(raw)
            note = v_overlap(raw, anchors, kept_overlap) or ""
            if note:
                overlaps.append(f"{name}: {note}")
            else:
                seen.add(digest)
                kept_overlap.append((name, raw, anchors))
                expected[name] = raw
                expected[name + "#stats"] = json.dumps(st).encode()
        print(f"{s['subject']} {s['session']}: distinct={st['distinct']} off={st['off']} f32={st['f32']} "
              f"mode={st['mode']} {'kept' if name in expected else 'dropped'} {note}".rstrip())
    kept = [k for k in expected if not k.endswith("#stats")]
    check(len(kept) >= MIN_KEPT, f"only {len(kept)} samples pass the policy")
    rows = [json.loads(line) for line in
            (data_root / "index" / DATASET_ID / "samples.jsonl").read_text(encoding="utf-8").splitlines()]
    check(sorted(r["sample_path"] for r in rows) == sorted(kept), "index sample set != re-derived kept set")
    on_disk = sorted(f"samples/{DATASET_ID}/{SERIES_ID}/{p.name}"
                     for p in (data_root / "samples" / DATASET_ID).rglob("*") if p.is_file())
    check(on_disk == sorted(kept), "sample files on disk != re-derived kept set")
    for r in rows:
        check(INDEX_KEYS <= set(r), f"index row lacks {INDEX_KEYS - set(r)}")
        check((r["dataset_id"], r["series_id"], r["numeric_kind"], r["bit_width"], r["float_format"],
               r["endianness"], r["element_size_bytes"], r["value_count"], r["sample_size_bytes"])
              == (DATASET_ID, SERIES_ID, "float", 64, "ieee754", "little", 8, ROWS, ROWS * 8), f"index row {r}")
        data = (data_root / r["sample_path"]).read_bytes()
        check(data == expected[r["sample_path"]], f"{r['sample_path']} differs from the re-decoded chunk")
        st = json.loads(expected[r["sample_path"] + "#stats"])
        check(r["min"] == st["min"] and r["max"] == st["max"], f"{r['sample_path']}: index min/max")
        check(r["distinct_values"] == st["distinct"] and st["min"] < st["max"], f"{r['sample_path']}: degenerate")
        check(r["sha256"] == hashlib.sha256(data).hexdigest(), f"{r['sample_path']}: sha256")
    check(len({r["sha256"] for r in rows}) == len(rows), "duplicate samples")
    check(len({r["subject"] for r in rows}) == RATS, f"kept samples do not cover all {RATS} rats")
    manifest = tomllib.loads((recipe_dir / "manifest.toml").read_text(encoding="utf-8"))
    series = [x for x in manifest["series"] if x["id"] == SERIES_ID]
    check(len(series) == 1 and len(manifest["series"]) == 1, "manifest series")
    total = sum(r["sample_size_bytes"] for r in rows)
    check(series[0]["sample_count"] == len(rows), f"manifest sample_count {series[0]['sample_count']} != {len(rows)}")
    check(series[0]["total_size_bytes"] == total, f"manifest total_size_bytes {series[0]['total_size_bytes']} != {total}")
    states = collections.Counter(r["state"] for r in rows)
    print(f"verify ok: {len(rows)} samples, {total} bytes, {RATS} rats, states {dict(states)}, "
          f"{len(overlaps)} shifted-overlap drops confirmed bit-exact")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--data-root", type=Path, required=True)
    parser.add_argument("--recipe-dir", type=Path, required=True)
    args = parser.parse_args()
    try:
        verify(args.data_root, args.recipe_dir)
    except (VerifyError, ValueError, OSError, KeyError, H.MissingBlock) as exc:
        print(f"VERIFY FAILED: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
