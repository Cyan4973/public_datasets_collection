#!/usr/bin/env python3
"""COSMIC-METISSE MESA EEP track tables -> raw little-endian float64 samples.

Two subcommands with deliberately separate code paths:

  build   streams Standard.tar.gz with tarfile mode 'r|gz', parses every
          selected ``*/eeps/*_history.data.eep`` member with float(token), and
          writes one row-major float64 matrix (N_pts x N_col) per track.
  verify  re-streams the archive with gzip + a hand-written ustar/pax header
          reader, re-tokenizes the tables with a regex-based parser, and
          byte-compares every sample against the re-derived values; it also
          checks the index, the stats file and the manifest counts.

Pure standard library only.
"""
from __future__ import annotations

import argparse
import gzip
import hashlib
import json
import math
import re
import struct
import sys
import tarfile
import tomllib
from pathlib import Path

DATASET_ID = "unc_cosmic_metisse_mesa_eep_stellar_tracks_f64"
TOP = "Standard"
TRACK_SETS = {
    "hydrogen": "metisse_hydrogen_star_eep_track_f64",
    "helium": "metisse_helium_star_eep_track_f64",
}
# All 28 metallicity folders published in each track set (pinned).
ALL_Z = [
    "Z0000014", "Z0000021", "Z0000028", "Z0000042", "Z0000056", "Z0000070",
    "Z0000098", "Z0000140", "Z0000210", "Z0000280", "Z0000420", "Z0000560",
    "Z0000700", "Z0000980", "Z0001400", "Z0002100", "Z0002800", "Z0004200",
    "Z0005600", "Z0007000", "Z0009800", "Z0014000", "Z0021000", "Z0028000",
    "Z0042000", "Z0056000", "Z0070000", "Z0098000",
]
# Deterministic subset: every other folder of the ascending-Z list (indices
# 0, 2, ..., 26), i.e. 14 metallicities spanning Z = 1.4e-5 .. 0.07.
KEEP_Z = ALL_Z[0::2]
MIN_TRACK_VALUES = 1000  # stub tracks (e.g. single-EEP N_pts=1 runs) are skipped
SENTINEL = -99.0
MAX_PRIMARY_BYTES = 1_000_000_000

MEMBER_RE = re.compile(
    r"^" + TOP + r"/(hydrogen|helium)/folder_(Z\d{7})/eeps/(\d{8})_history\.data\.eep$"
)
FOLDER_RE = re.compile(r"^" + TOP + r"/(hydrogen|helium)/folder_(Z\d{7})(?:/.*)?$")


def z_value(folder: str) -> float:
    return int(folder[1:]) * 1e-6


# ---------------------------------------------------------------- build path

def parse_float_token(tok: str) -> float:
    try:
        value = float(tok)
    except ValueError:
        # Fortran drops the 'E' when the exponent needs three digits: 1.0-100
        m = re.fullmatch(r"([+-]?(?:\d+\.?\d*|\.\d+))([+-]\d{2,3})", tok)
        if not m:
            raise ValueError(f"unparseable numeric token {tok!r}")
        value = float(f"{m.group(1)}E{m.group(2)}")
    if not math.isfinite(value):
        raise ValueError(f"non-finite numeric token {tok!r}")
    return value


