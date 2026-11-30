#!/usr/bin/env python3
"""Independent verifier for kgs_las_gamma_ray_f32.

Does not import the build module. It re-implements the eligibility rules with
its own LAS reader, re-derives every expected sample from the local archive,
and checks the emitted files, the index and the manifest against that
derivation. The archive list and per-archive pins (exact size,
central-directory offset and SHA-256) come from manifest.toml and are checked
before any archive is read. Archives are processed in year order and members
in name order; the exact- and near-duplicate rules run over the union of all
years. Output checks: plus output-level invariants (finite, no NULL left, no interior
gap, >= 1,000 values, non-constant, no dominant value, unique arrays,
float32 round-trip min/max, no two samples sharing a non-constant run of
64 consecutive values).
"""

from __future__ import annotations

import argparse
import collections
import hashlib
import json
import math
import re
import struct
import sys
import tomllib
import zipfile
from pathlib import Path

DATASET_ID = "kgs_las_gamma_ray_f32"
SERIES_ID = "gr_gapi_f32"


def fail(msg: str) -> None:
    raise SystemExit(f"FATAL: {msg}")


def las_sections(text: str) -> list[tuple[str, list[str]]]:
    out: list[tuple[str, list[str]]] = []
    for line in text.splitlines():
        s = line.lstrip()
        if s.startswith("~"):
            out.append((s[1:2].upper(), []))
        elif out:
            out[-1][1].append(line)
    return out


def kv(line: str):
    # MNEM.UNIT VALUE : DESC  (mnemonic up to the first period; unit directly after it)
    m = re.match(r"^\s*([^.]*)\.(\S*)(.*)$", line)
    if not m:
        return None
    value = m.group(3)
    if ":" in value:
        value = value[: value.rindex(":")]
    return m.group(1).strip().upper(), m.group(2), value.strip()


def derive(data: bytes):
    """Return (float32 bytes, null) for an eligible member, else None."""
    text = data.decode("latin-1")
    secs = las_sections(text)
    if [name for name, _ in secs].count("A") != 1 or secs[-1][0] != "A":
        return None
    header_text = text[: re.search(r"(?m)^[ \t]*~[Aa]", text).start()]
    if re.search(r"neura\s*log|digiti[sz]|raster", header_text, re.I):
        return None
    info: dict[str, dict] = collections.defaultdict(dict)
    curves = []
    for name, lines in secs[:-1]:
        for line in lines:
            if not line.strip() or line.lstrip().startswith("#"):
                continue
            parsed = kv(line)
            if parsed is None:
                continue
            if name == "C":
                curves.append(parsed)
            elif parsed[0] not in info[name]:
                info[name][parsed[0]] = parsed
    vers = info["V"].get("VERS", ("", "", ""))[2].split()
    wrap = info["V"].get("WRAP", ("", "", ""))[2].split()
    if not vers or not re.fullmatch(r"2(\.\d*)?", vers[0]) or not wrap or wrap[0].upper() != "NO":
        return None
    try:
        _, step_unit, step_val = info["W"]["STEP"]
        step = float(step_val.split()[0])
        null = float(info["W"]["NULL"][2].split()[0])
    except (KeyError, ValueError, IndexError):
        return None
    if step_unit.upper() not in {"F", "FT"} or abs(abs(step) - 0.5) > 1e-9:
        return None
    gr = [i for i, c in enumerate(curves) if c[0] == "GR"]
    if len(curves) < 2 or len(gr) != 1 or gr[0] == 0 or curves[gr[0]][1].upper() not in {"GAPI", "API"}:
        return None
    gi = gr[0]
    if "HALLIBURTON" in info["W"].get("SRVC", ("", "", ""))[2].upper():
        return None
    date_lines = [kv(ln) for name, lines in secs[:-1] if name in ("W", "P") for ln in lines
                  if ln.strip() and not ln.lstrip().startswith("#")]
    for parsed in date_lines:
        if parsed is not None:
            mnem, _u, value = parsed
            if not re.fullmatch(r"DATE[0-9]*|LDAT|LOGDATE", mnem):
                continue
            yrs = [int(t) for t in re.findall(r"(?:^|\D)((?:19|20)[0-9]{2})(?=\D|$)", value)]
            if not yrs:
                for t in re.findall(r"(?:^|\D)[0-9]{1,2}[-/][0-9]{1,2}[-/]([0-9]{2})(?=\D|$)", value):
                    yrs.append((1900 if int(t) >= 30 else 2000) + int(t))
            if yrs and min(yrs) < 2000:
                return None
    rows = [ln.split() for ln in secs[-1][1] if ln.strip() and not ln.lstrip().startswith("#")]
    if not rows or any(len(r) != len(curves) for r in rows):
        return None
    try:
        depth = [float(r[0]) for r in rows]
        vals = [float(r[gi]) for r in rows]
    except ValueError:
        return None
    if any(abs(depth[i] - depth[i - 1] - step) > 1e-3 for i in range(1, len(depth))):
        return None
    if not all(math.isfinite(v) for v in vals):
        return None
    good = [i for i, v in enumerate(vals) if v != null]
    if not good:
        return None
    if any(not re.fullmatch(r"-?\d+\.\d{4}", rows[i][gi]) for i in good):
        return None
    lo_i, hi_i = good[0], good[-1]
    if len(good) != hi_i - lo_i + 1:
        return None  # interior NULL
    kept = vals[lo_i: hi_i + 1]
    if any(v <= -999.0 or v >= 9999.0 for v in kept):
        return None
    if len(kept) < 1000:
        return None
    raw = struct.pack(f"<{len(kept)}f", *kept)
    words = collections.Counter(raw[i:i + 4] for i in range(0, len(raw), 4))
    if len(words) < 2 or max(words.values()) > 0.5 * len(kept):
        return None
    return raw, null


