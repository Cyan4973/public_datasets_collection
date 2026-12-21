#!/usr/bin/env python3
"""ATLAS POWHEG ttbar LHE (CERN Open Data atlas-160004) -> per-file float64 columns.

Subcommands:
  adler32 <file> <expected_hex>
      Check the adler32 published in the CERN Open Data record _files list.
  validate <file.tar.gz.1> <expected_member_stem>
      Semantic check used by download.sh: the outer gzip stream holds exactly one
      ustar member named <stem>.events, it is LHE 3.0 text with a POWHEG-BOX-V2
      header, >=1 <event> blocks and a closing </LesHouchesEvents>.
  build  --files-tsv T --downloads D --samples S --index I --stats J --data-root R
  verify --files-tsv T --downloads D --samples S --index I --stats J --data-root R --manifest M

Streams every member with tarfile mode 'r|gz' (nothing is extracted to disk).
For every <event> block the first line gives NUP; the next NUP lines are the
particle lines 'IDUP ISTUP MOTH1 MOTH2 ICOL1 ICOL2 PX PY PZ E M VTIM SPIN'.
PX = token 6, M = token 10, all ISTUP (-1, 2, 1) in file order.
Everything after the particle block up to </event> (<rwgt>/<wgt> lines and any
'#' comment lines) is skipped.
"""
from __future__ import annotations

import argparse
import collections
import hashlib
import io
import json
import math
import re
import struct
import sys
import tarfile
import tomllib
from pathlib import Path

DATASET_ID = "cern_opendata_atlas_powheg_ttbar_lhe_parton_mass_px_f64"
SERIES = {
    # series_id: (token index, LHE column name)
    "lhe_particle_mass_m_f64": (10, "M"),
    "lhe_particle_px_f64": (6, "PX"),
}
MAX_FILL_SHARE = 0.80


def read_files_tsv(path: Path) -> list[tuple[str, int, str]]:
    rows = []
    with path.open(encoding="utf-8") as handle:
        header = handle.readline().rstrip("\n").split("\t")
        if header != ["key", "size_bytes", "adler32"]:
            raise SystemExit(f"bad files.tsv header: {header}")
        for line in handle:
            if not line.strip():
                continue
            key, size, adler = line.rstrip("\n").split("\t")
            rows.append((key, int(size), adler.lower()))
    return rows


def stem_of(key: str) -> str:
    m = re.fullmatch(r"(TXT\.14796725\._\d{6})\.tar\.gz\.1", key)
    if not m:
        raise SystemExit(f"unexpected file key {key!r}")
    return m.group(1)


def open_single_member(path: Path, stem: str):
    """Yield (tar, member, binary file object) for the single LHE member."""
    tar = tarfile.open(path, mode="r|gz")
    member = tar.next()
    if member is None:
        raise SystemExit(f"{path.name}: empty tar stream")
    if member.name != f"{stem}.events" or not member.isfile():
        raise SystemExit(f"{path.name}: unexpected member {member.name!r}")
    fobj = tar.extractfile(member)
    if fobj is None:
        raise SystemExit(f"{path.name}: unreadable member")
    return tar, member, fobj


def finish_single_member(tar, path: Path) -> None:
    extra = tar.next()
    if extra is not None:
        raise SystemExit(f"{path.name}: tar has more than one member ({extra.name!r})")
    tar.close()


# ---------------------------------------------------------------------------
# Build-side parser: line-oriented state machine.
# ---------------------------------------------------------------------------