def parse_track(text: str, where: str) -> dict:
    lines = text.splitlines()
    header = [ln for ln in lines if ln.startswith("#")]
    data = [ln for ln in lines if ln.strip() and not ln.startswith("#")]
    first_data = next(i for i, ln in enumerate(lines) if ln.strip() and not ln.startswith("#"))
    if any(ln.startswith("#") for ln in lines[first_data:]):
        raise ValueError(f"{where}: header line after data rows")
    meta: dict = {}
    for i, ln in enumerate(header):
        toks = ln[1:].split()
        if toks[:2] == ["Yinit", "Zinit"]:
            vals = header[i + 1][1:].split()
            meta["y_init"] = float(vals[0])
            meta["z_init"] = float(vals[1])
            meta["fe_h"] = float(vals[2])
        elif toks[:4] == ["initial_mass", "N_pts", "N_EEP", "N_col"]:
            vals = header[i + 1][1:].split()
            meta["initial_mass"] = float(vals[0])
            meta["n_pts"] = int(vals[1])
            meta["n_eep"] = int(vals[2])
            meta["n_col"] = int(vals[3])
            meta["phase"] = vals[4] if len(vals) > 4 else ""
            meta["star_type"] = vals[5] if len(vals) > 5 else ""
        elif toks[:1] == ["EEPs:"]:
            meta["eeps"] = [int(t) for t in toks[1:]]
        elif ln.startswith("# MESA revision number"):
            meta["mesa_revision"] = ln.split("=")[1].strip()
    for key in ("initial_mass", "n_pts", "n_col", "z_init", "eeps", "mesa_revision"):
        if key not in meta:
            raise ValueError(f"{where}: header lacks {key}")
    names = lines[first_data - 1][1:].split()
    numbers = lines[first_data - 2][1:].split()
    if len(names) != meta["n_col"] or numbers != [str(i) for i in range(1, meta["n_col"] + 1)]:
        raise ValueError(f"{where}: column header does not match N_col={meta['n_col']}")
    if len(data) != meta["n_pts"]:
        raise ValueError(f"{where}: {len(data)} data rows but N_pts={meta['n_pts']}")
    if len(meta["eeps"]) != meta.get("n_eep", len(meta["eeps"])):
        raise ValueError(f"{where}: EEPs list length != N_EEP")
    values: list[float] = []
    ncol = meta["n_col"]
    for r, ln in enumerate(data):
        toks = ln.split()
        if len(toks) != ncol:
            raise ValueError(f"{where}: row {r + 1} has {len(toks)} tokens, expected {ncol}")
        values.extend(parse_float_token(t) for t in toks)
    meta["columns"] = names
    meta["values"] = values
    return meta


