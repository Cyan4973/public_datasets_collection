#!/usr/bin/env python3
"""Helpers for the ia_open_goldberg_ishizaka_24bit_piano_pcm_i32 recipe (standard library only).

Subcommands
  selftest                      synthetic tests of the FLAC header parser and of the
                                24-bit -> int32 left-channel conversion
  discover --meta M [--list-urls | --headers-dir D]
                                resolve the selection rule (tracks 3, 6, ..., 30) from
                                the IA metadata and 8 KiB header range requests
  check-meta --meta M           validate the IA item metadata against the pinned table
  plan --flac-dir D             list pinned FLACs still missing (sample_id, url, path)
  check-flac SAMPLE_ID PATH     validate one downloaded FLAC (size, IA md5, STREAMINFO)
  build --data-root R           decode each pinned FLAC with ffmpeg (s24le, both
                                channels), check MD5(decoded) == STREAMINFO MD5, and
                                write the left channel as sign-extended int32 LE

Network I/O is done by download.sh with curl; this module only parses local files.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import subprocess
import sys
import urllib.parse
from array import array
from pathlib import Path

DATASET_ID = "ia_open_goldberg_ishizaka_24bit_piano_pcm_i32"
SERIES_ID = "goldberg_piano_left_pcm_s24_in_i32"
ITEM = "OpenGoldbergVariations"
CC0_URL_TAIL = "creativecommons.org/publicdomain/zero/1.0/"
DOWNLOAD_BASE = f"https://archive.org/download/{ITEM}/"
EXPECTED_FORMAT = (96000, 2, 24)
RECIPE_DIR = Path(__file__).resolve().parents[1]
PINNED_TSV = RECIPE_DIR / "scripts" / "pinned_files.tsv"
TSV_HEADER = ["sample_id", "track", "ia_name", "size_bytes", "ia_md5", "sample_rate_hz", "channels",
              "bits_per_sample", "total_samples", "streaminfo_md5", "title_tag"]
# Degenerate-output policy (shared with verify.sh, which re-implements it).
MAX_ZERO_FRACTION = 0.5
MAX_EDGE_SILENCE_FRACTION = 0.5
MAX_LOW_BYTE_SHARE = 0.02      # uniform would be 1/256 = 0.0039; a padded 16-bit master gives 1.0
MIN_ABOVE_16BIT_FRACTION = 0.01  # fraction of |v| >= 2^15 (third byte genuinely used)
CHUNK_FRAMES = 1 << 18
# Length-independent selection rule: every third album track starting at 03.
SELECTED_TRACKS = list(range(3, 32, 3))  # 3, 6, ..., 30 = Variations 2, 5, 8, ..., 26, 30
# sign byte for 24-bit -> 32-bit extension, indexed by the top (third) byte
SIGN = bytes(0xFF if b >= 0x80 else 0x00 for b in range(256))


# ---------------------------------------------------------------- FLAC metadata
def parse_flac_header(head: bytes) -> dict:
    """Parse the fLaC marker, STREAMINFO and (if present in `head`) VORBIS_COMMENT."""
    if head[:4] != b"fLaC":
        raise ValueError("missing fLaC stream marker")
    if len(head) < 42:
        raise ValueError("header too short for STREAMINFO")
    if head[4] & 0x7F != 0:
        raise ValueError("first metadata block is not STREAMINFO")
    if int.from_bytes(head[5:8], "big") != 34:
        raise ValueError("STREAMINFO length is not 34")
    s = head[8:42]
    bits = int.from_bytes(s[10:18], "big")  # sr(20) ch-1(3) bps-1(5) total(36)
    info = {
        "sample_rate": bits >> 44,
        "channels": ((bits >> 41) & 0x7) + 1,
        "bits_per_sample": ((bits >> 36) & 0x1F) + 1,
        "total_samples": bits & ((1 << 36) - 1),
        "md5": s[18:34].hex(),
        "comments": {},
    }
    pos = 4
    while pos + 4 <= len(head):
        flag = head[pos]
        btype = flag & 0x7F
        length = int.from_bytes(head[pos + 1: pos + 4], "big")
        data = head[pos + 4: pos + 4 + length]
        if btype == 4 and len(data) == length:
            vlen = int.from_bytes(data[0:4], "little")
            q = 4 + vlen
            count = int.from_bytes(data[q: q + 4], "little")
            q += 4
            for _ in range(count):
                clen = int.from_bytes(data[q: q + 4], "little")
                text = data[q + 4: q + 4 + clen].decode("utf-8", "replace")
                q += 4 + clen
                if "=" in text:
                    key, value = text.split("=", 1)
                    info["comments"].setdefault(key.upper(), value)
        pos += 4 + length
        if flag & 0x80:
            break
    return info


def _synthetic_header(sr, ch, bps, total, md5, comments, last_on_comment):
    packed = (sr << 44) | ((ch - 1) << 41) | ((bps - 1) << 36) | total
    si = (4608).to_bytes(2, "big") * 2 + (14).to_bytes(3, "big") + (9000).to_bytes(3, "big")
    si += packed.to_bytes(8, "big") + md5
    assert len(si) == 34
    vendor = b"synthetic"
    body = len(vendor).to_bytes(4, "little") + vendor + len(comments).to_bytes(4, "little")
    for c in comments:
        enc = c.encode()
        body += len(enc).to_bytes(4, "little") + enc
    out = b"fLaC" + b"\x00" + (34).to_bytes(3, "big") + si
    out += bytes([0x04 | (0x80 if last_on_comment else 0)]) + len(body).to_bytes(3, "big") + body
    if not last_on_comment:
        pic = b"\x00" * 50000
        out += bytes([0x86]) + len(pic).to_bytes(3, "big") + pic
    return out


# ---------------------------------------------------------------- conversion
def left_s24_to_i32(stereo_s24: bytes) -> bytes:
    """Interleaved stereo packed signed 24-bit LE (6 bytes/frame) -> left channel int32 LE."""
    if len(stereo_s24) % 6:
        raise ValueError("s24 stereo buffer is not a whole number of frames")
    n = len(stereo_s24) // 6
    out = bytearray(4 * n)
    out[0::4] = stereo_s24[0::6]
    out[1::4] = stereo_s24[1::6]
    out[2::4] = stereo_s24[2::6]
    out[3::4] = stereo_s24[2::6].translate(SIGN)
    return bytes(out)


def right_s24(stereo_s24: bytes) -> bytes:
    """Right channel as packed 24-bit LE (selftest of the frame layout only)."""
    n = len(stereo_s24) // 6
    out = bytearray(3 * n)
    for j in range(3):
        out[j::3] = stereo_s24[3 + j::6]
    return bytes(out)


def cmd_selftest(_: argparse.Namespace) -> None:
    md5 = bytes(range(16))
    for sr, ch, bps, total in [(96000, 2, 24, 28753920), (44100, 2, 16, 7036294), (96000, 2, 24, 2**35 + 17), (8000, 1, 8, 1)]:
        info = parse_flac_header(_synthetic_header(sr, ch, bps, total, md5, ["TITLE=Aria", "X=a=b"], True))
        got = (info["sample_rate"], info["channels"], info["bits_per_sample"], info["total_samples"], info["md5"])
        if got != (sr, ch, bps, total, md5.hex()) or info["comments"] != {"TITLE": "Aria", "X": "a=b"}:
            raise SystemExit(f"selftest STREAMINFO/comment mismatch: {got} {info['comments']}")
    hdr = _synthetic_header(96000, 2, 24, 123, md5, ["TITLE=T"], False)
    info = parse_flac_header(hdr[:8192])
    if info["total_samples"] != 123 or info["comments"].get("TITLE") != "T":
        raise SystemExit("selftest truncated-header case failed")
    for bad in (b"RIFF" + hdr[4:], hdr[:30]):
        try:
            parse_flac_header(bad)
        except ValueError:
            continue
        raise SystemExit("selftest accepted an invalid header")
    # 24-bit conversion: known extreme and ordinary values, both signs
    left = [0, 1, -1, 8388607, -8388608, 123456, -654321, 255, -256, 65536]
    right = [5, -5, 7, -7, 0, 1, 2, 3, 4, -8388608]
    raw = bytearray()
    for l, r in zip(left, right):
        raw += (l & 0xFFFFFF).to_bytes(3, "little") + (r & 0xFFFFFF).to_bytes(3, "little")
    got = array("i")
    got.frombytes(left_s24_to_i32(bytes(raw)))
    if sys.byteorder != "little" or list(got) != left:
        raise SystemExit(f"selftest s24->i32 mismatch: {list(got)}")
    rr = right_s24(bytes(raw))
    if [int.from_bytes(rr[3 * i: 3 * i + 3], "little", signed=False) for i in range(len(right))] != [v & 0xFFFFFF for v in right]:
        raise SystemExit("selftest right-channel extraction mismatch")
    print("selftest ok")


# ---------------------------------------------------------------- selection / pinned table
def track_number(name: str) -> int:
    m = re.search(r" - (\d\d) ", name) or re.search(r"piano-(\d\d)", name)
    if not m:
        raise SystemExit(f"cannot find track number in {name!r}")
    return int(m.group(1))


def sample_id_for(track: int, name: str) -> str:
    if track == 1:
        return "t01_aria"
    if track == 31:
        return "t31_aria_da_capo"
    m = re.search(r"Variatio ?(\d+)", name)
    if not m:
        raise SystemExit(f"no variation number in {name!r}")
    return f"t{track:02d}_var{int(m.group(1)):02d}"


def selected_flacs(meta: dict) -> list[dict]:
    """Selection rule: every third track starting at track 03 (3, 6, ..., 30)."""
    flacs = [f for f in meta.get("files", []) if f["name"].endswith(".flac")]
    tracks = sorted(track_number(f["name"]) for f in flacs)
    if tracks != list(range(1, 32)):
        raise SystemExit(f"FATAL: expected tracks 1..31 in the item, got {tracks}")
    out = [f for f in flacs if track_number(f["name"]) in SELECTED_TRACKS]
    return sorted(out, key=lambda f: track_number(f["name"]))


def file_url(name: str) -> str:
    return DOWNLOAD_BASE + urllib.parse.quote(name, safe="")


def load_pinned() -> list[dict]:
    lines = PINNED_TSV.read_text(encoding="utf-8").splitlines()
    if lines[0].split("\t") != TSV_HEADER:
        raise SystemExit("pinned_files.tsv header mismatch")
    rows = []
    for line in lines[1:]:
        if not line.strip():
            continue
        row = dict(zip(TSV_HEADER, line.split("\t")))
        for key in ("track", "size_bytes", "sample_rate_hz", "channels", "bits_per_sample", "total_samples"):
            row[key] = int(row[key])
        rows.append(row)
    if [r["track"] for r in rows] != SELECTED_TRACKS:
        raise SystemExit("pinned_files.tsv must list exactly tracks 3, 6, ..., 30 in order")
    for r in rows:
        if (r["sample_rate_hz"], r["channels"], r["bits_per_sample"]) != EXPECTED_FORMAT:
            raise SystemExit(f"pinned row outside 96 kHz/stereo/24-bit: {r['sample_id']}")
        if r["sample_id"] != sample_id_for(r["track"], r["ia_name"]):
            raise SystemExit(f"pinned sample_id inconsistent: {r['sample_id']}")
    return rows


def md5_file(path: Path) -> str:
    h = hashlib.md5()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def cmd_discover(args: argparse.Namespace) -> None:
    meta = json.loads(Path(args.meta).read_text(encoding="utf-8"))
    sel = selected_flacs(meta)
    if args.list_urls:
        for f in sel:
            print(f"{f['md5']}\t{file_url(f['name'])}")
        return
    print("\t".join(TSV_HEADER))
    for f in sel:
        info = parse_flac_header((Path(args.headers_dir) / f"{f['md5']}.bin").read_bytes())
        fmt = (info["sample_rate"], info["channels"], info["bits_per_sample"])
        if fmt != EXPECTED_FORMAT:
            raise SystemExit(f"FATAL: {f['name']} STREAMINFO {fmt} != {EXPECTED_FORMAT}")
        t = track_number(f["name"])
        print("\t".join(map(str, [sample_id_for(t, f["name"]), t, f["name"], f["size"], f["md5"], *fmt,
                                  info["total_samples"], info["md5"], info["comments"].get("TITLE", "")])))


def cmd_check_meta(args: argparse.Namespace) -> None:
    meta = json.loads(Path(args.meta).read_text(encoding="utf-8"))
    m = meta.get("metadata", {})
    if m.get("identifier") != ITEM or not str(m.get("licenseurl", "")).endswith(CC0_URL_TAIL):
        raise SystemExit(f"FATAL: item identifier/licenseurl unexpected: {m.get('identifier')} {m.get('licenseurl')}")
    if m.get("creator") != "Kimiko Ishizaka":
        raise SystemExit(f"FATAL: item creator is not Kimiko Ishizaka: {m.get('creator')}")
    files = {f["name"]: f for f in meta.get("files", [])}
    sel_names = [f["name"] for f in selected_flacs(meta)]
    pinned = load_pinned()
    if sel_names != [r["ia_name"] for r in pinned]:
        raise SystemExit("FATAL: selection rule applied to current metadata differs from the pinned table")
    for row in pinned:
        f = files[row["ia_name"]]
        if f.get("format") != "24bit Flac" or f.get("source") != "original" or f.get("md5") != row["ia_md5"] or int(f.get("size", -1)) != row["size_bytes"]:
            raise SystemExit(f"FATAL: IA metadata changed for {row['ia_name']}: {f.get('format')} {f.get('source')} {f.get('md5')} {f.get('size')}")
    print(f"metadata_ok licenseurl={m.get('licenseurl')} creator={m.get('creator')} pinned={len(pinned)}")


def cmd_plan(args: argparse.Namespace) -> None:
    flac_dir = Path(args.flac_dir)
    for row in load_pinned():
        out = flac_dir / f"{row['sample_id']}.flac"
        if out.is_file() and out.stat().st_size == row["size_bytes"]:
            continue
        print(f"{row['sample_id']}\t{file_url(row['ia_name'])}\t{out}")


def check_flac(row: dict, path: Path, check_md5: bool = True) -> dict:
    size = path.stat().st_size
    if size != row["size_bytes"]:
        raise ValueError(f"size {size} != pinned {row['size_bytes']}")
    with path.open("rb") as fh:
        info = parse_flac_header(fh.read(8192))
    if (info["sample_rate"], info["channels"], info["bits_per_sample"]) != EXPECTED_FORMAT:
        raise ValueError("STREAMINFO format is not 96 kHz / stereo / 24-bit")
    if info["total_samples"] != row["total_samples"] or info["md5"] != row["streaminfo_md5"]:
        raise ValueError("STREAMINFO total_samples/md5 differ from pinned values")
    if check_md5:
        digest = md5_file(path)
        if digest != row["ia_md5"]:
            raise ValueError(f"md5 {digest} != pinned IA md5 {row['ia_md5']}")
    return info


def cmd_check_flac(args: argparse.Namespace) -> None:
    row = {r["sample_id"]: r for r in load_pinned()}[args.sample_id]
    try:
        info = check_flac(row, Path(args.path))
    except ValueError as exc:
        print(f"INVALID {args.sample_id}: {exc}", file=sys.stderr)
        raise SystemExit(1)
    print(f"flac_ok {args.sample_id} total_samples={info['total_samples']} title={info['comments'].get('TITLE', '')}")


# ---------------------------------------------------------------- build
def decode_track(src: Path, out_part: Path, total_frames: int) -> dict:
    """Stream ffmpeg s24le stereo; MD5 the full stream, write the left channel as int32 LE."""
    cmd = ["ffmpeg", "-nostdin", "-hide_banner", "-loglevel", "error", "-i", str(src),
           "-map", "0:a:0", "-vn", "-f", "s24le", "-acodec", "pcm_s24le", "-"]
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE)
    md5 = hashlib.md5()
    low_counts = [0] * 256
    frames = 0
    dual_mono = True
    stats = {"min": None, "max": None, "zero": 0, "above16": 0}
    lead = 0
    lead_done = False
    trail = 0
    carry = b""
    with out_part.open("wb") as out:
        while True:
            chunk = proc.stdout.read(6 * CHUNK_FRAMES)
            if not chunk:
                break
            buf = carry + chunk
            usable = len(buf) - len(buf) % 6
            carry = buf[usable:]
            buf = buf[:usable]
            if not buf:
                continue
            md5.update(buf)
            left = left_s24_to_i32(buf)
            out.write(left)
            arr = array("i")
            arr.frombytes(left)
            n = len(arr)
            frames += n
            lo, hi = min(arr), max(arr)
            stats["min"] = lo if stats["min"] is None else min(stats["min"], lo)
            stats["max"] = hi if stats["max"] is None else max(stats["max"], hi)
            stats["zero"] += arr.count(0)
            stats["above16"] += sum(1 for v in arr if v >= 32768 or v < -32768)
            lb = buf[0::6]
            for b in range(256):
                low_counts[b] += lb.count(bytes([b]))
            if dual_mono and buf[0::6] + buf[1::6] + buf[2::6] != buf[3::6] + buf[4::6] + buf[5::6]:
                dual_mono = False
            # edge digital silence on the left channel (the emitted series)
            if not lead_done:
                k = 0
                while k < n and arr[k] == 0:
                    k += 1
                lead += k
                lead_done = k < n
            k = n - 1
            while k >= 0 and arr[k] == 0:
                k -= 1
            trail = (trail + n) if k < 0 else (n - 1 - k)
    rc = proc.wait()
    if rc != 0 or carry:
        raise SystemExit(f"FATAL: ffmpeg failed (rc={rc}) or left a partial frame for {src.name}")
    if frames != total_frames:
        raise SystemExit(f"FATAL: {src.name} decoded {frames} frames != STREAMINFO total {total_frames}")
    if lead >= frames:
        trail = frames
    stats.update(frames=frames, md5=md5.hexdigest(), low_counts=low_counts, dual_mono=dual_mono,
                 lead=lead, trail=trail)
    return stats


def cmd_build(args: argparse.Namespace) -> None:
    if sys.byteorder != "little":
        raise SystemExit("this build assumes a little-endian host")
    data_root = Path(args.data_root)
    flac_dir = data_root / "downloads" / DATASET_ID / "flac"
    out_dir = data_root / "samples" / DATASET_ID / SERIES_ID
    index_dir = data_root / "index" / DATASET_ID
    filtered_dir = data_root / "filtered" / DATASET_ID
    for d in (out_dir, index_dir, filtered_dir):
        d.mkdir(parents=True, exist_ok=True)
    pinned = load_pinned()
    keep = {f"{r['sample_id']}.bin" for r in pinned}
    for stale in out_dir.iterdir():
        if stale.name not in keep:
            stale.unlink()
    rows, records = [], []
    for r in pinned:
        sid = r["sample_id"]
        src = flac_dir / f"{sid}.flac"
        if not src.is_file():
            raise SystemExit(f"FATAL: missing local FLAC {src}; run download.sh")
        info = check_flac(r, src, check_md5=True)
        out = out_dir / f"{sid}.bin"
        part = out.with_name(out.name + ".part")
        st = decode_track(src, part, info["total_samples"])
        if st["md5"] != info["md5"]:
            part.unlink()
            raise SystemExit(f"FATAL: {sid} MD5 of decoded 24-bit stereo PCM != FLAC STREAMINFO MD5 (not a lossless decode)")
        frames = st["frames"]
        low_share = max(st["low_counts"]) / frames
        low_distinct = sum(1 for c in st["low_counts"] if c)
        zero_fraction = st["zero"] / frames
        above16 = st["above16"] / frames
        edge = (st["lead"] + st["trail"]) / frames
        problems = []
        if st["min"] == st["max"]:
            problems.append("constant")
        if zero_fraction > MAX_ZERO_FRACTION:
            problems.append(f"zero-dominated {zero_fraction:.3f}")
        if edge > MAX_EDGE_SILENCE_FRACTION:
            problems.append(f"edge silence {edge:.3f}")
        if low_distinct < 256 or low_share > MAX_LOW_BYTE_SHARE:
            problems.append(f"low byte not 24-bit-like (distinct={low_distinct}, max share={low_share:.4f})")
        if above16 < MIN_ABOVE_16BIT_FRACTION:
            problems.append(f"third byte barely used ({above16:.4f} of |v|>=2^15)")
        if st["dual_mono"]:
            problems.append("left and right channels identical")
        if problems:
            part.unlink()
            raise SystemExit(f"FATAL: degenerate track {sid}: {problems}")
        part.replace(out)
        size = out.stat().st_size
        if size != frames * 4:
            raise SystemExit(f"FATAL: {sid} sample size {size} != frames*4")
        row = {
            "dataset_id": DATASET_ID,
            "series_id": SERIES_ID,
            "sample_id": sid,
            "sample_path": str(out.relative_to(data_root)),
            "role": "primary",
            "numeric_kind": "int",
            "bit_width": 32,
            "endianness": "little",
            "element_size_bytes": 4,
            "sample_size_bytes": size,
            "value_count": frames,
            "source_bits_per_sample": 24,
            "sample_rate_hz": 96000,
            "channel": "left",
            "track": r["track"],
            "ia_name": r["ia_name"],
            "streaminfo_md5": info["md5"],
            "duration_s": round(frames / 96000, 4),
            "min": st["min"],
            "max": st["max"],
            "zero_fraction": round(zero_fraction, 8),
            "above_16bit_fraction": round(above16, 8),
            "low_byte_distinct": low_distinct,
            "low_byte_max_share": round(low_share, 8),
            "leading_silence_s": round(st["lead"] / 96000, 4),
            "trailing_silence_s": round(st["trail"] / 96000, 4),
        }
        rows.append(row)
        records.append({k: row[k] for k in ("sample_id", "track", "duration_s", "min", "max", "above_16bit_fraction", "low_byte_max_share")})
        print(f"built {sid} frames={frames} range={st['min']}..{st['max']} above16={above16:.4f} "
              f"low_share={low_share:.5f} zero={zero_fraction:.5f} lead={st['lead']} trail={st['trail']} md5_ok")
    with (index_dir / "samples.jsonl").open("w", encoding="utf-8") as fh:
        for row in rows:
            fh.write(json.dumps(row, sort_keys=True) + "\n")
    total_bytes = sum(r["sample_size_bytes"] for r in rows)
    total_values = sum(r["value_count"] for r in rows)
    (filtered_dir / "ingest_stats.json").write_text(json.dumps({
        "samples": len(rows), "total_values": total_values, "total_bytes": total_bytes,
        "hours": round(total_values / 96000 / 3600, 4), "per_sample": records}, indent=1) + "\n", encoding="utf-8")
    print(f"build_summary samples={len(rows)} values={total_values} bytes={total_bytes}")


def main() -> None:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("selftest")
    p = sub.add_parser("discover")
    p.add_argument("--meta", required=True)
    p.add_argument("--list-urls", action="store_true")
    p.add_argument("--headers-dir")
    p = sub.add_parser("check-meta")
    p.add_argument("--meta", required=True)
    p = sub.add_parser("plan")
    p.add_argument("--flac-dir", required=True)
    p = sub.add_parser("check-flac")
    p.add_argument("sample_id")
    p.add_argument("path")
    p = sub.add_parser("build")
    p.add_argument("--data-root", required=True)
    args = ap.parse_args()
    {"selftest": cmd_selftest, "discover": cmd_discover, "check-meta": cmd_check_meta, "plan": cmd_plan,
     "check-flac": cmd_check_flac, "build": cmd_build}[args.cmd](args)


if __name__ == "__main__":
    main()
