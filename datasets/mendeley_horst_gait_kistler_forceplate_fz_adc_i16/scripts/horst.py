#!/usr/bin/env python3
"""Validate, build, and verify the Horst et al. (Mendeley svx74xcrjr v3) Fz ADC-code recipe.

Network I/O lives in download.sh (curl). This script only parses local files.
"""
from __future__ import annotations

from array import array
import argparse
from collections import Counter
import hashlib
import json
import os
from pathlib import Path
import re
import struct
import sys
import zipfile
import zlib

sys.path.insert(0, str(Path(__file__).resolve().parent))
import c3d  # noqa: E402

DATASET_ID = "mendeley_horst_gait_kistler_forceplate_fz_adc_i16"
SERIES_ID = "gait_trial_forceplate_fz_adc_i16"

# Mendeley whole-dataset zip svx74xcrjr-3.zip (S3 object pinned by size/ETag)
OUTER_SIZE = 717_134_623
OUTER_ETAG = "11ab4118f2a539ad8932ffe853cb3007-137"
CD_OFFSET = 717_134_262
CD_TAIL_SIZE = OUTER_SIZE - CD_OFFSET  # central directory (339) + EOCD (22)
OUTER_MEMBERS = {
    # name: (crc32, compressed, uncompressed, local_header_offset)
    "Gait_rawdata_c3d.zip": (0x5E0CBF65, 339_154_348, 339_700_887, 0),
    "Gait_rawdata_f_1_tsv.zip": (0x516471ED, 61_397_858, 61_578_184, 339_154_414),
    "Gait_subject_info.csv": (0x751A5549, 532, 1_226, 400_552_342),
    "Gait_rawdata_tsv.zip": (0xA2DCBC28, 253_753_467, 253_833_995, 400_552_941),
    "Gait_rawdata_f_2_tsv.zip": (0x952C7B76, 62_827_718, 62_901_362, 654_306_474),
}
MEMBER_NAME = "Gait_rawdata_c3d.zip"
MEMBER_CRC, MEMBER_CSIZE, MEMBER_USIZE, _ = OUTER_MEMBERS[MEMBER_NAME]
PREFIX_SIZE = 339_154_414  # local header (50) + deflate data + data descriptor (16)
PREFIX_NAME = "svx74xcrjr-3_bytes_0-339154413.bin"
TAIL_NAME = "svx74xcrjr-3_central_directory.bin"
API_NAME = "dataset_svx74xcrjr_v3.json"
INNER_NAME = "Gait_rawdata_c3d.zip"

EXPECTED_SUBJECTS = 57
NAME_RE = re.compile(r"^S(?P<subject>\d{2})_(?P<trial>\d{4})_(?P<kind>Gait|Static)\.c3d$")

