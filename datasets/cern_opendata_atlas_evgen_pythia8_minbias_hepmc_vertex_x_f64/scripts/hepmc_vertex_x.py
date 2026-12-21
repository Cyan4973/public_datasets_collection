#!/usr/bin/env python3
"""Stream HepMC2 IO_GenEvent text from a gzip byte-range prefix and extract the
x coordinate (mm) of every vertex of every complete event, as float64.

Pure standard library. Subcommands:
  validate <prefix.gz> --min-events N     (used by download.sh)
  build --recipe DIR --data-root DIR       (used by build.sh)
  selftest                                 (synthetic HepMC text round trip)

Event completeness rule: an event is complete only when the next 'E' line or
the 'HepMC::IO_GenEvent-END_EVENT_LISTING' line has been seen. The event still
open when the byte-range prefix ends is dropped (partial), as is any truncated
last line. Each complete event is integrity-checked:
  * exactly one units line, equal to 'U GEV MM'
  * number of 'V' lines == vertex count declared on the 'E' line
  * number of 'P' lines == sum over vertices of (orphan incoming + outgoing)
  * every V-line x is a finite decimal
One sample = the x values of all vertices of all complete events in one file
prefix, concatenated in stored order (event by event, vertex by vertex).
"""
from __future__ import annotations

import argparse
import collections
import gzip
import hashlib
import json
import math
import os
import struct
import sys
import zlib
from pathlib import Path

DATASET_ID = "cern_opendata_atlas_evgen_pythia8_minbias_hepmc_vertex_x_f64"
SERIES_ID = "hepmc_vertex_x_mm_f64"
HEADER_VERSION_PREFIX = b"HepMC::Version "
EXPECTED_VERSION = b"HepMC::Version 3.03.01"
START = b"HepMC::IO_GenEvent-START_EVENT_LISTING"
END = b"HepMC::IO_GenEvent-END_EVENT_LISTING"
UNITS = b"U GEV MM"
OTHER_EVENT_LINES = (b"N ", b"C ", b"F ", b"H ")
CHUNK = 1 << 20


class FormatError(Exception):
    pass


def iter_lines(path: Path):
    """Yield complete text lines from a (possibly truncated) gzip prefix."""
    with open(path, "rb") as fh:
        head = fh.read(2)
        if head != b"\x1f\x8b":
            raise FormatError(f"{path}: not a gzip stream (magic {head!r})")
        fh.seek(0)
        dec = zlib.decompressobj(31)
        tail = b""
        while True:
            raw = fh.read(CHUNK)
            if not raw:
                break
            while raw:
                out = dec.decompress(raw)
                if dec.eof:
                    raw = dec.unused_data
                    dec = zlib.decompressobj(31)  # next gzip member, if any
                else:
                    raw = b""
                if out:
                    data = tail + out
                    parts = data.split(b"\n")
                    tail = parts.pop()
                    yield from parts
    # `tail` is a truncated last line (or empty); it is never yielded.