def windows64(raw: bytes):
    """64-bit MD5 prefixes (as ints) of the non-constant runs of 64 consecutive float32 words."""
    out = set()
    for off in range(0, len(raw) - 256 + 1, 4):
        win = raw[off:off + 256]
        if win == win[:4] * 64:
            continue
        out.add(int.from_bytes(hashlib.md5(win).digest()[:8], "big"))
    return out


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--downloads", required=True)
    ap.add_argument("--manifest", required=True)
    ap.add_argument("--index", required=True)
    ap.add_argument("--stats", required=True)
    ap.add_argument("--data-root", required=True)
    args = ap.parse_args(argv)
    data_root = Path(args.data_root).resolve()
    manifest = tomllib.loads(Path(args.manifest).read_text(encoding="utf-8"))

    # Per-archive pins, checked before reading.
    archives = []
    for res in manifest["resources"]:
        if res.get("type") != "archive":
            continue
        year = int(res["archive_year"])
        path = Path(args.downloads) / f"{year}.zip"
        if res["local_path"] != f"downloads/{DATASET_ID}/{year}.zip":
            fail(f"{res['id']}: unexpected local_path {res['local_path']}")
        if not path.is_file() or path.stat().st_size != res["size_bytes"]:
            fail(f"{path}: missing or size != pinned {res['size_bytes']}")
        with path.open("rb") as fh:
            fh.seek(res["central_directory_offset"])
            if hashlib.sha256(fh.read()).hexdigest() != res["central_directory_sha256"]:
                fail(f"{path}: central-directory SHA-256 differs from the manifest pin")
        archives.append((year, path))
    archives.sort()
    if not archives or len({y for y, _ in archives}) != len(archives):
        fail("manifest must declare one archive resource per distinct year")
    print("archive_pins=ok years=" + ",".join(str(y) for y, _ in archives))

    rows = [json.loads(line) for line in Path(args.index).read_text(encoding="utf-8").splitlines() if line.strip()]
    if not rows:
        fail("empty index")
    by_member = {}
    for row in rows:
        for key, want in (("dataset_id", DATASET_ID), ("series_id", SERIES_ID), ("numeric_kind", "float"),
                          ("bit_width", 32), ("float_format", "ieee754"), ("endianness", "little"),
                          ("element_size_bytes", 4)):
            if row.get(key) != want:
                fail(f"{row.get('source_member')}: index {key}={row.get(key)!r}, expected {want!r}")
        key = (row.get("source_archive"), row["source_member"])
        if key in by_member:
            fail(f"duplicate index member {key}")
        if row["sample_path"] != f"samples/{DATASET_ID}/{SERIES_ID}/{key[0]}_{key[1].rsplit('.', 1)[0]}.bin":
            fail(f"{key}: unexpected sample_path {row['sample_path']}")
        by_member[key] = row

    # Output-level invariants.
    hashes = set()
    out_windows: dict[int, tuple] = {}
    total_bytes = 0
    for row in rows:
        path = data_root / row["sample_path"]
        raw = path.read_bytes()
        n = len(raw) // 4
        if len(raw) != row["sample_size_bytes"] or n != row["value_count"] or len(raw) % 4:
            fail(f"{path}: size/value_count mismatch")
        if n < 1000:
            fail(f"{path}: fewer than 1,000 values")
        vals = struct.unpack(f"<{n}f", raw)
        null32 = struct.unpack("<f", struct.pack("<f", row["null_value"]))[0]
        if any(not math.isfinite(v) for v in vals):
            fail(f"{path}: non-finite value")
        if any(v == null32 for v in vals):
            fail(f"{path}: NULL value left inside the sample")
        if min(vals) != row["min"] or max(vals) != row["max"]:
            fail(f"{path}: min/max differ from the float32 round-trip")
        words = collections.Counter(raw[i:i + 4] for i in range(0, len(raw), 4))
        if len(words) < 2:
            fail(f"{path}: constant sample")
        if max(words.values()) > 0.5 * n:
            fail(f"{path}: one value covers more than half of the sample")
        digest = hashlib.sha256(raw).hexdigest()
        if digest != row["sha256"] or digest in hashes:
            fail(f"{path}: sha256 mismatch or duplicate array")
        hashes.add(digest)
        total_bytes += len(raw)
        for win in windows64(raw):
            if win in out_windows:
                fail(f"{path}: shares a 64-value run with {out_windows[win]}")
            out_windows[win] = (row["source_archive"], row["source_member"])
    series_dir = data_root / "samples" / DATASET_ID / SERIES_ID
    on_disk = {p.resolve() for p in series_dir.glob("*")}
    indexed = {(data_root / r["sample_path"]).resolve() for r in rows}
    if on_disk != indexed:
        fail(f"sample directory and index disagree: {len(on_disk ^ indexed)} paths")

    del out_windows
    # Independent re-derivation from the archives (year order, then name order).
    seen = set()
    cands = []
    expected = []
    aggregate = hashlib.sha256()
    for year, path in archives:
        with zipfile.ZipFile(path) as zf:
            names = sorted(zf.namelist())
            for k, name in enumerate(names, 1):
                got = derive(zf.read(name))
                if got is None:
                    continue
                raw, null = got
                digest = hashlib.sha256(raw).hexdigest()
                if digest in seen:
                    continue
                seen.add(digest)
                cands.append(((year, name), raw, digest, null))
                if k % 500 == 0:
                    print(f"verify progress archive={year} members={k}/{len(names)} candidates={len(cands)}", flush=True)
    # Near-duplicate rule, re-derived over the union: longest curve first
    # (ties: earlier year, then earlier name); drop any curve sharing a
    # non-constant run of 64 consecutive float32 values with a curve kept.
    claimed: set[int] = set()
    survivors = set()
    for key, raw, _, _ in sorted(cands, key=lambda c: (-len(c[1]), c[0])):
        wins = windows64(raw)
        if not wins.isdisjoint(claimed):
            continue
        claimed |= wins
        survivors.add(key)
    del claimed
    for key, raw, digest, null in cands:
        if key not in survivors:
            continue
        expected.append(key)
        row = by_member.get(key)
        if row is None:
            fail(f"{key}: eligible under the independent rules but missing from the index")
        if row["sha256"] != digest or row["null_value"] != null:
            fail(f"{key}: re-derived GR array differs from the emitted sample")
        aggregate.update(raw)
    extra = set(by_member) - set(expected)
    if extra:
        fail(f"{len(extra)} indexed members are not eligible under the independent rules, e.g. {sorted(extra)[:3]}")
    if [(r["source_archive"], r["source_member"]) for r in rows] != expected:
        fail("index order differs from (year, member name) order")

    stats = json.loads(Path(args.stats).read_text(encoding="utf-8"))
    if stats["aggregate_sha256"] != aggregate.hexdigest() or stats["samples"] != len(rows):
        fail("ingest_stats.json disagrees with the re-derivation")
    by_year = collections.Counter(str(r["source_archive"]) for r in rows)
    if stats.get("samples_by_archive") != dict(sorted(by_year.items())):
        fail("ingest_stats.json samples_by_archive disagrees with the index")
    series = [s for s in manifest["series"] if s["id"] == SERIES_ID]
    if len(series) != 1:
        fail("manifest must declare exactly one gr_gapi_f32 series")
    if series[0]["sample_count"] != len(rows) or series[0]["total_size_bytes"] != total_bytes:
        fail(f"manifest sample_count/total_size_bytes ({series[0]['sample_count']}/{series[0]['total_size_bytes']}) "
             f"!= realized ({len(rows)}/{total_bytes})")
    counts = sorted(r["value_count"] for r in rows)
    print(json.dumps({"verified_samples": len(rows), "values": sum(counts), "bytes": total_bytes,
                      "median_values": counts[len(counts) // 2], "samples_by_archive": dict(sorted(by_year.items())),
                      "aggregate_sha256": aggregate.hexdigest()}))
    print("verify=ok")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