def parse_member_lines(lines, label: str):
    """Return (px list, m list, n_events, header_numevts, header_ok, closed)."""
    px: list[float] = []
    mass: list[float] = []
    n_events = 0
    numevts = None
    saw_root = False
    saw_powheg = False
    closed = False
    state = 0  # 0 outside, 1 expect event header, 2 particles, 3 trailing
    remaining = 0
    for raw in lines:
        line = raw.decode("ascii", errors="strict") if isinstance(raw, bytes) else raw
        s = line.strip()
        if state == 0:
            if s.startswith("<event"):
                if not (s == "<event>" or s.startswith("<event ")):
                    raise SystemExit(f"{label}: odd event tag {s[:40]!r}")
                state = 1
            elif s.startswith("<LesHouchesEvents"):
                if 'version="3.0"' not in s:
                    raise SystemExit(f"{label}: unexpected LHE version {s!r}")
                saw_root = True
            elif s == "</LesHouchesEvents>":
                closed = True
            elif n_events == 0:
                if "POWHEG-BOX-V2" in s:
                    saw_powheg = True
                mt = re.match(r"numevts\s+(\d+)\b", s)
                if mt and numevts is None:
                    numevts = int(mt.group(1))
            continue
        if state == 1:
            if not s:
                continue
            tok = s.split()
            if len(tok) != 6:
                raise SystemExit(f"{label}: bad event header {s!r}")
            remaining = int(tok[0])
            if not 3 <= remaining <= 64:
                raise SystemExit(f"{label}: implausible NUP {remaining}")
            state = 2
            continue
        if state == 2:
            tok = s.split()
            if len(tok) != 13:
                raise SystemExit(f"{label}: bad particle line {s!r}")
            int(tok[0]); istup = int(tok[1])
            if istup not in (-1, 1, 2):
                raise SystemExit(f"{label}: unexpected ISTUP {istup}")
            p = float(tok[6])
            m = float(tok[10])
            if not (math.isfinite(p) and math.isfinite(m)):
                raise SystemExit(f"{label}: non-finite value in {s!r}")
            px.append(p)
            mass.append(m)
            remaining -= 1
            if remaining == 0:
                state = 3
            continue
        if state == 3:
            if s == "</event>":
                n_events += 1
                state = 0
            elif s.startswith("<event"):
                raise SystemExit(f"{label}: nested <event> before </event>")
            continue
    if state != 0:
        raise SystemExit(f"{label}: truncated inside an event block")
    return px, mass, n_events, numevts, (saw_root and saw_powheg), closed


def extract_file(path: Path, stem: str):
    tar, member, fobj = open_single_member(path, stem)
    px, mass, n_events, numevts, header_ok, closed = parse_member_lines(fobj, path.name)
    finish_single_member(tar, path)
    if not header_ok:
        raise SystemExit(f"{path.name}: missing LHE 3.0 root or POWHEG-BOX-V2 header")
    if not closed:
        raise SystemExit(f"{path.name}: missing </LesHouchesEvents>")
    if n_events == 0:
        raise SystemExit(f"{path.name}: no <event> blocks")
    if numevts is not None and numevts != n_events:
        # Integrity is guaranteed by the published adler32; a short file is still the
        # published natural record. Record the discrepancy instead of failing.
        print(f"WARNING {path.name}: header numevts {numevts} != parsed events {n_events}", flush=True)
    return {"lhe_particle_px_f64": px, "lhe_particle_mass_m_f64": mass}, n_events, numevts, member.size


# ---------------------------------------------------------------------------
# Verify-side parser: independent block split on the whole member text.
# ---------------------------------------------------------------------------

EVENT_RE = re.compile(r"<event[^>]*>(.*?)</event>", re.S)


def extract_file_independent(path: Path, stem: str):
    tar, member, fobj = open_single_member(path, stem)
    text = fobj.read().decode("ascii")
    finish_single_member(tar, path)
    if not text.rstrip().endswith("</LesHouchesEvents>"):
        raise SystemExit(f"{path.name}: member does not end with </LesHouchesEvents>")
    cols = {sid: [] for sid in SERIES}
    n_events = 0
    for block in EVENT_RE.finditer(text):
        body = [ln for ln in block.group(1).split("\n") if ln.strip()]
        nup = int(body[0].split()[0])
        particles = body[1 : 1 + nup]
        if len(particles) != nup:
            raise SystemExit(f"{path.name}: short particle block")
        for ln in particles:
            tok = ln.split()
            if len(tok) != 13:
                raise SystemExit(f"{path.name}: bad particle line {ln!r}")
            for sid, (idx, _name) in SERIES.items():
                cols[sid].append(float(tok[idx]))
        # the line after the particle block must not be another particle line
        nxt = body[1 + nup].split() if len(body) > 1 + nup else []
        if len(nxt) == 13 and re.fullmatch(r"-?\d+", nxt[0]):
            raise SystemExit(f"{path.name}: NUP undercounts particle lines")
        n_events += 1
    if n_events == 0:
        raise SystemExit(f"{path.name}: no events")
    return cols, n_events


# ---------------------------------------------------------------------------

def pack_f64(values: list[float]) -> bytes:
    return struct.pack(f"<{len(values)}d", *values)


def series_stats(values) -> dict:
    counts = collections.Counter(values)
    top_value, top_count = counts.most_common(1)[0]
    return {
        "min": min(values),
        "max": max(values),
        "distinct": len(counts),
        "top_value": top_value,
        "top_share": top_count / len(values),
        "zero_share": counts.get(0.0, 0) / len(values),
    }