def iter_events(path: Path, stats: dict | None = None):
    """Yield (event_number, list_of_x_floats) for every complete event."""
    lines = iter_lines(path)
    first = next(lines, None)
    second = next(lines, None)
    if first is None or not first.startswith(HEADER_VERSION_PREFIX):
        raise FormatError(f"{path}: missing HepMC::Version header, got {first!r}")
    if first.rstrip() != EXPECTED_VERSION:
        raise FormatError(f"{path}: unexpected writer version {first!r}")
    if second is None or second.rstrip() != START:
        raise FormatError(f"{path}: missing IO_GenEvent start-of-listing line, got {second!r}")
    # cur = [event_number, n_vertices_declared, xs, v_count, expected_p, p_count, units_lines]
    cur = None
    seen = set()
    ended = False
    for line in lines:
        tag = line[:2]
        if tag == b"P ":
            if cur is None:
                raise FormatError(f"{path}: P line before first E line")
            f = line.split()
            if len(f) < 13 or len(f) != 13 + 2 * int(f[12]):
                raise FormatError(f"{path}: malformed P line {line[:120]!r}")
            cur[5] += 1
        elif tag == b"V ":
            if cur is None:
                raise FormatError(f"{path}: V line before first E line")
            f = line.split()
            if len(f) < 10 or len(f) != 10 + int(f[9]):
                raise FormatError(f"{path}: malformed V line {line[:120]!r}")
            x = float(f[3])
            if not math.isfinite(x):
                raise FormatError(f"{path}: event {cur[0]}: non-finite vertex x {f[3]!r}")
            cur[2].append(x)
            cur[3] += 1
            cur[4] += int(f[7]) + int(f[8])
        elif tag == b"E " or line.rstrip() == END:
            if cur is not None:
                evn, nv, xs, vcount, expected_p, pcount, units = cur
                if units != 1:
                    raise FormatError(f"{path}: event {evn}: {units} 'U GEV MM' lines (expected 1)")
                if vcount != nv or not xs:
                    raise FormatError(f"{path}: event {evn}: {vcount} V lines, E declares {nv}")
                if pcount != expected_p:
                    raise FormatError(f"{path}: event {evn}: {pcount} P lines, vertices declare {expected_p}")
                if evn in seen:
                    raise FormatError(f"{path}: duplicate event number {evn}")
                seen.add(evn)
                yield evn, xs
            if tag != b"E ":
                ended = True
                cur = None
                break
            f = line.split()
            if len(f) < 13:
                raise FormatError(f"{path}: malformed E line {line[:120]!r}")
            nrand = int(f[11])
            nweights = int(f[12 + nrand])
            if len(f) != 13 + nrand + nweights:
                raise FormatError(f"{path}: E line field count mismatch {line[:120]!r}")
            cur = [int(f[1]), int(f[8]), [], 0, 0, 0, 0]
        elif tag == b"U ":
            if cur is None:
                raise FormatError(f"{path}: U line before first E line")
            if line.rstrip() != UNITS:
                raise FormatError(f"{path}: event {cur[0]}: unexpected units line {line[:60]!r}")
            cur[6] += 1
        elif tag in OTHER_EVENT_LINES:
            if cur is None:
                raise FormatError(f"{path}: {tag!r} line before first E line")
        elif line.strip() == b"":
            continue
        else:
            raise FormatError(f"{path}: unexpected line {line[:120]!r}")
    if stats is not None:
        stats["dropped_partial_event"] = cur[0] if cur is not None else None
        stats["end_of_listing_seen"] = ended


def pack_f64(xs) -> bytes:
    return struct.pack(f"<{len(xs)}d", *xs)


def cmd_validate(args) -> int:
    path = Path(args.path)
    stats: dict = {}
    n = values = zeros = 0
    for _, xs in iter_events(path, stats):
        n += 1
        values += len(xs)
        zeros += sum(1 for x in xs if x == 0.0)
    if n < args.min_events:
        raise SystemExit(f"{path}: only {n} complete events (< {args.min_events})")
    zf = zeros / values
    if not 0.5 <= zf <= 0.95:
        raise SystemExit(f"{path}: implausible zero share {zf:.3f} for Pythia8 minimum-bias vertex x")
    print(f"hepmc_validation=ok file={path.name} complete_events={n} vertices={values} zero_share={zf:.4f} "
          f"dropped_partial_event={stats['dropped_partial_event']}")
    return 0


def read_selection(recipe: Path):
    rows = []
    for line in (recipe / "selection.tsv").read_text(encoding="utf-8").splitlines():
        if not line.strip() or line.startswith("#"):
            continue
        name, size, etag, sha = line.split("\t")
        rows.append((name, int(size), etag, sha))
    return rows


