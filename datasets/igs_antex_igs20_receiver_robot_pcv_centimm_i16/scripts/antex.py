#!/usr/bin/env python3
"""Strict fixed-column ANTEX 1.4 parser for
igs_antex_igs20_receiver_robot_pcv_centimm_i16.

Commands:
  selftest                      parser self-test on synthetic ANTEX text
  check-downloads --atx FILE    full strict parse of the pinned igs20 file
  build --repo-root R --data-dir D --atx FILE
                                emit one int16 LE sample per kept entry

Selection (one regime): receiver-antenna entries (TYPE / SERIAL NO columns
21-60 blank, i.e. no serial, PRN, SVN or COSPAR id) with METH = ROBOT,
DAZI = 5.0 and ZEN1/ZEN2/DZEN = 0.0/90.0/5.0. For each such entry every
START OF FREQUENCY..END OF FREQUENCY block is decoded in file order: the
NORTH / EAST / UP line and the NOAZI row are skipped, then 73 azimuth rows
(0..360 deg by 5) of 19 F8.2 PCV values (zenith 0..90 deg by 5) are read.
START OF FREQ RMS blocks are skipped. Values are converted exactly from the
decimal text (2 decimals) to integer centi-millimetres (int16).

Within an entry, a frequency block whose 1387 values repeat an earlier block
of the same entry is dropped (ANTEX re-publishes one calibration set under
several system codes for the same carrier, see the entry COMMENT lines
'PCV #a #c #s | G01 E01 J01 S01 C01'); the codes sharing each kept block are
recorded as frequency_groups. Afterwards, entries whose de-duplicated value
block is byte-identical to an earlier kept entry are dropped (first
occurrence in file order kept) and listed.

Pure standard library.
"""
from __future__ import annotations

import argparse
import gzip
import hashlib
import json
import re
import struct
import sys
from pathlib import Path

DATASET_ID = "igs_antex_igs20_receiver_robot_pcv_centimm_i16"
SERIES_ID = "receiver_robot_pcv_centimm_i16"
N_AZI = 73
N_ZEN = 19
BLOCK = N_AZI * N_ZEN  # 1387 values per frequency
VALUE_RE = re.compile(r"^ *[-+]?[0-9]+\.[0-9]{2}$")

# Pinned expectations for igs20_2447.atx.gz (sha256 029c63c9...7e15).
EXPECTED = {
    "entries_total": 936,
    "receiver_entries": 512,
    "selected_entries": 374,
    "duplicate_entries": 41,
    "kept_entries": 333,
    "kept_blocks": 1925,
    "dropped_duplicate_blocks": 1586,  # among kept entries
    "kept_values": 2669975,
}


class AntexError(Exception):
    pass


def label(line: str) -> str:
    return line[60:80].rstrip()


def read_text(path: Path) -> str:
    raw = path.read_bytes()
    if raw[:2] == b"\x1f\x8b":
        raw = gzip.decompress(raw)
    return raw.decode("ascii")


def check_header(lines: list[str]) -> int:
    """Validate the ANTEX header; return index of the first line after it."""
    if not lines or label(lines[0]) != "ANTEX VERSION / SYST":
        raise AntexError("first line is not ANTEX VERSION / SYST")
    if lines[0][0:8].strip() != "1.4":
        raise AntexError(f"ANTEX version {lines[0][0:8].strip()!r} != 1.4")
    pcv = [ln for ln in lines[:2000] if label(ln) == "PCV TYPE / REFANT"]
    if len(pcv) != 1 or pcv[0][0:1] != "A":
        raise AntexError("PCV TYPE / REFANT is not 'A' (absolute)")
    for i, ln in enumerate(lines):
        if label(ln) == "END OF HEADER":
            return i + 1
    raise AntexError("no END OF HEADER")


def split_entries(lines: list[str], start: int) -> list[list[str]]:
    entries: list[list[str]] = []
    cur: list[str] | None = None
    for ln in lines[start:]:
        lab = label(ln)
        if lab == "START OF ANTENNA":
            if cur is not None:
                raise AntexError("nested START OF ANTENNA")
            cur = []
        elif lab == "END OF ANTENNA":
            if cur is None:
                raise AntexError("END OF ANTENNA without START")
            entries.append(cur)
            cur = None
        elif cur is not None:
            cur.append(ln)
        elif ln.strip():
            raise AntexError(f"text outside antenna block: {ln!r}")
    if cur is not None:
        raise AntexError("unterminated antenna block")
    return entries