def build(args: argparse.Namespace) -> int:
    data_root = Path(args.data_root)
    samples_dir = Path(args.samples_dir)
    index_path = Path(args.index)
    stats_path = Path(args.stats)
    for d in (samples_dir, index_path.parent, stats_path.parent):
        d.mkdir(parents=True, exist_ok=True)
    for series_id in TRACK_SETS.values():
        sd = samples_dir / series_id
        if sd.exists():
            for old in sd.glob("*.f64"):
                old.unlink()
        sd.mkdir(parents=True, exist_ok=True)

    seen_folders = {s: set() for s in TRACK_SETS}
    eep_members = {s: 0 for s in TRACK_SETS}
    keys_seen: set = set()
    columns_by_set: dict[str, list[str]] = {}
    revisions: set = set()
    other_members: list[str] = []
    skipped: list[dict] = []
    rows: list[dict] = []
    total_bytes = 0

    with tarfile.open(args.archive, mode="r|gz") as tar:
        for member in tar:
            name = member.name
            base = name.rsplit("/", 1)[-1]
            if base.startswith("._"):
                continue
            fm = FOLDER_RE.match(name)
            if fm:
                seen_folders[fm.group(1)].add(fm.group(2))
            m = MEMBER_RE.match(name)
            if not m:
                if member.isfile():
                    other_members.append(name)
                continue
            if not member.isfile():
                raise SystemExit(f"eep member is not a regular file: {name}")
            track_set, folder, mass_tag = m.groups()
            eep_members[track_set] += 1
            if folder not in KEEP_Z:
                continue
            key = (track_set, folder, mass_tag)
            if key in keys_seen:
                raise SystemExit(f"duplicate track member {name}")
            keys_seen.add(key)
            text = tar.extractfile(member).read().decode("ascii")
            try:
                tr = parse_track(text, name)
            except (ValueError, StopIteration) as exc:
                raise SystemExit(f"parse failure: {exc}")
            revisions.add(tr["mesa_revision"])
            nvals = len(tr["values"])
            if nvals < MIN_TRACK_VALUES:
                skipped.append({"member": name, "n_pts": tr["n_pts"], "n_col": tr["n_col"],
                                "initial_mass": tr["initial_mass"], "reason": "fewer than 1000 values"})
                continue
            prev = columns_by_set.setdefault(track_set, tr["columns"])
            if prev != tr["columns"]:
                raise SystemExit(f"{name}: column set differs from the rest of the {track_set} set")
            vals = tr["values"]
            if min(vals) == max(vals):
                raise SystemExit(f"{name}: constant track")
            series_id = TRACK_SETS[track_set]
            rel = f"samples/{DATASET_ID}/{series_id}/{folder}_{mass_tag}.f64"
            raw = struct.pack(f"<{nvals}d", *vals)
            (data_root / rel).write_bytes(raw)
            total_bytes += len(raw)
            zeros = sum(1 for v in vals if v == 0.0)
            sentinels = sum(1 for v in vals if v == SENTINEL)
            rows.append({
                "dataset_id": DATASET_ID,
                "series_id": series_id,
                "sample_path": rel,
                "numeric_kind": "float",
                "bit_width": 64,
                "endianness": "little",
                "float_format": "ieee754",
                "element_size_bytes": 8,
                "sample_size_bytes": len(raw),
                "value_count": nvals,
                "shape": [tr["n_pts"], tr["n_col"]],
                "track_set": track_set,
                "source_member": name,
                "z_folder": folder,
                "z_folder_value": z_value(folder),
                "z_init_header": tr["z_init"],
                "y_init_header": tr["y_init"],
                "initial_mass": tr["initial_mass"],
                "n_pts": tr["n_pts"],
                "n_eep": tr.get("n_eep"),
                "n_col": tr["n_col"],
                "eeps": tr["eeps"],
                "phase": tr["phase"],
                "star_type": tr["star_type"],
                "zero_fraction": round(zeros / nvals, 6),
                "sentinel_minus99_fraction": round(sentinels / nvals, 6),
                "min": min(vals),
                "max": max(vals),
                "sha256": hashlib.sha256(raw).hexdigest(),
            })

    for track_set in TRACK_SETS:
        if seen_folders[track_set] != set(ALL_Z):
            raise SystemExit(
                f"{track_set}: metallicity folders differ from the pinned 28: "
                f"missing={sorted(set(ALL_Z) - seen_folders[track_set])} "
                f"extra={sorted(seen_folders[track_set] - set(ALL_Z))}")
        for folder in KEEP_Z:
            if not any(r["track_set"] == track_set and r["z_folder"] == folder for r in rows):
                raise SystemExit(f"{track_set}/{folder}: no retained tracks")
    if revisions != {"24081"}:
        raise SystemExit(f"unexpected MESA revisions {sorted(revisions)}")
    if total_bytes > MAX_PRIMARY_BYTES:
        raise SystemExit(f"primary output {total_bytes} exceeds the 1 GB cap")

    rows.sort(key=lambda r: r["sample_path"])
    with index_path.open("w", encoding="utf-8") as fh:
        for r in rows:
            fh.write(json.dumps(r, sort_keys=True) + "\n")

    per_series = {}
    for track_set, series_id in TRACK_SETS.items():
        sr = [r for r in rows if r["series_id"] == series_id]
        zf = sorted(r["zero_fraction"] for r in sr)
        sf = sorted(r["sentinel_minus99_fraction"] for r in sr)
        per_series[series_id] = {
            "track_set": track_set,
            "sample_count": len(sr),
            "total_size_bytes": sum(r["sample_size_bytes"] for r in sr),
            "value_count": sum(r["value_count"] for r in sr),
            "eep_members_in_archive_all_z": eep_members[track_set],
            "n_pts_distribution": _counts(r["n_pts"] for r in sr),
            "tracks_per_z_folder": _counts(r["z_folder"] for r in sr),
            "initial_mass_min": min(r["initial_mass"] for r in sr),
            "initial_mass_max": max(r["initial_mass"] for r in sr),
            "zero_fraction_median": zf[len(zf) // 2],
            "zero_fraction_max": zf[-1],
            "sentinel_fraction_median": sf[len(sf) // 2],
            "sentinel_fraction_max": sf[-1],
            "columns": columns_by_set[track_set],
        }
    stats = {
        "dataset_id": DATASET_ID,
        "archive": str(args.archive),
        "kept_z_folders": KEEP_Z,
        "all_z_folders": ALL_Z,
        "min_track_values": MIN_TRACK_VALUES,
        "skipped_tracks": skipped,
        "non_eep_files": other_members,
        "series": per_series,
        "sample_count": len(rows),
        "total_size_bytes": total_bytes,
    }
    stats_path.write_text(json.dumps(stats, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    for sid, s in per_series.items():
        print(f"series={sid} samples={s['sample_count']} bytes={s['total_size_bytes']} "
              f"values={s['value_count']} zero_frac_median={s['zero_fraction_median']} "
              f"zero_frac_max={s['zero_fraction_max']} sentinel_frac_max={s['sentinel_fraction_max']}")
    print(f"skipped_stub_tracks={len(skipped)} total_samples={len(rows)} total_bytes={total_bytes}")
    return 0


def _counts(items) -> dict:
    out: dict = {}
    for it in items:
        out[str(it)] = out.get(str(it), 0) + 1
    return dict(sorted(out.items()))


# --------------------------------------------------------------- verify path

NUM_RE = re.compile(r"[+-]?(?:\d+\.\d*|\.\d+|\d+)(?:[EeDd]?[+-]?\d+)?")


def v_token(tok: str) -> float:
    t = tok.replace("D", "E").replace("d", "E")
    if "E" not in t and "e" not in t:
        m = re.fullmatch(r"([+-]?[\d.]+)([+-]\d+)", t)
        if m:
            t = m.group(1) + "E" + m.group(2)
    return float(t)


def iter_tar(path: str):
    """Minimal ustar/pax reader over a gzip stream (verify-only path)."""
    with gzip.open(path, "rb") as fh:
        pax_path = None
        while True:
            hdr = fh.read(512)
            if len(hdr) < 512:
                raise SystemExit("truncated tar stream")
            if hdr == b"\0" * 512:
                return
            size = int(hdr[124:136].strip(b"\0 ") or b"0", 8)
            typ = hdr[156:157]
            name = hdr[:100].split(b"\0", 1)[0].decode("utf-8")
            prefix = hdr[345:500].split(b"\0", 1)[0].decode("utf-8")
            if prefix:
                name = prefix + "/" + name
            body = fh.read(size)
            fh.read((512 - size % 512) % 512)
            if typ == b"x":
                pos = 0
                while pos < len(body):
                    sp = body.index(b" ", pos)
                    ln = int(body[pos:sp])
                    k, _, v = body[sp + 1:pos + ln - 1].partition(b"=")
                    if k == b"path":
                        pax_path = v.decode("utf-8")
                    pos += ln
                continue
            if typ == b"g":
                continue
            if pax_path is not None:
                name, pax_path = pax_path, None
            yield name, typ, body


def verify(args: argparse.Namespace) -> int:
    data_root = Path(args.data_root)
    rows = [json.loads(ln) for ln in Path(args.index).read_text(encoding="utf-8").splitlines() if ln.strip()]
    by_member = {r["source_member"]: r for r in rows}
    if len(by_member) != len(rows):
        raise SystemExit("duplicate source members in index")
    required = ["dataset_id", "series_id", "sample_path", "numeric_kind", "bit_width", "endianness",
                "element_size_bytes", "sample_size_bytes", "value_count"]
    for r in rows:
        for k in required:
            if k not in r:
                raise SystemExit(f"index row lacks {k}: {r.get('sample_path')}")
        if (r["dataset_id"], r["numeric_kind"], r["bit_width"], r["endianness"], r["element_size_bytes"]) != (
                DATASET_ID, "float", 64, "little", 8):
            raise SystemExit(f"bad index typing for {r['sample_path']}")
        if r["series_id"] not in TRACK_SETS.values():
            raise SystemExit(f"unknown series {r['series_id']}")
        if r["z_folder"] not in KEEP_Z:
            raise SystemExit(f"index row outside kept metallicities: {r['sample_path']}")
    # files on disk must match index exactly
    on_disk = {str(p.relative_to(data_root)) for sid in TRACK_SETS.values()
               for p in (Path(args.samples_dir) / sid).glob("*")}
    if on_disk != {r["sample_path"] for r in rows}:
        raise SystemExit("sample files on disk differ from the index")

    checked = set()
    stub_members = []
    folders = {s: set() for s in TRACK_SETS}
    for name, typ, body in iter_tar(args.archive):
        fm = FOLDER_RE.match(name)
        if fm:
            folders[fm.group(1)].add(fm.group(2))
        m = MEMBER_RE.match(name)
        if not m or typ not in (b"0", b"\0"):
            continue
        track_set, folder, mass_tag = m.groups()
        if folder not in KEEP_Z:
            if name in by_member:
                raise SystemExit(f"index contains unselected member {name}")
            continue
        lines = body.decode("ascii").split("\n")
        data = [ln for ln in lines if ln.strip() and ln.lstrip()[0] != "#"]
        hdr = [ln for ln in lines if ln.startswith("#")]
        i = next(k for k, ln in enumerate(hdr) if "initial_mass" in ln and "N_col" in ln)
        h = hdr[i + 1][1:].split()
        mass, n_pts, n_col = float(h[0]), int(h[1]), int(h[3])
        vals = []
        for ln in data:
            toks = NUM_RE.findall(ln)
            if len(toks) != n_col or len(ln.split()) != n_col:
                raise SystemExit(f"{name}: token count mismatch")
            vals.extend(v_token(t) for t in toks)
        if len(data) != n_pts:
            raise SystemExit(f"{name}: row count {len(data)} != N_pts {n_pts}")
        if n_pts * n_col < MIN_TRACK_VALUES:
            if name in by_member:
                raise SystemExit(f"stub track {name} must not be emitted")
            stub_members.append(name)
            continue
        r = by_member.get(name)
        if r is None:
            raise SystemExit(f"selected track missing from index: {name}")
        if any(not math.isfinite(v) for v in vals):
            raise SystemExit(f"{name}: non-finite value")
        raw = (data_root / r["sample_path"]).read_bytes()
        expect = b"".join(struct.pack("<d", v) for v in vals)
        if raw != expect:
            raise SystemExit(f"{name}: sample bytes differ from re-derived values")
        if (r["value_count"], r["sample_size_bytes"], r["n_pts"], r["n_col"], r["initial_mass"]) != (
                len(vals), len(raw), n_pts, n_col, mass):
            raise SystemExit(f"{name}: index metadata mismatch")
        if r["series_id"] != TRACK_SETS[track_set] or r["z_folder"] != folder:
            raise SystemExit(f"{name}: wrong series/folder in index")
        stored = struct.unpack(f"<{len(vals)}d", raw)
        if min(stored) == max(stored):
            raise SystemExit(f"{name}: constant sample")
        if (min(stored), max(stored)) != (r["min"], r["max"]):
            raise SystemExit(f"{name}: index min/max mismatch")
        z = sum(1 for v in stored if v == 0.0) / len(stored)
        s = sum(1 for v in stored if v == SENTINEL) / len(stored)
        if abs(z - r["zero_fraction"]) > 1e-5 or abs(s - r["sentinel_minus99_fraction"]) > 1e-5:
            raise SystemExit(f"{name}: zero/sentinel fraction mismatch")
        if z + s > 0.9:
            raise SystemExit(f"{name}: sample dominated by zeros/sentinels ({z + s:.3f})")
        checked.add(name)
    if checked != set(by_member):
        raise SystemExit(f"index members not found in archive: {sorted(set(by_member) - checked)[:5]}")
    for ts in TRACK_SETS:
        if folders[ts] != set(ALL_Z):
            raise SystemExit(f"{ts}: archive folder set differs from pinned list")

    # degenerate-series checks: distinct content across samples
    for sid in TRACK_SETS.values():
        sr = [r for r in rows if r["series_id"] == sid]
        if len(sr) < 20:
            raise SystemExit(f"{sid}: only {len(sr)} samples")
        if len({r["sha256"] for r in sr}) != len(sr):
            raise SystemExit(f"{sid}: duplicate sample payloads")
        if len({r["initial_mass"] for r in sr}) < 10 or len({r["z_folder"] for r in sr}) != len(KEEP_Z):
            raise SystemExit(f"{sid}: degenerate mass/metallicity coverage")

    stats = json.loads(Path(args.stats).read_text(encoding="utf-8"))
    if sorted(stats["skipped_tracks"][i]["member"] for i in range(len(stats["skipped_tracks"]))) != sorted(stub_members):
        raise SystemExit("stats skipped-track list differs from re-derived stub list")
    manifest = tomllib.loads(Path(args.manifest).read_text(encoding="utf-8"))
    for ser in manifest["series"]:
        sr = [r for r in rows if r["series_id"] == ser["id"]]
        cnt, size = len(sr), sum(r["sample_size_bytes"] for r in sr)
        if (ser["sample_count"], ser["total_size_bytes"]) != (cnt, size):
            msg = (f"manifest mismatch for {ser['id']}: manifest=({ser['sample_count']}, "
                   f"{ser['total_size_bytes']}) realized=({cnt}, {size})")
            if args.allow_manifest_mismatch:
                print("WARN " + msg)
            else:
                raise SystemExit(msg)
    total = sum(r["sample_size_bytes"] for r in rows)
    if total > MAX_PRIMARY_BYTES:
        raise SystemExit("primary output exceeds 1 GB")
    print(f"verify ok samples={len(rows)} bytes={total} stub_tracks_skipped={len(stub_members)}")
    return 0


# ------------------------------------------------------------------ selftest

def selftest(_args: argparse.Namespace) -> int:
    import io
    import tempfile
    cols = ["star_age", "star_mass", "log_L"] + [f"c{i}" for i in range(4, 49)]
    def track(n_pts: int, mass: float) -> str:
        out = ["# MIST version number  = 1.1     ", "# MESA revision number =    24081",
               "# " + "-" * 20, "#  Yinit        Zinit   [Fe/H]   [a/Fe]  v/vcrit",
               "# 0.9983  1.72100E-03    -0.91     0.00     0.00", "# " + "-" * 20,
               "#     initial_mass   N_pts   N_EEP   N_col   phase        type",
               f"# {mass:.10E}    {n_pts:4d}       2      48      NO    low-mass",
               "# EEPs:        1     2", "# " + "-" * 20,
               "#" + "".join(f"{i:32d}" for i in range(1, 49)),
               "#" + "".join(f"{c:>32s}" for c in cols)]
        for r in range(n_pts):
            row = []
            for c in range(48):
                if c == 5:
                    row.append("0.0000000000000000E+000")
                elif c == 6:
                    row.append("-9.9000000000000000E+001")
                elif c == 7:
                    row.append("1.2345678901234567-100")  # Fortran missing-E quirk
                else:
                    row.append(repr(mass * (r + 1) * 1.000000123456789 ** c * 10.0 ** (c - 20)).upper())
            out.append("".join(f"{t:>32s}" for t in row))
        return "\n".join(out) + "\n"
    with tempfile.TemporaryDirectory(dir="/tmp") as tmp:
        tmp = Path(tmp)
        arc = tmp / "Standard.tar.gz"
        with tarfile.open(arc, "w:gz", format=tarfile.PAX_FORMAT) as tf:
            def add(name, data=None):
                ti = tarfile.TarInfo(name)
                if data is None:
                    ti.type = tarfile.DIRTYPE
                    tf.addfile(ti)
                else:
                    b = data.encode()
                    ti.size = len(b)
                    tf.addfile(ti, io.BytesIO(b))
            add("Standard")
            for ts in TRACK_SETS:
                for z in ALL_Z:
                    add(f"Standard/{ts}/folder_{z}")
                    add(f"Standard/{ts}/folder_{z}/eeps")
                add(f"Standard/{ts}/format_x.dat", "fmt\n")
                for z in ALL_Z:
                    for k in range(2):
                        mass = 0.5 + k + int(z[1:]) * 1e-4
                        add(f"Standard/{ts}/folder_{z}/eeps/{int(mass * 1e4):08d}_history.data.eep",
                            track(30 + k, mass))
                    add(f"Standard/{ts}/folder_{z}/eeps/00003000_history.data.eep", track(1, 0.3))
        ns = argparse.Namespace(archive=str(arc), data_root=str(tmp), samples_dir=str(tmp / "samples" / DATASET_ID),
                                index=str(tmp / "index.jsonl"), stats=str(tmp / "stats.json"))
        build(ns)
        rows = [json.loads(l) for l in open(ns.index)]
        assert len(rows) == 2 * 2 * len(KEEP_Z), len(rows)
        r0 = rows[0]
        raw = (tmp / r0["sample_path"]).read_bytes()
        v = struct.unpack(f"<{len(raw) // 8}d", raw)
        assert v[5] == 0.0 and v[6] == -99.0 and v[7] == 1.2345678901234567e-100, v[:8]
        assert len(v) == r0["n_pts"] * 48
        man = tmp / "manifest.toml"
        lines = []
        for sid in TRACK_SETS.values():
            sr = [r for r in rows if r["series_id"] == sid]
            lines += ["[[series]]", f'id = "{sid}"', f"sample_count = {len(sr)}",
                      f"total_size_bytes = {sum(r['sample_size_bytes'] for r in sr)}"]
        man.write_text("\n".join(lines) + "\n")
        verify(argparse.Namespace(archive=str(arc), data_root=str(tmp), samples_dir=ns.samples_dir,
                                  index=ns.index, stats=ns.stats, manifest=str(man),
                                  allow_manifest_mismatch=False))
        # tamper detection
        p = tmp / rows[3]["sample_path"]
        b = bytearray(p.read_bytes()); b[100] ^= 1; p.write_bytes(bytes(b))
        try:
            verify(argparse.Namespace(archive=str(arc), data_root=str(tmp), samples_dir=ns.samples_dir,
                                      index=ns.index, stats=ns.stats, manifest=str(man),
                                      allow_manifest_mismatch=False))
        except SystemExit as exc:
            print(f"tamper detected as expected: {exc}")
        else:
            raise AssertionError("tampered sample passed verify")
    print("selftest ok")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    for cmd in ("build", "verify"):
        p = sub.add_parser(cmd)
        p.add_argument("--archive", required=True)
        p.add_argument("--data-root", required=True)
        p.add_argument("--samples-dir", required=True)
        p.add_argument("--index", required=True)
        p.add_argument("--stats", required=True)
        if cmd == "verify":
            p.add_argument("--manifest", required=True)
            p.add_argument("--allow-manifest-mismatch", action="store_true")
    sub.add_parser("selftest")
    args = ap.parse_args()
    return {"build": build, "verify": verify, "selftest": selftest}[args.cmd](args)


if __name__ == "__main__":
    sys.exit(main())