def cmd_validate(args) -> None:
    path = Path(args.path)
    stem = args.stem
    tar, member, fobj = open_single_member(path, stem)
    head = fobj.read(4096).decode("ascii", errors="replace")
    if not head.startswith('<LesHouchesEvents version="3.0">') or "POWHEG-BOX-V2" not in head:
        raise SystemExit(f"{path.name}: member is not POWHEG LHE 3.0 text")
    head_bytes = head.encode("ascii", errors="replace")
    events = head_bytes.count(b"<event>")
    carry = head_bytes[-6:]
    tail = head_bytes[-64:]
    while True:
        chunk = fobj.read(8 << 20)
        if not chunk:
            break
        buf = carry + chunk
        events += buf.count(b"<event>")
        carry = buf[-6:]  # 6 < len("<event>"): no complete tag is counted twice
        tail = (tail + chunk)[-64:]
    finish_single_member(tar, path)
    if events == 0:
        raise SystemExit(f"{path.name}: no <event> blocks")
    if not tail.rstrip().endswith(b"</LesHouchesEvents>"):
        raise SystemExit(f"{path.name}: member not closed by </LesHouchesEvents>")
    print(f"lhe_validation=ok file={path.name} member_bytes={member.size} events={events}")


def cmd_adler32(args) -> None:
    import zlib
    path = Path(args.path)
    value = 1
    with path.open("rb") as handle:
        while block := handle.read(8 << 20):
            value = zlib.adler32(block, value)
    expected = int(args.expected, 16)
    if value != expected:
        raise SystemExit(f"{path.name}: adler32 {value:08x} != pinned {expected:08x}")
    print(f"adler32=ok file={path.name} adler32={value:08x}")


def common_paths(args):
    return (
        read_files_tsv(Path(args.files_tsv)),
        Path(args.downloads),
        Path(args.samples),
        Path(args.index),
        Path(args.stats),
        Path(args.data_root),
    )


def cmd_build(args) -> None:
    files, downloads, samples, index_path, stats_path, data_root = common_paths(args)
    for sid in SERIES:
        d = samples / sid
        d.mkdir(parents=True, exist_ok=True)
        for old in d.glob("*.bin"):
            old.unlink()
    index_path.parent.mkdir(parents=True, exist_ok=True)
    stats_path.parent.mkdir(parents=True, exist_ok=True)
    rows = []
    per_file = []
    for key, _size, _adler in files:
        stem = stem_of(key)
        path = downloads / key
        if not path.is_file():
            raise SystemExit(f"missing local download {path}")
        cols, n_events, numevts, member_bytes = extract_file(path, stem)
        entry = {"key": key, "events": n_events, "numevts_header": numevts,
                 "member_bytes": member_bytes, "particles": len(cols["lhe_particle_px_f64"])}
        for sid, values in cols.items():
            st = series_stats(values)
            if st["distinct"] < 2:
                raise SystemExit(f"{key}: constant {sid}")
            if st["top_share"] >= MAX_FILL_SHARE:
                raise SystemExit(f"{key}: {sid} top value share {st['top_share']:.3f} >= {MAX_FILL_SHARE}")
            payload = pack_f64(values)
            out = samples / sid / f"{stem}.bin"
            out.write_bytes(payload)
            rows.append({
                "dataset_id": DATASET_ID,
                "series_id": sid,
                "sample_path": out.relative_to(data_root).as_posix(),
                "numeric_kind": "float",
                "bit_width": 64,
                "float_format": "ieee754",
                "endianness": "little",
                "element_size_bytes": 8,
                "sample_size_bytes": len(payload),
                "value_count": len(values),
                "source_file": key,
                "lhe_column": SERIES[sid][1],
                "events": n_events,
                "min": st["min"],
                "max": st["max"],
                "sha256": hashlib.sha256(payload).hexdigest(),
            })
            entry[sid] = st
        per_file.append(entry)
        print(f"built {key} events={n_events} particles={entry['particles']} "
              f"M_top={entry['lhe_particle_mass_m_f64']['top_share']:.3f} "
              f"PX_zero={entry['lhe_particle_px_f64']['zero_share']:.3f}", flush=True)
    with index_path.open("w", encoding="utf-8") as handle:
        for row in rows:
            handle.write(json.dumps(row, sort_keys=True) + "\n")
    totals = {}
    for sid in SERIES:
        sel = [r for r in rows if r["series_id"] == sid]
        totals[sid] = {"sample_count": len(sel),
                       "total_size_bytes": sum(r["sample_size_bytes"] for r in sel),
                       "value_count": sum(r["value_count"] for r in sel)}
    stats_path.write_text(json.dumps({"dataset_id": DATASET_ID, "totals": totals, "files": per_file},
                                     indent=1, sort_keys=True) + "\n", encoding="utf-8")
    print(json.dumps(totals, sort_keys=True))