def cmd_build(args) -> int:
    recipe = Path(args.recipe)
    data_root = Path(args.data_root)
    downloads = data_root / "downloads" / DATASET_ID
    out_dir = data_root / "samples" / DATASET_ID / SERIES_ID
    index_dir = data_root / "index" / DATASET_ID
    filt_dir = data_root / "filtered" / DATASET_ID
    for d in (out_dir, index_dir, filt_dir):
        d.mkdir(parents=True, exist_ok=True)
    for old in out_dir.glob("*.bin"):
        old.unlink()
    per_file = []
    rows = []
    total_bytes = 0
    g_values = g_zeros = g_pos = g_neg = 0
    g_absmin = math.inf
    g_absmax = 0.0
    for name, _size, _etag, _sha in read_selection(recipe):
        src = downloads / f"{name}.prefix.gz"
        if not src.is_file():
            raise SystemExit(f"missing local prefix {src}; run download.sh")
        part = name.split("._")[1].split(".")[0]  # e.g. 000001
        stats: dict = {}
        xs_all: list[float] = []
        evns = []
        per_event = []
        for evn, xs in iter_events(src, stats):
            xs_all.extend(xs)
            evns.append(evn)
            per_event.append(len(xs))
        if not xs_all:
            raise SystemExit(f"{name}: no complete events")
        payload = pack_f64(xs_all)
        stored = struct.unpack(f"<{len(xs_all)}d", payload)  # min/max from the stored f64
        fname = f"hepmc50010106_f{part}.bin"
        (out_dir / fname).write_bytes(payload)
        zeros = sum(1 for x in stored if x == 0.0)
        pos = sum(1 for x in stored if x > 0.0)
        neg = sum(1 for x in stored if x < 0.0)
        nz = [abs(x) for x in stored if x != 0.0]
        rows.append({
            "dataset_id": DATASET_ID,
            "series_id": SERIES_ID,
            "sample_path": f"samples/{DATASET_ID}/{SERIES_ID}/{fname}",
            "numeric_kind": "float",
            "bit_width": 64,
            "endianness": "little",
            "element_size_bytes": 8,
            "sample_size_bytes": len(payload),
            "value_count": len(stored),
            "min_value": min(stored),
            "max_value": max(stored),
            "zero_fraction": round(zeros / len(stored), 6),
            "sha256": hashlib.sha256(payload).hexdigest(),
            "dsid": 800028,
            "source_file": name,
            "complete_events": len(evns),
            "first_event_number": evns[0],
            "last_event_number": evns[-1],
        })
        total_bytes += len(payload)
        g_values += len(stored)
        g_zeros += zeros
        g_pos += pos
        g_neg += neg
        if nz:
            g_absmin = min(g_absmin, min(nz))
            g_absmax = max(g_absmax, max(nz))
        srt = sorted(per_event)
        per_file.append({"file": name, "complete_events": len(evns), "vertices": len(stored),
                         "min_vertices_per_event": srt[0], "median_vertices_per_event": srt[len(srt) // 2],
                         "max_vertices_per_event": srt[-1], "zero_fraction": round(zeros / len(stored), 6),
                         "first_event_number": evns[0], "last_event_number": evns[-1],
                         "dropped_partial_event": stats.get("dropped_partial_event"),
                         "end_of_listing_seen": stats.get("end_of_listing_seen")})
        print(f"built {name}: events={len(evns)} vertices={len(stored)} zero_share={zeros / len(stored):.4f}", flush=True)
    tmp = index_dir / "samples.jsonl.tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        for row in rows:
            fh.write(json.dumps(row, sort_keys=True) + "\n")
    os.replace(tmp, index_dir / "samples.jsonl")
    sizes = sorted(r["value_count"] for r in rows)
    summary = {
        "dataset_id": DATASET_ID,
        "series_id": SERIES_ID,
        "sample_count": len(rows),
        "total_size_bytes": total_bytes,
        "total_events": sum(r["complete_events"] for r in rows),
        "median_value_count": sizes[len(sizes) // 2],
        "min_value_count": sizes[0],
        "max_value_count": sizes[-1],
        "zero_fraction": g_zeros / g_values,
        "positive_fraction": g_pos / g_values,
        "negative_fraction": g_neg / g_values,
        "nonzero_abs_min": g_absmin,
        "nonzero_abs_max": g_absmax,
        "files": per_file,
    }
    (filt_dir / "build_stats.json").write_text(json.dumps(summary, indent=1), encoding="utf-8")
    print(f"sample_count={len(rows)} total_size_bytes={total_bytes} total_events={summary['total_events']} "
          f"median_values={summary['median_value_count']} zero_fraction={summary['zero_fraction']:.4f}")
    return 0


SYNTH = """HepMC::Version 3.03.01
HepMC::IO_GenEvent-START_EVENT_LISTING
E 7 -1 1.0e+01 1.0e-01 7.0e-03 9999 0 2 10001 10002 1 5 1 1.0e+00
N 1 "0"
U GEV MM
C 1.0e+00 1.0e+00
F 21 1 0.1 0.1 10.0 0 0 0 0
V -1 0 0 0 0 0 1 2 0
P 10001 2212 0 0 6500 6500 0.938 4 0 0 -1 0
P 10003 21 1 2 3 4 0 21 0 0 -2 2 1 501 2 502
P 10004 1 1 2 3 4 0 1 0 0 0 1 1 501
V -2 0 -1.25000000e-05 3.0e-06 4.0e-04 5.0e-04 0 1 1 0.5
P 10005 22 1 2 3 4 0 2 0 0 0 0
E 8 -1 1.0e+01 1.0e-01 7.0e-03 9999 0 1 10001 10002 0 0
U GEV MM
V -1 0 6.96000000e-21 0 0 0 0 3 0
P 10001 21 0 0 1 1 0 51 0 0 0 0
P 10002 21 0 0 1 1 0 52 0 0 0 0
P 10003 211 0 0 1 1 0 91 0 0 0 0
E 9 -1 1.0e+01 1.0e-01 7.0e-03 9999 0 1 10001 10002 0 0
U GEV MM
V -1 0 2.00900000e+00 0 0 0 0 2 0
P 10001 21 0 0 1 1 0 73 0 0 0 0
P 10002 21 0 0 1 1 0 71 0 0 0 0
"""


def cmd_selftest(_args) -> int:
    import tempfile
    tmpdir = Path(tempfile.mkdtemp(prefix="hepmc_vx_selftest_"))
    try:
        full = SYNTH.encode()
        p = tmpdir / "a.gz"
        # 1) stream ends inside event 9 (no END line) -> event 9 dropped
        p.write_bytes(gzip.compress(full))
        st: dict = {}
        got = list(iter_events(p, st))
        assert got == [(7, [0.0, -1.25e-05]), (8, [6.96e-21])], got
        assert st["dropped_partial_event"] == 9 and not st["end_of_listing_seen"], st
        assert pack_f64(got[0][1]) == struct.pack("<d", 0.0) + struct.pack("<d", -1.25e-05)
        assert pack_f64([-1.25e-05])[7] & 0x80, "sign bit must be in the last byte (little-endian)"
        # 2) byte-range prefix cut inside the compressed stream
        comp = gzip.compress(full, compresslevel=9)
        p.write_bytes(comp[: len(comp) - 3])
        got2 = list(iter_events(p, {}))
        assert got2 == got[: len(got2)] and len(got2) >= 1, got2
        # 3) end-of-listing closes the last event
        p.write_bytes(gzip.compress(full + END + b"\n"))
        st = {}
        got3 = list(iter_events(p, st))
        assert [e for e, _ in got3] == [7, 8, 9] and got3[2][1] == [2.009] and st["end_of_listing_seen"], got3
        # 4) multi-member gzip
        half = full.index(b"E 8")
        p.write_bytes(gzip.compress(full[:half]) + gzip.compress(full[half:] + END + b"\n"))
        assert [e for e, _ in iter_events(p, {})] == [7, 8, 9]
        # 5) fatal cases: vertex/particle mismatch, wrong version, wrong units,
        #    missing units, non-finite x, extra P line
        bads = (
            full.replace(b"V -1 0 6.96000000e-21 0 0 0 0 3 0", b"V -1 0 6.96000000e-21 0 0 0 0 4 0"),
            full.replace(b"3.03.01", b"2.06.09"),
            full.replace(b"E 8 -1 1.0e+01 1.0e-01 7.0e-03 9999 0 1 10001 10002 0 0\nU GEV MM",
                         b"E 8 -1 1.0e+01 1.0e-01 7.0e-03 9999 0 1 10001 10002 0 0\nU MEV MM"),
            full.replace(b"E 8 -1 1.0e+01 1.0e-01 7.0e-03 9999 0 1 10001 10002 0 0\nU GEV MM\n",
                         b"E 8 -1 1.0e+01 1.0e-01 7.0e-03 9999 0 1 10001 10002 0 0\n"),
            full.replace(b"6.96000000e-21", b"nan"),
            full.replace(b"E 8 -1 1.0e+01 1.0e-01 7.0e-03 9999 0 1 10001",
                         b"E 8 -1 1.0e+01 1.0e-01 7.0e-03 9999 0 2 10001"),
            full.replace(b"P 10005 22 1 2 3 4 0 2 0 0 0 0\n",
                         b"P 10005 22 1 2 3 4 0 2 0 0 0 0\nP 10006 22 1 2 3 4 0 1 0 0 0 0\n"),
        )
        for i, bad in enumerate(bads):
            assert bad != full, f"selftest case {i} did not alter the input"
            p.write_bytes(gzip.compress(bad + END + b"\n"))
            try:
                list(iter_events(p, {}))
            except FormatError:
                pass
            else:
                raise AssertionError(f"malformed input {i} accepted")
        print("selftest=ok")
        return 0
    finally:
        for f in tmpdir.iterdir():
            f.unlink()
        tmpdir.rmdir()


def main() -> int:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    v = sub.add_parser("validate")
    v.add_argument("path")
    v.add_argument("--min-events", type=int, default=300)
    b = sub.add_parser("build")
    b.add_argument("--recipe", required=True)
    b.add_argument("--data-root", required=True)
    sub.add_parser("selftest")
    args = ap.parse_args()
    try:
        return {"validate": cmd_validate, "build": cmd_build, "selftest": cmd_selftest}[args.cmd](args)
    except FormatError as exc:
        print(f"FATAL: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
