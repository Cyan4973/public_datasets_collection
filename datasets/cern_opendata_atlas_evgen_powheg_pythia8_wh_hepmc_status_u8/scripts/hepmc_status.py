#!/usr/bin/env python3
"""Stream HepMC2 IO_GenEvent text from a gzip byte-range prefix and extract the
per-particle generator status code of every complete event.

Pure standard library. Subcommands:
  validate <prefix.gz> --min-events N     (used by download.sh)
  build --recipe DIR --data-root DIR       (used by build.sh)
  selftest                                 (synthetic HepMC text round trip)

Event completeness rule: an event is complete only when the next 'E' line or
the 'HepMC::IO_GenEvent-END_EVENT_LISTING' line has been seen. The event that
is still open when the byte-range prefix ends is dropped (partial), as is any
truncated last line. Each complete event is integrity-checked: number of 'V'
lines == declared vertex count of the 'E' line, and number of 'P' lines ==
sum over vertices of (orphan incoming + outgoing particles).
"""
from __future__ import annotations

import argparse
import collections
import gzip
import hashlib
import json
import os
import sys
import zlib
from pathlib import Path

DATASET_ID = "cern_opendata_atlas_evgen_powheg_pythia8_wh_hepmc_status_u8"
SERIES_ID = "hepmc_particle_status_u8"
HEADER_VERSION_PREFIX = b"HepMC::Version "
EXPECTED_VERSION = b"HepMC::Version 3.03.01"
START = b"HepMC::IO_GenEvent-START_EVENT_LISTING"
END = b"HepMC::IO_GenEvent-END_EVENT_LISTING"
# Pythia8 status codes as written by ATLAS (abs value kept): 1 final, 2 decayed,
# 4 beam, and the two-digit process-step codes 11..99 (tens digit = step class,
# units digit 1..9). Anything else is fatal.
KNOWN_STATUS = frozenset([1, 2, 4] + [10 * a + b for a in range(1, 10) for b in range(1, 10)])
OTHER_EVENT_LINES = (b"N ", b"U ", b"C ", b"F ", b"H ")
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
    # `tail` is a truncated last line (or empty when the stream ended on a
    # newline); it is never yielded.


def iter_events(path: Path, stats: dict | None = None):
    """Yield (event_number, bytes_of_status_codes) for every complete event."""
    lines = iter_lines(path)
    first = next(lines, None)
    second = next(lines, None)
    if first is None or not first.startswith(HEADER_VERSION_PREFIX):
        raise FormatError(f"{path}: missing HepMC::Version header, got {first!r}")
    if first.rstrip() != EXPECTED_VERSION:
        raise FormatError(f"{path}: unexpected writer version {first!r}")
    if second is None or second.rstrip() != START:
        raise FormatError(f"{path}: missing IO_GenEvent start-of-listing line, got {second!r}")
    cur = None  # (event_number, n_vertices_declared, bytearray, v_count, expected_p)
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
            status = int(f[8])
            if status not in KNOWN_STATUS:
                raise FormatError(f"{path}: event {cur[0]}: status {status} outside the Pythia8 code set")
            cur[2].append(status)
        elif tag == b"V ":
            if cur is None:
                raise FormatError(f"{path}: V line before first E line")
            f = line.split()
            if len(f) < 10 or len(f) != 10 + int(f[9]):
                raise FormatError(f"{path}: malformed V line {line[:120]!r}")
            cur[3] += 1
            cur[4] += int(f[7]) + int(f[8])
        elif tag == b"E " or line.rstrip() == END:
            if cur is not None:
                evn, nv, codes, vcount, expected_p = cur
                if vcount != nv:
                    raise FormatError(f"{path}: event {evn}: {vcount} V lines, E declares {nv}")
                if len(codes) != expected_p or not codes:
                    raise FormatError(f"{path}: event {evn}: {len(codes)} P lines, vertices declare {expected_p}")
                if evn in seen:
                    raise FormatError(f"{path}: duplicate event number {evn}")
                seen.add(evn)
                yield evn, bytes(codes)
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
            cur = [int(f[1]), int(f[8]), bytearray(), 0, 0]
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


def cmd_validate(args) -> int:
    path = Path(args.path)
    stats: dict = {}
    n = 0
    values = 0
    for _, codes in iter_events(path, stats):
        n += 1
        values += len(codes)
    if n < args.min_events:
        raise SystemExit(f"{path}: only {n} complete events (< {args.min_events})")
    print(f"hepmc_validation=ok file={path.name} complete_events={n} particles={values} dropped_partial_event={stats['dropped_partial_event']}")
    return 0


