"""Shared derivation of trimmed uint8 sweeps from the range-fetched members.

Used by validate_download.py and build.py. verify.py re-derives the samples
through a separate path (time-array trimming, array-based narrowing check).
"""
from __future__ import annotations

import array
import csv
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import hz_zarr as hz  # noqa: E402

W = hz.ROW_WIDTH
MAX_SKIPPED_MISSIONS = 2

if sys.byteorder != "little":
    raise SystemExit("FATAL: this recipe assumes a little-endian host")


def range_path(ddir: Path, mission: str, member: str) -> Path:
    return ddir / "ranges" / f"{mission}__{member.replace('/', '~')}.tarrange"


def load_targets(missions_tsv: Path, ddir: Path):
    missions = [r["mission"] for r in csv.DictReader(open(missions_tsv), delimiter="\t")]
    targets, skipped = [], []
    for m in missions:
        tj, sj = ddir / "walk" / f"{m}.targets.json", ddir / "walk" / f"{m}.skip.json"
        if tj.exists():
            targets.append(json.loads(tj.read_text()))
        elif sj.exists():
            skipped.append(json.loads(sj.read_text()))
        else:
            raise SystemExit(f"FATAL: {m}: header walk missing (rerun download.sh)")
    return missions, targets, skipped


def member_payload(ddir: Path, t: dict, m: dict) -> bytes:
    p = range_path(ddir, t["mission"], m["member"])
    buf = p.read_bytes()
    want = m["data_offset"] + m["size"] - m["header_start"]
    if len(buf) != want:
        raise hz.DecodeError(f"{p.name}: {len(buf)} bytes, expected {want}")
    frame = bytes(hz.parse_member_range(buf, m["member"]))
    if len(frame) != m["size"]:
        raise hz.DecodeError(f"{p.name}: payload size mismatch")
    return frame


def decode_mission(ddir: Path, t: dict) -> dict:
    """Decode the selected members of one mission.

    Returns {"lo", "hi", "valid" (array 'I' over all N sweeps), "intensity"
    (raw <f4 bytes of the chunk), "time" (raw <f8 bytes starting at row
    time_row0), "time_row0"}.
    """
    ci = hz.check_zarray("intensity", t["zarrays"]["intensity"])
    ct = hz.check_zarray("time", t["zarrays"]["time"])
    cv = hz.check_zarray("valid", t["zarrays"]["valid"])
    lo, hi = t["rows"]
    c = t["intensity_chunk"]
    if c != ci["nchunks"] // 2 or lo != c * ci["chunk_rows"] or hi != min(ci["n"], lo + ci["chunk_rows"]):
        raise hz.DecodeError(f"{t['mission']}: selection does not follow the middle-chunk rule")
    by_role: dict[str, list] = {"intensity": [], "time": [], "valid": []}
    for m in t["members"]:
        by_role[m["role"]].append(m)
    if len(by_role["intensity"]) != 1 or len(by_role["valid"]) != 1:
        raise hz.DecodeError(f"{t['mission']}: expected one intensity and one valid member")
    mi = by_role["intensity"][0]
    if mi["member"] != f"hesai_points/intensity/{c}.0":
        raise hz.DecodeError(f"{t['mission']}: unexpected intensity member {mi['member']}")
    inten = hz.decode_chunk(member_payload(ddir, t, mi), ci)
    tcs = list(range(lo // ct["chunk_rows"], (hi - 1) // ct["chunk_rows"] + 1))
    if [m["member"] for m in by_role["time"]] != [f"hesai_points/time/{k}.0" for k in tcs]:
        raise hz.DecodeError(f"{t['mission']}: time members do not cover rows {lo}..{hi}")
    tim = b"".join(hz.decode_chunk(member_payload(ddir, t, m), ct) for m in by_role["time"])
    if by_role["valid"][0]["member"] != "hesai_points/valid/0.0":
        raise hz.DecodeError(f"{t['mission']}: unexpected valid member")
    vraw = hz.decode_valid(member_payload(ddir, t, by_role["valid"][0]), cv)
    valid = array.array("I")
    valid.frombytes(vraw)
    if len(valid) != ci["n"]:
        raise hz.DecodeError(f"{t['mission']}: valid has {len(valid)} rows, expected {ci['n']}")
    return {"lo": lo, "hi": hi, "valid": valid, "intensity": inten, "time": tim,
            "time_row0": tcs[0] * ct["chunk_rows"]}


def iter_sweeps(t: dict, dec: dict):
    """Yield (row, n_valid, uint8 bytes, time stats) for each sweep in the chunk.

    Contract checks (fatal, DecodeError): valid count within the row width;
    intensity zero beyond the valid count; time non-zero for every valid point
    and zero beyond it; every valid intensity exactly integral in 0..255.
    """
    lo, hi = dec["lo"], dec["hi"]
    inten, tim, t0row = dec["intensity"], dec["time"], dec["time_row0"]
    for g in range(lo, hi):
        r = g - lo
        n = dec["valid"][g]
        if n > W:
            raise hz.DecodeError(f"{t['mission']} row {g}: valid {n} > {W}")
        ib = inten[r * W * 4:(r + 1) * W * 4]
        pad = ib[n * 4:]
        if pad.count(0) != len(pad):
            raise hz.DecodeError(f"{t['mission']} row {g}: non-zero intensity beyond valid count {n}")
        tr = g - t0row
        tb = tim[tr * W * 8:(tr + 1) * W * 8]
        tpad = tb[n * 8:]
        if tpad.count(0) != len(tpad):
            raise hz.DecodeError(f"{t['mission']} row {g}: non-zero time beyond valid count {n}")
        times = array.array("d")
        times.frombytes(tb[:n * 8])
        if 0.0 in times:
            raise hz.DecodeError(f"{t['mission']} row {g}: zero time inside the valid span")
        u8 = hz.narrow_f32_row(ib[:n * 4])
        tstats = {"t_first": times[0], "t_last": times[-1]} if n else {"t_first": None, "t_last": None}
        yield g, n, u8, tstats