# Acquisition invariants pinned from probes of S01/S02 and enforced on every file.
ANALOG_RATE = 1000.0
POINT_RATE = 250.0
ANALOG_USED = 16
SAMPLES_PER_FRAME = 4
PINNED_SCALE_F32 = (
    -131.35426330566406, -132.3626708984375, -129.4665985107422, -129.73533630371094,
    -1026.694091796875, -1020.4081420898438, -1023.5414428710938, -1026.694091796875,
    -132.6611785888672, -131.9609375, -130.0897674560547, -129.718505859375,
    -1028.806640625, -1017.2940063476562, -1030.9278564453125, -1031.9918212890625,
)
# Kistler type-3 plate channel order: Fx12, Fx34, Fy14, Fy23, Fz1, Fz2, Fz3, Fz4
FZ_POSITIONS = (4, 5, 6, 7)
CODES_PER_VOLT = 32768.0 / 10.0  # 16-bit ADC over +-10 V
MAX_DROP_FRACTION = 0.02
MIN_RETAINED = 800  # v3 realizes 824 exact-lattice gait trials (S01-S41)


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for block in iter(lambda: fh.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


# --------------------------------------------------------------------------- download validation
def parse_central_directory(tail: bytes) -> dict[str, tuple[int, int, int, int]]:
    if len(tail) != CD_TAIL_SIZE:
        raise SystemExit(f"central directory tail has {len(tail)} bytes, expected {CD_TAIL_SIZE}")
    eocd = tail[-22:]
    sig, _d, _cd, _nd, n, cd_size, cd_off, clen = struct.unpack("<IHHHHIIH", eocd)
    if sig != 0x06054B50 or clen != 0 or cd_off != CD_OFFSET or cd_size != CD_TAIL_SIZE - 22:
        raise SystemExit("outer EOCD does not match pinned layout")
    out = {}
    p = 0
    for _ in range(n):
        s = struct.unpack("<IHHHHHHIIIHHHHHII", tail[p:p + 46])
        if s[0] != 0x02014B50:
            raise SystemExit("bad central directory signature")
        name = tail[p + 46:p + 46 + s[10]].decode("utf-8")
        out[name] = (s[7], s[8], s[9], s[16])
        p += 46 + s[10] + s[11] + s[12]
    if out != OUTER_MEMBERS:
        raise SystemExit(f"outer central directory changed: {out}")
    return out


def check_prefix(path: Path) -> None:
    if path.stat().st_size != PREFIX_SIZE:
        raise SystemExit(f"{path.name}: size {path.stat().st_size} != {PREFIX_SIZE}")
    with path.open("rb") as fh:
        head = fh.read(30)
        sig, _ver, flag, method, _t, _d, _crc, _cs, _us, nlen, xlen = struct.unpack("<IHHHHHIIIHH", head)
        name = fh.read(nlen).decode("utf-8")
        if sig != 0x04034B50 or name != MEMBER_NAME or method != 8 or xlen != 0:
            raise SystemExit("outer local header does not match pinned member")
        data_start = 30 + nlen + xlen
        if data_start + MEMBER_CSIZE + 16 != PREFIX_SIZE or not flag & 0x8:
            raise SystemExit("outer member layout changed")
        fh.seek(data_start + MEMBER_CSIZE)
        dd = struct.unpack("<IIII", fh.read(16))
        if dd != (0x08074B50, MEMBER_CRC, MEMBER_CSIZE, MEMBER_USIZE):
            raise SystemExit(f"outer data descriptor mismatch: {dd}")


def inflate_member(prefix: Path, out_path: Path | None) -> None:
    """Stream-inflate the outer member, check CRC32/size; optionally write it."""
    crc = 0
    total = 0
    d = zlib.decompressobj(-15)
    tmp = None
    if out_path is not None:
        out_path.parent.mkdir(parents=True, exist_ok=True)
        tmp = (out_path.with_name(out_path.name + ".part")).open("wb")
    with prefix.open("rb") as fh:
        fh.seek(30 + len(MEMBER_NAME))
        remaining = MEMBER_CSIZE
        while remaining:
            block = fh.read(min(1 << 22, remaining))
            if not block:
                raise SystemExit("truncated outer member")
            remaining -= len(block)
            chunk = d.decompress(block)
            crc = zlib.crc32(chunk, crc)
            total += len(chunk)
            if tmp:
                tmp.write(chunk)
        chunk = d.flush()
        crc = zlib.crc32(chunk, crc)
        total += len(chunk)
        if tmp:
            tmp.write(chunk)
    if tmp:
        tmp.close()
    if not d.eof or crc != MEMBER_CRC or total != MEMBER_USIZE:
        if tmp:
            out_path.with_name(out_path.name + ".part").unlink(missing_ok=True)
        raise SystemExit(f"inflated member crc={crc:08x} size={total} does not match pinned")
    if tmp:
        os.replace(out_path.with_name(out_path.name + ".part"), out_path)


def validate_api(path: Path) -> dict:
    meta = json.loads(path.read_text(encoding="utf-8"))
    lic = meta.get("data_licence") or {}
    if meta.get("id") != "svx74xcrjr" or int(meta.get("version", 0)) != 3:
        raise SystemExit("Mendeley API identity changed")
    if (meta.get("doi") or {}).get("id") != "10.17632/svx74xcrjr.3":
        raise SystemExit("Mendeley DOI changed")
    if lic.get("short_name") != "CC BY 4.0" or "creativecommons.org/licenses/by/4.0" not in str(lic.get("url")):
        raise SystemExit(f"license no longer CC BY 4.0: {lic}")
    if "overground walking" not in str(meta.get("name", "")).lower():
        raise SystemExit("dataset title changed")
    return meta


def cmd_validate_download(args: argparse.Namespace) -> None:
    dl = args.download_dir
    meta = validate_api(dl / API_NAME)
    parse_central_directory((dl / TAIL_NAME).read_bytes())
    try:
        check_prefix(dl / PREFIX_NAME)
        inflate_member(dl / PREFIX_NAME, None)
    except SystemExit as exc:
        print(f"member prefix invalid: {exc}", file=sys.stderr)
        sys.exit(3)  # download.sh deletes the prefix on this code only
    record = {
        "dataset_id": DATASET_ID, "mendeley_id": meta["id"], "version": meta["version"],
        "doi": meta["doi"]["id"], "license": meta["data_licence"]["short_name"],
        "outer_size": OUTER_SIZE, "outer_etag": OUTER_ETAG,
        "member": MEMBER_NAME, "member_crc32": f"{MEMBER_CRC:08x}",
        "member_compressed": MEMBER_CSIZE, "member_uncompressed": MEMBER_USIZE,
        "prefix_sha256": sha256_file(dl / PREFIX_NAME),
    }
    (dl / "download_validated.json").write_text(json.dumps(record, indent=2, sort_keys=True) + "\n")
    print(json.dumps(record, indent=2, sort_keys=True))


# --------------------------------------------------------------------------- trial decoding
def check_invariants(info: dict) -> tuple[list[int] | None, str]:
    """Return (0-based Fz analog channel indices in plate/corner order, '') or (None, reason)."""
    P = info["params"]
    try:
        if info["processor"] != 84:
            return None, "processor"
        if info["samples_per_frame"] != SAMPLES_PER_FRAME or info["analog_used"] != ANALOG_USED:
            return None, "analog_geometry"
        if float(c3d.p_scalar(P, "ANALOG", "RATE")) != ANALOG_RATE:
            return None, "analog_rate"
        if float(c3d.p_scalar(P, "POINT", "RATE")) != POINT_RATE or info["point_rate"] != POINT_RATE:
            return None, "point_rate"
        if float(c3d.p_scalar(P, "ANALOG", "GEN_SCALE")) != 1.0:
            return None, "gen_scale"
        offsets = c3d.p_list(P, "ANALOG", "OFFSET")
        if len(offsets) != ANALOG_USED or any(o != 0 for o in offsets):
            return None, "analog_offset_nonzero"
        if tuple(c3d.p_list(P, "ANALOG", "SCALE")) != PINNED_SCALE_F32:
            return None, "analog_scale"
        if int(c3d.p_scalar(P, "FORCE_PLATFORM", "USED")) != 2:
            return None, "plate_count"
        if c3d.p_list(P, "FORCE_PLATFORM", "TYPE") != [3, 3]:
            return None, "plate_type"
        entry = P[("FORCE_PLATFORM", "CHANNEL")]
        if entry["dims"] != [8, 2]:
            return None, "plate_channel_dims"
        chan = list(entry["value"])  # column-major: plate 1 = chan[0:8], plate 2 = chan[8:16]
        fz = [chan[plate * 8 + pos] - 1 for plate in (0, 1) for pos in FZ_POSITIONS]
        if fz != [4, 5, 6, 7, 12, 13, 14, 15]:
            return None, "plate_channel_map"
        labels = c3d.p_list(P, "ANALOG", "LABELS")
        units = c3d.p_list(P, "ANALOG", "UNITS")
        if [labels[i] for i in fz] != [f"Channel_{i + 1:02d}" for i in fz] or any(units[i] != "N" for i in fz):
            return None, "labels_units"
    except (c3d.C3DError, KeyError, ValueError, TypeError):
        return None, "missing_parameter"
    return fz, ""


def fz_codes(raw: bytes, info: dict, fz: list[int]) -> tuple[array | None, str, dict]:
    """Channel-major int16 ADC codes; exact lattice required on every value."""
    chans = c3d.analog_channels(raw, info, fz)
    out = array("h")
    off_lattice = 0
    for a in chans:
        for v in a:
            c = v * CODES_PER_VOLT  # v is a float32 widened to float64: exact product
            r = round(c)
            if c != r:
                off_lattice += 1
                continue
            if r < -32768 or r > 32767:
                return None, "int16_range", {}
            out.append(r)
    if off_lattice:
        fracs = baseline_offset_fractions(chans)
        if fracs is not None:
            # Same 10/32768 V step, but each channel shifted by a constant
            # non-integer (tenth-of-a-code) baseline: the true integer ADC code
            # is not recoverable, so the trial is excluded (not quantized).
            return None, "baseline_offset_export", {"off_lattice": off_lattice, "channel_offset_fraction": fracs}
        return None, "off_lattice", {"off_lattice": off_lattice}
    return out, "", {}


def baseline_offset_fractions(chans) -> list[float] | None:
    """If every channel is k + f_c (integer k, constant per-channel f_c, |dev| < 1e-3
    code) return the f_c rounded to 1e-4, else None."""
    fracs = []
    for a in chans:
        if not len(a):
            return None
        x0 = a[0] * CODES_PER_VOLT
        f = x0 - round(x0)
        for v in a:
            y = v * CODES_PER_VOLT - f
            if abs(y - round(y)) >= 1e-3:
                return None
        fracs.append(round(f, 4))
    return fracs


# --------------------------------------------------------------------------- build
def data_relative(path: Path, root: Path) -> str:
    return str(path.resolve().relative_to(root.resolve()))


def ensure_inner(args: argparse.Namespace) -> Path:
    inner = args.extracted_dir / INNER_NAME
    if inner.is_file() and inner.stat().st_size == MEMBER_USIZE:
        crc = 0
        with inner.open("rb") as fh:
            for block in iter(lambda: fh.read(1 << 22), b""):
                crc = zlib.crc32(block, crc)
        if crc == MEMBER_CRC:
            return inner
    prefix = args.download_dir / PREFIX_NAME
    check_prefix(prefix)
    inflate_member(prefix, inner)
    return inner


def inventory(zf: zipfile.ZipFile) -> tuple[list[zipfile.ZipInfo], Counter]:
    kinds = Counter()
    gait = []
    subjects = set()
    for zi in zf.infolist():
        m = NAME_RE.match(zi.filename)
        if not m:
            raise SystemExit(f"unexpected inner member {zi.filename!r}")
        kinds[m["kind"]] += 1
        subjects.add(m["subject"])
        if m["kind"] == "Gait":
            gait.append(zi)
    if len(subjects) != EXPECTED_SUBJECTS:
        raise SystemExit(f"inner zip covers {len(subjects)} subjects, expected {EXPECTED_SUBJECTS}")
    gait.sort(key=lambda z: z.filename)
    return gait, kinds


def cmd_build(args: argparse.Namespace) -> None:
    root = args.data_root
    inner = ensure_inner(args)
    series_dir = args.samples_dir / SERIES_ID
    if args.samples_dir.exists():
        for p in sorted(args.samples_dir.rglob("*.bin")):
            p.unlink()
    series_dir.mkdir(parents=True, exist_ok=True)
    args.index.parent.mkdir(parents=True, exist_ok=True)
    args.stats.parent.mkdir(parents=True, exist_ok=True)

    drops: Counter = Counter()
    dropped: list[dict] = []
    rows = []
    seen: dict[str, str] = {}
    hist = Counter()
    low_peak = 0
    with zipfile.ZipFile(inner) as zf:
        gait, kinds = inventory(zf)
        for zi in gait:
            raw = zf.read(zi)  # zipfile checks CRC32
            m = NAME_RE.match(zi.filename)
            try:
                info = c3d.parse(raw)
            except c3d.C3DError as exc:
                drops["c3d_parse"] += 1
                dropped.append({"member": zi.filename, "reason": "c3d_parse", "detail": str(exc)})
                continue
            fz, reason = check_invariants(info)
            if fz is None:
                drops[reason] += 1
                dropped.append({"member": zi.filename, "reason": reason})
                continue
            codes, reason, detail = fz_codes(raw, info, fz)
            if codes is None:
                drops[reason] += 1
                dropped.append({"member": zi.filename, "reason": reason, **detail})
                continue
            if min(codes) == max(codes):
                drops["constant"] += 1
                dropped.append({"member": zi.filename, "reason": "constant"})
                continue
            if sys.byteorder != "little":
                codes.byteswap()
            payload = codes.tobytes()
            if sys.byteorder != "little":
                codes.byteswap()
            digest = hashlib.sha256(payload).hexdigest()
            if digest in seen:
                drops["exact_duplicate"] += 1
                dropped.append({"member": zi.filename, "reason": "exact_duplicate", "of": seen[digest]})
                continue
            seen[digest] = zi.filename
            out = series_dir / (zi.filename[:-4] + ".bin")
            out.write_bytes(payload)
            n_per = info["frames"] * SAMPLES_PER_FRAME
            lo, hi = min(codes), max(codes)
            if hi < 200:
                low_peak += 1
            hist.update(codes)
            rows.append({
                "dataset_id": DATASET_ID, "series_id": SERIES_ID,
                "sample_path": data_relative(out, root),
                "numeric_kind": "int", "bit_width": 16, "endianness": "little",
                "element_size_bytes": 2, "sample_size_bytes": len(payload),
                "value_count": len(codes),
                "shape": [8, n_per], "axes": ["fz_channel", "analog_sample_1khz"],
                "channel_order": ["plate1_fz1", "plate1_fz2", "plate1_fz3", "plate1_fz4",
                                  "plate2_fz1", "plate2_fz2", "plate2_fz3", "plate2_fz4"],
                "c3d_analog_channels_1based": [c + 1 for c in fz],
                "subject": f"S{m['subject']}", "trial": int(m["trial"]),
                "source_member": f"{MEMBER_NAME}/{zi.filename}",
                "source_crc32": f"{zi.CRC:08x}", "point_frames": info["frames"],
                "first_frame": info["first_frame"], "analog_rate_hz": ANALOG_RATE,
                "volts_per_code": 10.0 / 32768.0,
                "newtons_per_volt": [PINNED_SCALE_F32[c] for c in fz],
                "min": lo, "max": hi, "sha256": digest,
            })
    attempted = len(gait)
    # baseline_offset_export trials are a characterized, whole-session export
    # variant (S42-S57 in v3), excluded by policy; every other failure counts
    # toward the 2% non-conformance limit.
    total_drop = sum(drops.values()) - drops["exact_duplicate"] - drops["baseline_offset_export"]
    offset_subjects = sorted({d["member"][:3] for d in dropped if d["reason"] == "baseline_offset_export"})
    with args.index.open("w", encoding="utf-8") as fh:
        for row in rows:
            fh.write(json.dumps(row, sort_keys=True) + "\n")
    values = sum(r["value_count"] for r in rows)
    stats = {
        "dataset_id": DATASET_ID, "series_id": SERIES_ID,
        "inner_members": dict(kinds), "gait_trials_attempted": attempted,
        "excluded_static_trials": kinds.get("Static", 0),
        "retained_trials": len(rows), "dropped": dict(drops), "dropped_trials": dropped,
        "subjects_retained": len({r["subject"] for r in rows}),
        "values": values, "bytes": values * 2,
        "code_min": min(hist) if hist else None, "code_max": max(hist) if hist else None,
        "distinct_codes": len(hist), "trials_with_peak_below_200_codes": low_peak,
        "fraction_abs_code_le_8": (sum(c for k, c in hist.items() if abs(k) <= 8) / values) if values else None,
        "lattice_rule": "every Fz value v satisfies v*32768/10 == round(v*32768/10) exactly in float64",
        "baseline_offset_export_subjects": offset_subjects,
        "baseline_offset_export_rule": "off-lattice trial whose every Fz channel is k + f_c with integer k and a constant per-channel fraction f_c (|dev| < 1e-3 code): excluded, true ADC code not recoverable",
        "subjects_retained_list": sorted({r["subject"] for r in rows}),
    }
    args.stats.write_text(json.dumps(stats, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(json.dumps({k: v for k, v in stats.items() if k != "dropped_trials"}, indent=2, sort_keys=True))
    for d in dropped:
        if d["reason"] != "baseline_offset_export":
            print("dropped", json.dumps(d, sort_keys=True))
    if offset_subjects:
        print(f"excluded {drops['baseline_offset_export']} baseline_offset_export trials from subjects {offset_subjects}")
    if len(rows) < MIN_RETAINED:
        raise SystemExit(f"only {len(rows)} trials retained (< {MIN_RETAINED})")
    if total_drop > MAX_DROP_FRACTION * attempted:
        raise SystemExit(f"{total_drop} of {attempted} gait trials non-conforming (> {MAX_DROP_FRACTION:.0%}); stopping")
    if not rows:
        raise SystemExit("no trials retained")


# --------------------------------------------------------------------------- verify
def independent_codes(raw: bytes) -> tuple[list[int], int]:
    """Re-derive Fz codes with struct reads straight from the C3D geometry."""
    pstart = (raw[0] - 1) * 512
    if raw[pstart + 3] != 84:
        raise SystemExit("processor byte is not Intel")
    npt, apf, first, last = struct.unpack_from("<4H", raw, 2)
    if struct.unpack_from("<f", raw, 12)[0] >= 0:
        raise SystemExit("not float storage")
    dstart, spf = struct.unpack_from("<2H", raw, 16)
    used = apf // spf
    frames = last - first + 1
    fb = npt * 16 + apf * 4
    base = (dstart - 1) * 512
    fz = [4, 5, 6, 7, 12, 13, 14, 15]
    out: list[int] = []
    for ch in fz:
        for f in range(frames):
            a0 = base + f * fb + npt * 16
            for s in range(spf):
                v = struct.unpack_from("<f", raw, a0 + (s * used + ch) * 4)[0]
                c = v * 32768.0 / 10.0
                if c != int(c) or abs(c - round(c)) >= 1e-3:
                    raise SystemExit(f"off-lattice value {v!r}")
                out.append(int(c))
    return out, frames


def independent_fractions(raw: bytes) -> list[float] | None:
    """Struct-based check that each Fz channel is integer + constant fraction."""
    pstart = (raw[0] - 1) * 512
    npt, apf, first, last = struct.unpack_from("<4H", raw, 2)
    dstart, spf = struct.unpack_from("<2H", raw, 16)
    used = apf // spf
    fb = npt * 16 + apf * 4
    base = (dstart - 1) * 512
    out = []
    for ch in (4, 5, 6, 7, 12, 13, 14, 15):
        f = None
        for fr in range(last - first + 1):
            a0 = base + fr * fb + npt * 16
            for s in range(spf):
                c = struct.unpack_from("<f", raw, a0 + (s * used + ch) * 4)[0] * 32768.0 / 10.0
                if f is None:
                    f = c - round(c)
                if abs((c - f) - round(c - f)) >= 1e-3:
                    return None
        out.append(round(f, 4))
    return out


def cmd_verify(args: argparse.Namespace) -> None:
    import tomllib
    root = args.data_root
    manifest = tomllib.loads((args.recipe_dir / "manifest.toml").read_text(encoding="utf-8"))
    series = [s for s in manifest["series"] if s["id"] == SERIES_ID][0]
    rows = [json.loads(line) for line in args.index.read_text(encoding="utf-8").splitlines() if line.strip()]
    stats = json.loads(args.stats.read_text(encoding="utf-8"))
    if len(rows) != series["sample_count"]:
        raise SystemExit(f"index has {len(rows)} rows, manifest sample_count {series['sample_count']}")
    total = sum(r["sample_size_bytes"] for r in rows)
    if total != series["total_size_bytes"]:
        raise SystemExit(f"index bytes {total} != manifest total_size_bytes {series['total_size_bytes']}")
    inner = args.extracted_dir / INNER_NAME
    if not inner.is_file():
        inflate_member(args.download_dir / PREFIX_NAME, inner)
    crc = 0
    with inner.open("rb") as fh:
        for block in iter(lambda: fh.read(1 << 22), b""):
            crc = zlib.crc32(block, crc)
    if crc != MEMBER_CRC:
        raise SystemExit("extracted inner zip CRC mismatch")
    files_on_disk = sorted(str(p.resolve().relative_to(root.resolve())) for p in (args.samples_dir / SERIES_ID).glob("*.bin"))
    if files_on_disk != sorted(r["sample_path"] for r in rows):
        raise SystemExit("sample directory and index disagree")
    hist = Counter()
    digests = set()
    with zipfile.ZipFile(inner) as zf:
        gait = sorted(z.filename for z in zf.infolist() if z.filename.endswith("_Gait.c3d"))
        dropped = {d["member"] for d in stats["dropped_trials"]}
        expected = [g for g in gait if g not in dropped]
        if [r["source_member"].split("/", 1)[1] for r in rows] != expected:
            raise SystemExit("retained trial list != all gait trials minus logged drops")
        if any(r["source_member"].endswith("_Static.c3d") for r in rows):
            raise SystemExit("static trial retained")
        # Independently confirm every excluded trial really is off the exact lattice,
        # and that baseline_offset_export ones show the constant-fraction pattern.
        reasons = Counter(d["reason"] for d in stats["dropped_trials"])
        other = sum(c for k, c in reasons.items() if k not in ("exact_duplicate", "baseline_offset_export"))
        if other > MAX_DROP_FRACTION * len(gait):
            raise SystemExit(f"{other} non-characterized drops exceed {MAX_DROP_FRACTION:.0%}")
        for d in stats["dropped_trials"]:
            if d["reason"] not in ("baseline_offset_export", "off_lattice"):
                continue
            raw = zf.read(d["member"])
            try:
                independent_codes(raw)
            except SystemExit:
                pass
            else:
                raise SystemExit(f"{d['member']}: logged as {d['reason']} but is on the exact lattice")
            if d["reason"] == "baseline_offset_export":
                fr = independent_fractions(raw)
                if fr is None or all(f == 0 for f in fr):
                    raise SystemExit(f"{d['member']}: baseline_offset_export pattern not confirmed")
        if len(rows) < MIN_RETAINED:
            raise SystemExit(f"only {len(rows)} trials retained")
        for r in rows:
            member = r["source_member"].split("/", 1)[1]
            raw = zf.read(member)
            P = c3d.parse(raw)["params"]
            if tuple(c3d.p_list(P, "ANALOG", "SCALE")) != PINNED_SCALE_F32 or any(o != 0 for o in c3d.p_list(P, "ANALOG", "OFFSET")):
                raise SystemExit(f"{member}: scale/offset drift")
            if c3d.p_list(P, "FORCE_PLATFORM", "TYPE") != [3, 3] or list(P[("FORCE_PLATFORM", "CHANNEL")]["value"]) != list(range(1, 17)):
                raise SystemExit(f"{member}: force-plate schema drift")
            if float(c3d.p_scalar(P, "ANALOG", "RATE")) != ANALOG_RATE:
                raise SystemExit(f"{member}: analog rate drift")
            codes, frames = independent_codes(raw)
            if any(c < -32768 or c > 32767 for c in codes):
                raise SystemExit(f"{member}: code outside int16")
            expect = struct.pack(f"<{len(codes)}h", *codes)
            got = (root / r["sample_path"]).read_bytes()
            if got != expect:
                raise SystemExit(f"{member}: sample bytes differ from re-derivation")
            if r["value_count"] != len(codes) or r["shape"] != [8, frames * 4] or r["sample_size_bytes"] != len(got):
                raise SystemExit(f"{member}: index geometry mismatch")
            if r["min"] != min(codes) or r["max"] != max(codes) or min(codes) == max(codes):
                raise SystemExit(f"{member}: min/max mismatch or constant sample")
            d = hashlib.sha256(got).hexdigest()
            if d != r["sha256"] or d in digests:
                raise SystemExit(f"{member}: digest mismatch or duplicate")
            digests.add(d)
            hist.update(codes)
    if len(hist) < 256:
        raise SystemExit(f"series degenerate: only {len(hist)} distinct codes")
    top_share = hist.most_common(1)[0][1] / sum(hist.values())
    if top_share >= 0.5:
        raise SystemExit(f"series degenerate: one code holds {top_share:.1%}")
    print(json.dumps({"verified_samples": len(rows), "bytes": total, "distinct_codes": len(hist),
                      "code_min": min(hist), "code_max": max(hist), "top_code_share": round(top_share, 4),
                      "subjects": len({r['subject'] for r in rows})}, sort_keys=True))
    print("verify OK")


def main() -> None:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name in ("validate-download", "build", "verify"):
        p = sub.add_parser(name)
        p.add_argument("--data-root", type=Path, required=True)
        p.add_argument("--download-dir", type=Path, required=True)
        if name != "validate-download":
            p.add_argument("--extracted-dir", type=Path, required=True)
            p.add_argument("--samples-dir", type=Path, required=True)
            p.add_argument("--index", type=Path, required=True)
            p.add_argument("--stats", type=Path, required=True)
        if name == "verify":
            p.add_argument("--recipe-dir", type=Path, required=True)
    args = ap.parse_args()
    {"validate-download": cmd_validate_download, "build": cmd_build, "verify": cmd_verify}[args.cmd](args)


if __name__ == "__main__":
    main()