def one(entry: list[str], lab: str) -> str:
    hits = [ln for ln in entry if label(ln) == lab]
    if len(hits) != 1:
        raise AntexError(f"record {lab!r} occurs {len(hits)} times")
    return hits[0]


def parse_value(field: str) -> int:
    if not VALUE_RE.match(field):
        raise AntexError(f"value field {field!r} is not F8.2 on the 0.01 lattice")
    s = field.strip()
    neg = s.startswith("-")
    ip, fp = s.lstrip("+-").split(".")
    v = int(ip) * 100 + int(fp)
    v = -v if neg else v
    if not -32768 <= v <= 32767:
        raise AntexError(f"value {s} outside int16 centi-mm range")
    return v


def entry_meta(entry: list[str]) -> dict:
    t = one(entry, "TYPE / SERIAL NO")
    meth = one(entry, "METH / BY / # / DATE")
    dazi = one(entry, "DAZI")
    zen = one(entry, "ZEN1 / ZEN2 / DZEN")
    nf = one(entry, "# OF FREQUENCIES")
    return {
        "antenna_type": t[0:16].rstrip(),
        "radome": t[16:20].strip(),
        "serial_block": t[20:60].strip(),
        "meth": meth[0:20].strip(),
        "agency": meth[20:40].strip(),
        "n_individual": meth[40:50].strip(),
        "calibration_date": meth[50:60].strip(),
        "dazi": dazi[2:8].strip(),
        "zen": tuple(zen[2:20].split()),
        "n_freq": int(nf[0:6]),
    }


def is_selected(meta: dict) -> bool:
    return (meta["serial_block"] == "" and meta["meth"] == "ROBOT"
            and meta["dazi"] == "5.0" and meta["zen"] == ("0.0", "90.0", "5.0"))


def decode_entry(entry: list[str], n_freq: int) -> tuple[list[int], list[str]]:
    vals: list[int] = []
    freqs: list[str] = []
    i = 0
    n = len(entry)
    while i < n:
        lab = label(entry[i])
        if lab == "START OF FREQUENCY":
            fq = entry[i][3:6]
            if not re.match(r"^[GRECJSI][0-9]{2}$", fq):
                raise AntexError(f"bad frequency code {fq!r}")
            freqs.append(fq)
            i += 1
            if i >= n or label(entry[i]) != "NORTH / EAST / UP":
                raise AntexError(f"{fq}: missing NORTH / EAST / UP")
            i += 1
            if i >= n or entry[i][0:8] != "   NOAZI":
                raise AntexError(f"{fq}: missing NOAZI row")
            i += 1
            for k in range(N_AZI):
                if i >= n:
                    raise AntexError(f"{fq}: truncated azimuth rows")
                row = entry[i]
                i += 1
                az = row[0:8]
                if not re.match(r"^ *[0-9]+\.[0-9]$", az) or az.strip() != f"{5 * k}.0":
                    raise AntexError(f"{fq}: azimuth row {k} has azimuth {az!r}")
                if row[8 + 8 * N_ZEN:].strip():
                    raise AntexError(f"{fq}: trailing text on azimuth row {az.strip()}")
                for j in range(N_ZEN):
                    vals.append(parse_value(row[8 + 8 * j:16 + 8 * j]))
            if i >= n or label(entry[i]) != "END OF FREQUENCY":
                raise AntexError(f"{fq}: expected END OF FREQUENCY after 73 rows, got {entry[i] if i < n else 'EOF'!r}")
            if entry[i][3:6] != fq:
                raise AntexError(f"{fq}: END OF FREQUENCY code mismatch")
        elif lab == "START OF FREQ RMS":
            while i < n and label(entry[i]) != "END OF FREQ RMS":
                i += 1
            if i >= n:
                raise AntexError("unterminated FREQ RMS block")
        i += 1
    if len(freqs) != n_freq:
        raise AntexError(f"# OF FREQUENCIES {n_freq} but {len(freqs)} blocks")
    if len(freqs) != len(set(freqs)):
        raise AntexError(f"repeated frequency code in {freqs}")
    if len(vals) != n_freq * BLOCK:
        raise AntexError("value count mismatch")
    return vals, freqs


def dedup_blocks(vals: list[int], freqs: list[str]) -> tuple[list[int], list[list[str]], int]:
    """Drop blocks repeating an earlier block of the same entry (file order)."""
    out: list[int] = []
    groups: list[list[str]] = []
    where: dict[tuple, int] = {}
    dropped = 0
    for b, fq in enumerate(freqs):
        blk = tuple(vals[b * BLOCK:(b + 1) * BLOCK])
        if blk in where:
            groups[where[blk]].append(fq)
            dropped += 1
            continue
        where[blk] = len(groups)
        groups.append([fq])
        out.extend(blk)
    return out, groups, dropped


