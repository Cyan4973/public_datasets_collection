#!/usr/bin/env python3
"""Build int8 AIS rate-of-turn (ROT_AIS) samples from BSH Wedel day logs.

One sample per published station-day log file (2025, 351 files pinned in
scripts/pinned_files.tsv). Local files only; pure standard library.

Line rules (bytes, never decoded as text):
  * Split the file on b"\\n" and strip one trailing b"\\r" (the publisher uses
    CRLF in some files and bare LF in others; both are accepted and counted).
  * A line is a Class-A position report iff it ends exactly with b"[1]",
    b"[2]" or b"[3]" (AIS message types 1/2/3). Every other line (types 5, 8,
    9, 11, 13, 15, 18, 19, 24, ...) is skipped and counted by its trailing
    "[n]" tag; lines without any tag are counted as untagged.
  * A position report must have exactly 11 ';'-separated fields, else fatal.
  * Field 3 (index 2) must fullmatch rb"(\\d{3})\\xb0?'" (three digits, an
    optional Latin-1 degree byte 0xB0, then an apostrophe), with value
    0..255, else fatal. Files written with the degree byte and without it are
    both accepted; the count of each form is recorded.
  * Field 11 (index 10) must fullmatch rb"serial#1\\(([AB])\\)\\[([123])\\]",
    else fatal (AIS VHF channel A or B, message type).
  * Field 10 (index 9) must fullmatch rb" (\\d{6}) (\\d{6})" (YYMMDD HHMMSS).
    A date different from the file's day is counted; more than 1% of the
    reports of a file is fatal. The value is kept either way (the file is
    the natural record).
  * The printed number is the raw unsigned byte of the ITU-R M.1371 ROT_AIS
    field. Reinterpreting it as two's complement (v - 256 for v > 127) gives
    the spec's int8; the stored byte is therefore exactly v. -128 (printed
    128) is the spec's "not available" default and is kept in place, as are
    0 (not turning) and +/-127 (turning, no turn indicator).
  * Both channel A and channel B receptions are kept, in file order, without
    deduplication: they are separate receptions of separate transmissions.
  * A day with fewer than 100 position reports is fatal (none exists in the
    pinned set; the smallest day, 2025-06-16, has a partial log).
"""
import hashlib
import json
import re
import sys
from collections import Counter
from pathlib import Path

DATASET_ID = "bsh_wedel_ais_rot_indicator_codes_i8"
SERIES_ID = "rot_ais_i8"
ROT_RE = re.compile(rb"(\d{3})(\xb0?)'")
TAIL_RE = re.compile(rb"serial#1\(([AB])\)\[([123])\]")
TS_RE = re.compile(rb" (\d{6}) (\d{6})")
TAG_RE = re.compile(rb"\[(\d+)\]$")
MIN_REPORTS = 100
MAX_DATE_MISMATCH = 0.01


def load_pins(path: Path) -> list[tuple[str, int]]:
    rows = []
    for i, line in enumerate(path.read_text(encoding="utf-8").splitlines()):
        if i == 0 or not line:
            continue
        f = line.split("\t")
        rows.append((f[0], int(f[1])))
    return rows


def parse_day(raw: bytes, day: str) -> tuple[bytearray, dict]:
    yymmdd = (day[2:4] + day[5:7] + day[8:10]).encode()
    out = bytearray()
    tags = Counter()
    chan = Counter()
    mtype = Counter()
    degree = Counter()
    untagged = 0
    empty = 0
    date_mismatch = 0
    lines = raw.split(b"\n")
    if lines and lines[-1] == b"":
        lines.pop()
    for n, line in enumerate(lines, 1):
        if line.endswith(b"\r"):
            line = line[:-1]
        if not line:
            empty += 1
            continue
        if not (line.endswith(b"[1]") or line.endswith(b"[2]") or line.endswith(b"[3]")):
            m = TAG_RE.search(line)
            if m:
                tags[int(m.group(1))] += 1
            else:
                untagged += 1
            continue
        f = line.split(b";")
        if len(f) != 11:
            raise SystemExit(f"{day} line {n}: position report with {len(f)} fields: {line[:160]!r}")
        m = ROT_RE.fullmatch(f[2])
        if not m:
            raise SystemExit(f"{day} line {n}: unparsable ROT field {f[2]!r}")
        v = int(m.group(1))
        if v > 255:
            raise SystemExit(f"{day} line {n}: ROT value {v} outside 0..255")
        degree["with_b0" if m.group(2) else "without_b0"] += 1
        t = TAIL_RE.fullmatch(f[10])
        if not t:
            raise SystemExit(f"{day} line {n}: unexpected channel/tag field {f[10]!r}")
        chan[t.group(1).decode()] += 1
        mtype[int(t.group(2))] += 1
        ts = TS_RE.fullmatch(f[9])
        if not ts:
            raise SystemExit(f"{day} line {n}: unexpected timestamp field {f[9]!r}")
        if ts.group(1) != yymmdd:
            date_mismatch += 1
        out.append(v)
    nrep = len(out)
    if nrep < MIN_REPORTS:
        raise SystemExit(f"{day}: only {nrep} position reports")
    if date_mismatch > MAX_DATE_MISMATCH * nrep:
        raise SystemExit(f"{day}: {date_mismatch} of {nrep} reports carry another date")
    crlf = raw.count(b"\r\n")
    lf = raw.count(b"\n")
    stats = {
        "lines": len(lines),
        "line_ending": "crlf" if crlf == lf else ("lf" if crlf == 0 else "mixed"),
        "position_reports": nrep,
        "msg_type_counts": {str(k): mtype[k] for k in sorted(mtype)},
        "channel_counts": {k: chan[k] for k in sorted(chan)},
        "rot_field_forms": dict(sorted(degree.items())),
        "skipped_tag_counts": {str(k): tags[k] for k in sorted(tags)},
        "untagged_lines": untagged,
        "empty_lines": empty,
        "date_mismatch_reports": date_mismatch,
    }
    return out, stats