def read_selection(recipe: Path):
    rows = []
    for line in (recipe / "selection.tsv").read_text(encoding="utf-8").splitlines():
        if not line.strip() or line.startswith("#"):
            continue
        dsid, name, size, _etag = line.split("\t")
        rows.append((dsid, name, int(size)))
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
    hist = collections.Counter()
    per_file = []
    rows = []
    total_bytes = 0
    for dsid, name, _size in read_selection(recipe):
        src = downloads / f"{name}.prefix.gz"
        if not src.is_file():
            raise SystemExit(f"missing local prefix {src}; run download.sh")
        part = name.split("._")[1].split(".")[0]  # e.g. 000001
        stats: dict = {}
        n = 0
        sizes = []
        for evn, codes in iter_events(src, stats):
            fname = f"dsid{dsid}_f{part}_e{evn}.bin"
            (out_dir / fname).write_bytes(codes)
            hist.update(codes)
            sizes.append(len(codes))
            rows.append({
                "dataset_id": DATASET_ID,
                "series_id": SERIES_ID,
                "sample_path": f"samples/{DATASET_ID}/{SERIES_ID}/{fname}",
                "numeric_kind": "uint",
                "bit_width": 8,
                "endianness": "little",
                "element_size_bytes": 1,
                "sample_size_bytes": len(codes),
                "value_count": len(codes),
                "min_value": min(codes),
                "max_value": max(codes),
                "distinct_values": len(set(codes)),
                "sha256": hashlib.sha256(codes).hexdigest(),
                "dsid": int(dsid),
                "source_file": name,
                "event_number": evn,
            })
            total_bytes += len(codes)
            n += 1
        if n == 0:
            raise SystemExit(f"{name}: no complete events")
        per_file.append({"dsid": dsid, "file": name, "complete_events": n, "particles": sum(sizes),
                         "min_particles": min(sizes), "max_particles": max(sizes),
                         "dropped_partial_event": stats.get("dropped_partial_event"),
                         "end_of_listing_seen": stats.get("end_of_listing_seen")})
        print(f"built {name}: events={n} particles={sum(sizes)}", flush=True)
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
        "median_value_count": sizes[len(sizes) // 2],
        "min_value_count": sizes[0],
        "max_value_count": sizes[-1],
        "status_histogram": {str(k): v for k, v in sorted(hist.items())},
        "files": per_file,
    }
    (filt_dir / "build_stats.json").write_text(json.dumps(summary, indent=1), encoding="utf-8")
    print(f"sample_count={len(rows)} total_size_bytes={total_bytes} median_values={summary['median_value_count']}")
    print(f"status_histogram={summary['status_histogram']}")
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
V -2 0 0 0 0 0 0 1 1 0.5
P 10005 22 1 2 3 4 0 2 0 0 0 0
E 8 -1 1.0e+01 1.0e-01 7.0e-03 9999 0 1 10001 10002 0 0
U GEV MM
V -1 0 0 0 0 0 0 3 0
P 10001 21 0 0 1 1 0 51 0 0 0 0
P 10002 21 0 0 1 1 0 52 0 0 0 0
P 10003 211 0 0 1 1 0 91 0 0 0 0
E 9 -1 1.0e+01 1.0e-01 7.0e-03 9999 0 1 10001 10002 0 0
V -1 0 0 0 0 0 0 2 0
P 10001 21 0 0 1 1 0 73 0 0 0 0
P 10002 21 0 0 1 1 0 71 0 0 0 0
"""


def cmd_selftest(_args) -> int:
    import tempfile
    tmpdir = Path(tempfile.mkdtemp(prefix="hepmc_selftest_"))
    try:
        full = SYNTH.encode()
        p = tmpdir / "a.gz"
        # 1) truncated stream: last event (9) is open -> dropped
        p.write_bytes(gzip.compress(full))
        st: dict = {}
        got = list(iter_events(p, st))
        assert got == [(7, bytes([4, 21, 1, 2])), (8, bytes([51, 52, 91]))], got
        assert st["dropped_partial_event"] == 9 and not st["end_of_listing_seen"], st
        # 2) byte-range prefix cut inside the compressed stream
        comp = gzip.compress(full, compresslevel=9)
        p.write_bytes(comp[: len(comp) - 3])
        got2 = list(iter_events(p, {}))
        assert got2 == got[: len(got2)] and len(got2) >= 1, got2
        # 3) end-of-listing closes the last event
        p.write_bytes(gzip.compress(full + END + b"\n"))
        st = {}
        got3 = list(iter_events(p, st))
        assert [e for e, _ in got3] == [7, 8, 9] and got3[2][1] == bytes([73, 71]) and st["end_of_listing_seen"], got3
        # 4) multi-member gzip
        half = full.index(b"E 8")
        p.write_bytes(gzip.compress(full[:half]) + gzip.compress(full[half:] + END + b"\n"))
        assert [e for e, _ in iter_events(p, {})] == [7, 8, 9]
        # 5) bad status / vertex mismatch / bad version are fatal
        for bad in (full.replace(b" 52 0 0 0 0", b" 50 0 0 0 0"),
                    full.replace(b"V -1 0 0 0 0 0 0 3 0\nP 10001 21 0 0 1 1 0 51", b"V -1 0 0 0 0 0 0 4 0\nP 10001 21 0 0 1 1 0 51"),
                    full.replace(b"3.03.01", b"2.06.09")):
            p.write_bytes(gzip.compress(bad + END + b"\n"))
            try:
                list(iter_events(p, {}))
            except FormatError:
                pass
            else:
                raise AssertionError("malformed input accepted")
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
    v.add_argument("--min-events", type=int, default=100)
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