def safe_name(s: str) -> str:
    return re.sub(r"[^A-Za-z0-9._-]", "_", s)


def process(text: str) -> dict:
    lines = text.replace("\r\n", "\n").split("\n")
    start = check_header(lines)
    entries = split_entries(lines, start)
    stats = {"entries_total": len(entries), "receiver_entries": 0, "selected_entries": 0,
             "duplicate_entries": 0, "kept_entries": 0, "kept_blocks": 0,
             "dropped_duplicate_blocks": 0, "kept_values": 0}
    kept: list[dict] = []
    dups: list[dict] = []
    seen: dict[str, dict] = {}
    for ordinal, entry in enumerate(entries, start=1):
        try:
            meta = entry_meta(entry)
        except AntexError as exc:
            raise AntexError(f"entry {ordinal}: {exc}") from None
        if meta["serial_block"] == "":
            stats["receiver_entries"] += 1
        if not is_selected(meta):
            continue
        stats["selected_entries"] += 1
        try:
            vals, freqs = decode_entry(entry, meta["n_freq"])
        except AntexError as exc:
            raise AntexError(f"entry {ordinal} {meta['antenna_type']} {meta['radome']}: {exc}") from None
        vals, groups, n_dropped = dedup_blocks(vals, freqs)
        payload = struct.pack(f"<{len(vals)}h", *vals)
        digest = hashlib.sha256(payload).hexdigest()
        rec = {"ordinal": ordinal, "meta": meta, "freqs": freqs, "groups": groups,
               "values": vals, "payload": payload, "sha256": digest}
        if digest in seen:
            stats["duplicate_entries"] += 1
            dups.append({"ordinal": ordinal, "meta": meta, "same_as": seen[digest]})
            continue
        seen[digest] = rec
        kept.append(rec)
        stats["kept_entries"] += 1
        stats["kept_blocks"] += len(groups)
        stats["dropped_duplicate_blocks"] += n_dropped
        stats["kept_values"] += len(vals)
    return {"stats": stats, "kept": kept, "dups": dups}


def sample_name(rec: dict) -> str:
    m = rec["meta"]
    return f"e{rec['ordinal']:04d}_{safe_name(m['antenna_type'])}_{safe_name(m['radome'])}.i16"


# --------------------------------------------------------------- self-test
def _syn_entry(typ: str, rad: str, meth: str, dazi: float, zen2: float, freqs: list[str],
               serial: str = "", base: int = 0, rms: bool = False,
               pattern: list[int] | None = None) -> list[str]:
    def lab(body: str, l: str) -> str:
        return f"{body:<60s}{l:<20s}"
    out = [lab("", "START OF ANTENNA"),
           lab(f"{typ:<16s}{rad:<4s}{serial:<20s}", "TYPE / SERIAL NO"),
           lab(f"{meth:<20s}{'Geo++ GmbH':<20s}{1:>10d}{'01-JAN-20':>10s}", "METH / BY / # / DATE"),
           lab(f"  {dazi:6.1f}", "DAZI"),
           lab(f"  {0.0:6.1f}{zen2:6.1f}{5.0:6.1f}", "ZEN1 / ZEN2 / DZEN"),
           lab(f"{len(freqs):6d}", "# OF FREQUENCIES")]
    nz = int(zen2 / 5) + 1
    for fi0, fq in enumerate(freqs):
        fi = pattern[fi0] if pattern else fi0
        out.append(lab(f"   {fq}", "START OF FREQUENCY"))
        out.append(lab(f"{0.1:10.2f}{-0.2:10.2f}{60.0:10.2f}", "NORTH / EAST / UP"))
        out.append("   NOAZI" + "".join(f"{0.0:8.2f}" for _ in range(nz)))
        if dazi > 0:
            for k in range(int(360 / dazi) + 1):
                row = [((base + fi * 7 + k * 3 + j * 11) % 4001 - 2000) / 100 for j in range(nz)]
                row[0] = 0.0
                out.append(f"{k * dazi:8.1f}" + "".join(f"{v:8.2f}" for v in row))
        out.append(lab(f"   {fq}", "END OF FREQUENCY"))
        if rms:
            out.append(lab(f"   {fq}", "START OF FREQ RMS"))
            out.append(lab(f"{0.0:10.2f}{0.0:10.2f}{0.0:10.2f}", "NORTH / EAST / UP"))
            out.append("   NOAZI" + "".join(f"{0.05:8.2f}" for _ in range(nz)))
            out.append(lab(f"   {fq}", "END OF FREQ RMS"))
    out.append(lab("", "END OF ANTENNA"))
    return out