def as_i8(b: int) -> int:
    return b - 256 if b > 127 else b


def main() -> None:
    if len(sys.argv) != 3 or sys.argv[1] != "build":
        raise SystemExit("usage: bsh_rot.py build <DATA_ROOT>")
    root = Path(sys.argv[2])
    here = Path(__file__).resolve().parent
    pins = load_pins(here / "pinned_files.tsv")
    dl = root / "downloads" / DATASET_ID / "logs"
    sdir = root / "samples" / DATASET_ID / SERIES_ID
    idir = root / "index" / DATASET_ID
    fdir = root / "filtered" / DATASET_ID
    for d in (sdir, idir, fdir):
        d.mkdir(parents=True, exist_ok=True)
    for old in sdir.glob("*.bin"):
        old.unlink()
    rows = []
    per_day = {}
    total = Counter()
    for day, size in pins:
        src = dl / f"wedel_{day}.log"
        raw = src.read_bytes()
        if len(raw) != size:
            raise SystemExit(f"{src}: {len(raw)} bytes, pinned {size}")
        vals, st = parse_day(raw, day)
        hist = Counter(vals)
        n = len(vals)
        mode_v, mode_c = hist.most_common(1)[0]
        st.update({
            "distinct_values": len(hist),
            "min": min(as_i8(b) for b in hist),
            "max": max(as_i8(b) for b in hist),
            "fraction_not_available_m128": round(hist[128] / n, 6),
            "fraction_zero": round(hist[0] / n, 6),
            "mode_value": as_i8(mode_v),
            "mode_share": round(mode_c / n, 6),
        })
        if len(hist) < 3:
            raise SystemExit(f"{day}: degenerate ROT stream ({len(hist)} distinct values)")
        rel = f"samples/{DATASET_ID}/{SERIES_ID}/wedel_{day}.bin"
        data = bytes(vals)
        (root / rel).write_bytes(data)
        total.update(hist)
        per_day[day] = st
        rows.append({
            "dataset_id": DATASET_ID,
            "series_id": SERIES_ID,
            "sample_path": rel,
            "source_day": day,
            "source_size_bytes": size,
            "numeric_kind": "int",
            "bit_width": 8,
            "endianness": "little",
            "element_size_bytes": 1,
            "sample_size_bytes": len(data),
            "value_count": n,
            "min": st["min"],
            "max": st["max"],
            "sha256": hashlib.sha256(data).hexdigest(),
            "line_ending": st["line_ending"],
            "channel_counts": st["channel_counts"],
            "msg_type_counts": st["msg_type_counts"],
            "fraction_not_available_m128": st["fraction_not_available_m128"],
            "fraction_zero": st["fraction_zero"],
            "mode_share": st["mode_share"],
        })
        print(f"{day} reports={n} distinct={len(hist)} m128={st['fraction_not_available_m128']:.3f} "
              f"zero={st['fraction_zero']:.3f} mode_share={st['mode_share']:.3f} ending={st['line_ending']}")
    with (idir / "samples.jsonl").open("w", encoding="utf-8") as fh:
        for r in rows:
            fh.write(json.dumps(r, sort_keys=True) + "\n")
    nall = sum(total.values())
    summary = {
        "samples": len(rows),
        "values": nall,
        "bytes": nall,
        "distinct_values": len(total),
        "value_histogram_int8": {str(as_i8(k)): total[k] for k in sorted(total, key=as_i8)},
        "days_mode_share_ge_0p80": [d for d, s in per_day.items() if s["mode_share"] >= 0.80],
        "per_day": per_day,
    }
    (fdir / "ingest_stats.json").write_text(json.dumps(summary, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    print(f"samples={len(rows)} values={nall} bytes={nall} distinct={len(total)} "
          f"days_mode_share_ge_0.80={len(summary['days_mode_share_ge_0p80'])}")


if __name__ == "__main__":
    main()