def cmd_verify(args) -> None:
    files, downloads, samples, index_path, stats_path, data_root = common_paths(args)
    manifest = tomllib.loads(Path(args.manifest).read_text(encoding="utf-8"))
    rows = [json.loads(ln) for ln in index_path.read_text(encoding="utf-8").splitlines() if ln.strip()]
    expected_rows = len(files) * len(SERIES)
    if len(rows) != expected_rows:
        raise SystemExit(f"index has {len(rows)} rows, expected {expected_rows}")
    by_key = {(r["series_id"], r["source_file"]): r for r in rows}
    if len(by_key) != len(rows):
        raise SystemExit("duplicate index rows")
    on_disk = {p.relative_to(data_root).as_posix() for sid in SERIES for p in (samples / sid).glob("*.bin")}
    if on_disk != {r["sample_path"] for r in rows}:
        raise SystemExit("sample files on disk do not match the index")
    totals = {sid: [0, 0] for sid in SERIES}
    for key, _size, _adler in files:
        stem = stem_of(key)
        cols, n_events = extract_file_independent(downloads / key, stem)
        for sid, values in cols.items():
            row = by_key.get((sid, key))
            if row is None:
                raise SystemExit(f"index lacks {sid} for {key}")
            for field, want in (("dataset_id", DATASET_ID), ("numeric_kind", "float"), ("bit_width", 64),
                                ("endianness", "little"), ("element_size_bytes", 8),
                                ("float_format", "ieee754"), ("events", n_events)):
                if row.get(field) != want:
                    raise SystemExit(f"{key} {sid}: index {field}={row.get(field)!r} != {want!r}")
            expected = pack_f64(values)
            actual = (data_root / row["sample_path"]).read_bytes()
            if actual != expected:
                raise SystemExit(f"{key} {sid}: sample bytes differ from independent re-parse")
            if row["value_count"] != len(values) or row["sample_size_bytes"] != len(actual):
                raise SystemExit(f"{key} {sid}: index counts mismatch")
            if row["sha256"] != hashlib.sha256(actual).hexdigest():
                raise SystemExit(f"{key} {sid}: sha256 mismatch")
            stored = struct.unpack(f"<{len(actual) // 8}d", actual)
            if not all(math.isfinite(v) for v in stored):
                raise SystemExit(f"{key} {sid}: non-finite stored value")
            if row["min"] != min(stored) or row["max"] != max(stored):
                raise SystemExit(f"{key} {sid}: index min/max differ from stored values")
            st = series_stats(stored)
            if st["distinct"] < 2 or st["top_share"] >= MAX_FILL_SHARE:
                raise SystemExit(f"{key} {sid}: degenerate (distinct={st['distinct']}, top={st['top_share']:.3f})")
            if len(stored) < 1000:
                raise SystemExit(f"{key} {sid}: below 1000 values")
            totals[sid][0] += 1
            totals[sid][1] += len(actual)
        print(f"verified {key} events={n_events}", flush=True)
    for series in manifest["series"]:
        sid = series["id"]
        if sid not in totals:
            raise SystemExit(f"manifest series {sid} not produced")
        if series["sample_count"] != totals[sid][0] or series["total_size_bytes"] != totals[sid][1]:
            raise SystemExit(f"manifest totals for {sid} {series['sample_count']}/{series['total_size_bytes']} "
                             f"!= realized {totals[sid][0]}/{totals[sid][1]}")
    if len(manifest["series"]) != len(SERIES):
        raise SystemExit("manifest series set differs from produced series")
    if not stats_path.is_file():
        raise SystemExit("missing ingest stats")
    print("verify ok " + json.dumps(totals, sort_keys=True))


def main() -> None:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    v = sub.add_parser("validate")
    v.add_argument("path")
    v.add_argument("stem")
    a = sub.add_parser("adler32")
    a.add_argument("path")
    a.add_argument("expected")
    for name in ("build", "verify"):
        p = sub.add_parser(name)
        for opt in ("--files-tsv", "--downloads", "--samples", "--index", "--stats", "--data-root"):
            p.add_argument(opt, required=True)
        if name == "verify":
            p.add_argument("--manifest", required=True)
    args = ap.parse_args()
    {"validate": cmd_validate, "adler32": cmd_adler32, "build": cmd_build,
     "verify": cmd_verify}[args.cmd](args)


if __name__ == "__main__":
    main()