def _syn_file(entries: list[list[str]]) -> str:
    head = [f"{'     1.4':<20s}{'M':<40s}{'ANTEX VERSION / SYST':<20s}",
            f"{'A':<60s}{'PCV TYPE / REFANT':<20s}",
            f"{'synthetic':<60s}{'COMMENT':<20s}",
            f"{'':<60s}{'END OF HEADER':<20s}"]
    lines = head + [ln for e in entries for ln in e]
    return "\n".join(lines) + "\n"


def selftest() -> None:
    assert parse_value("   -0.05") == -5
    assert parse_value("   12.34") == 1234
    assert parse_value("    0.00") == 0
    assert parse_value("   -0.00") == 0
    assert parse_value("   +0.07") == 7
    assert parse_value("  -20.85") == -2085
    for bad in ["   1.234", "    1.2 ", "   1e-01", "        ", "  12.3  "]:
        try:
            parse_value(bad)
        except AntexError:
            pass
        else:
            raise AssertionError(f"accepted bad value {bad!r}")
    ents = [
        _syn_entry("AAA1", "NONE", "ROBOT", 5.0, 90.0, ["G01", "G02"], base=1, rms=True),
        _syn_entry("AAA1", "SCIS", "FIELD", 5.0, 90.0, ["G01", "G02"], base=2),
        _syn_entry("BBB2", "NONE", "ROBOT", 5.0, 90.0, ["G01", "G02", "R01", "E01", "E05"], base=3,
                   pattern=[0, 1, 0, 0, 2]),
        _syn_entry("CCC3", "NONE", "ROBOT", 5.0, 90.0, ["G01", "G02"], base=1),  # duplicate of AAA1
        _syn_entry("DDD4", "NONE", "ROBOT", 0.0, 90.0, ["G01"], base=4),
        _syn_entry("EEE5", "NONE", "ROBOT", 5.0, 80.0, ["G01"], base=5),
        _syn_entry("BLOCK IIF", "", "", 5.0, 90.0, ["G01"], serial="G01       G063", base=6),
        _syn_entry("FFF6", "NONE", "COPIED", 5.0, 90.0, ["G01"], base=7),
        # equals BBB2 only after block de-duplication
        _syn_entry("GGG7", "NONE", "ROBOT", 5.0, 90.0, ["G01", "G02", "E05", "C01"], base=3,
                   pattern=[0, 1, 2, 2]),
    ]
    res = process(_syn_file(ents))
    st = res["stats"]
    assert st == {"entries_total": 9, "receiver_entries": 8, "selected_entries": 4,
                  "duplicate_entries": 2, "kept_entries": 2, "kept_blocks": 5,
                  "dropped_duplicate_blocks": 2, "kept_values": 5 * BLOCK}, st
    k0 = res["kept"][0]
    assert k0["meta"]["antenna_type"] == "AAA1" and k0["freqs"] == ["G01", "G02"]
    # value at freq 0, azimuth row 1, zenith 2: ((1 + 0 + 3 + 22) % 4001 - 2000)
    assert k0["values"][1 * N_ZEN + 2] == (1 + 3 + 22) % 4001 - 2000
    assert k0["values"][0] == 0
    k1 = res["kept"][1]
    assert k1["freqs"] == ["G01", "G02", "R01", "E01", "E05"]
    assert k1["groups"] == [["G01", "R01", "E01"], ["G02"], ["E05"]], k1["groups"]
    assert len(k1["values"]) == 3 * BLOCK
    assert k0["groups"] == [["G01"], ["G02"]]
    assert [d["meta"]["antenna_type"] for d in res["dups"]] == ["CCC3", "GGG7"]
    assert res["dups"][1]["same_as"]["meta"]["antenna_type"] == "BBB2"
    assert sample_name(k0) == "e0001_AAA1_NONE.i16"
    # structural failures must be fatal
    bad = _syn_entry("AAA1", "NONE", "ROBOT", 5.0, 90.0, ["G01"], base=1)
    del bad[20]  # drop one azimuth row
    for text in [_syn_file([bad]),
                 _syn_file([ents[0]]).replace("1.4", "1.3", 1),
                 _syn_file([ents[0]]).replace("   NOAZI", "   NOAZX", 1)]:
        try:
            process(text)
        except AntexError:
            pass
        else:
            raise AssertionError("malformed synthetic ANTEX accepted")
    print("selftest ok")


# ------------------------------------------------------------------- main
def check_expected(stats: dict) -> None:
    for k, v in EXPECTED.items():
        if stats[k] != v:
            raise AntexError(f"{k} = {stats[k]} but pinned expectation is {v}")


def cmd_check(atx: Path) -> None:
    res = process(read_text(atx))
    check_expected(res["stats"])
    print("antex_check_ok " + " ".join(f"{k}={v}" for k, v in res["stats"].items()))


def cmd_build(repo_root: Path, data_dir: str, atx: Path) -> None:
    base = repo_root / data_dir
    res = process(read_text(atx))
    st = res["stats"]
    check_expected(st)
    sdir = base / "samples" / DATASET_ID / SERIES_ID
    idir = base / "index" / DATASET_ID
    fdir = base / "filtered" / DATASET_ID
    for d in (sdir, idir, fdir):
        d.mkdir(parents=True, exist_ok=True)
    for old in sdir.glob("*.i16"):
        old.unlink()
    rows = []
    sizes = []
    for rec in res["kept"]:
        name = sample_name(rec)
        path = sdir / name
        tmp = path.with_suffix(".tmp")
        tmp.write_bytes(rec["payload"])
        tmp.replace(path)
        m = rec["meta"]
        vals = rec["values"]
        sizes.append(len(vals))
        rows.append({
            "dataset_id": DATASET_ID,
            "series_id": SERIES_ID,
            "sample_path": str(path.relative_to(base)),
            "numeric_kind": "int",
            "bit_width": 16,
            "endianness": "little",
            "element_size_bytes": 2,
            "sample_size_bytes": len(rec["payload"]),
            "value_count": len(vals),
            "shape": [len(rec["groups"]), N_AZI, N_ZEN],
            "axes": ["distinct_calibration_block_file_order", "azimuth_0_to_360_by_5deg", "zenith_0_to_90_by_5deg"],
            "unit": "0.01 mm",
            "min": min(vals),
            "max": max(vals),
            "sha256": rec["sha256"],
            "source_entry_ordinal": rec["ordinal"],
            "antenna_type": m["antenna_type"],
            "radome": m["radome"],
            "calibration_method": m["meth"],
            "calibration_agency": m["agency"],
            "n_individual_antennas": m["n_individual"],
            "calibration_date": m["calibration_date"],
            "frequencies": rec["freqs"],
            "frequency_groups": rec["groups"],
        })
    with (idir / "samples.jsonl").open("w", encoding="utf-8") as fh:
        for r in rows:
            fh.write(json.dumps(r, sort_keys=True) + "\n")
    with (fdir / "duplicate_entries.tsv").open("w", encoding="utf-8") as fh:
        fh.write("source_entry_ordinal\tantenna_type\tradome\tsame_values_as_ordinal\tsame_values_as_type\tsame_values_as_radome\n")
        for d in res["dups"]:
            s = d["same_as"]
            fh.write(f"{d['ordinal']}\t{d['meta']['antenna_type']}\t{d['meta']['radome']}\t"
                     f"{s['ordinal']}\t{s['meta']['antenna_type']}\t{s['meta']['radome']}\n")
    sizes.sort()
    total_bytes = sum(r["sample_size_bytes"] for r in rows)
    print("build_ok " + " ".join(f"{k}={v}" for k, v in st.items())
          + f" samples={len(rows)} total_bytes={total_bytes} median_values={sizes[len(sizes) // 2]}"
          + f" min={min(r['min'] for r in rows)} max={max(r['max'] for r in rows)}")


def main() -> None:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("selftest")
    c = sub.add_parser("check-downloads")
    c.add_argument("--atx", required=True, type=Path)
    b = sub.add_parser("build")
    b.add_argument("--repo-root", required=True, type=Path)
    b.add_argument("--data-dir", required=True)
    b.add_argument("--atx", required=True, type=Path)
    a = ap.parse_args()
    try:
        if a.cmd == "selftest":
            selftest()
        elif a.cmd == "check-downloads":
            cmd_check(a.atx)
        else:
            cmd_build(a.repo_root, a.data_dir, a.atx)
    except AntexError as exc:
        print(f"FATAL: {exc}", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
