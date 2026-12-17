#!/usr/bin/env python3
"""Helpers for the ncei_pad_awi_fram_f5_sonovault_hydrophone_pcm24_i32 recipe (standard library only).

Subcommands
  selftest                       synthetic tests of the FLAC STREAMINFO parser, the GCS
                                 listing selection rule and the 24-bit -> int32 conversion
  dates                          print the 8 selection dates (YYYYMMDD), one per line
  discover --listing-dir D [--list-urls | --headers-dir H]
                                 apply the selection rule to the per-day GCS listings
                                 (D/<YYYYMMDD>.json) and print the pinned table
  check-listing --listing-dir D  re-apply the selection rule to freshly fetched day
                                 listings and require it to reproduce the pinned table
  plan --flac-dir D              list pinned FLACs still missing (sample_id, url, path)
  check-flac SAMPLE_ID PATH      validate one downloaded FLAC (size, GCS md5, STREAMINFO)
  build --data-root R            decode each pinned FLAC with ffmpeg (s24le mono), check
                                 MD5(decoded) == STREAMINFO MD5 and write sign-extended
                                 int32 LE samples plus the sample index

Network I/O is done by download.sh with curl; this module only parses local files.
"""
from __future__ import annotations

import argparse
import base64
import datetime as dt
import hashlib
import json
import math
import operator
import subprocess
import sys
from array import array
from pathlib import Path

DATASET_ID = "ncei_pad_awi_fram_f5_sonovault_hydrophone_pcm24_i32"
SERIES_ID = "fram_f5_sv1088_hydrophone_pcm_s24_in_i32"
BUCKET = "noaa-passive-bioacoustic"
AUDIO_PREFIX = "fram/audio/fram_f5-17_sv1088/audio/FRAM_F5-17_SV1088_"
OBJECT_BASE = f"https://storage.googleapis.com/{BUCKET}/"
EXPECTED_FORMAT = (48000, 1, 24)
EXPECTED_TOTAL = 28_800_000          # 10 min at 48 kHz
SR = 48000
RECIPE_DIR = Path(__file__).resolve().parents[1]
PINNED_TSV = RECIPE_DIR / "scripts" / "pinned_files.tsv"
TSV_HEADER = ["sample_id", "date", "gcs_name", "size_bytes", "gcs_md5", "sample_rate_hz", "channels",
              "bits_per_sample", "total_samples", "streaminfo_md5"]
# Selection rule: 8 dates, 2016-08-10 + 45*k days (k = 0..7), all strictly inside the
# quality-controlled analysis window 2016-07-24 17:53 .. 2017-07-18 16:38 (segment 1),
# and on each date the first 10-minute file whose start time is >= 12:00:00 UTC.
FIRST_DATE = dt.date(2016, 8, 10)
STEP_DAYS = 45
N_DATES = 8
WINDOW = (dt.datetime(2016, 7, 24, 17, 53, 0), dt.datetime(2017, 7, 18, 16, 38, 4))
START_HHMMSS = "120000"
# Degenerate-output policy (shared with verify.sh, which re-implements it).
FULL_SCALE_POS = (1 << 23) - 1
FULL_SCALE_NEG = -(1 << 23)
MAX_ZERO_FRACTION = 0.01         # ambient ocean noise is never exactly 0 for long
MAX_CLIP_FRACTION = 1e-4         # values at +-2^23 full scale
MAX_LOW_BYTE_SHARE = 0.02        # uniform 1/256 = 0.0039; a padded 16-bit stream gives 1.0
MIN_ABOVE_16BIT_FRACTION = 0.01  # fraction of values outside int16 (third byte genuinely used)
MIN_BLOCK_SD = 1000.0            # 10-s block standard deviation floor (dead channel / gain collapse)
BLOCK = 10 * SR                  # 480,000 samples per statistics block (60 blocks per file)
CHUNK = BLOCK                    # decode chunk = one block
SIGN = bytes(0xFF if b >= 0x80 else 0x00 for b in range(256))


# ---------------------------------------------------------------- FLAC metadata
def parse_streaminfo(head: bytes) -> dict:
    if head[:4] != b"fLaC":
        raise ValueError("missing fLaC stream marker")
    if len(head) < 42:
        raise ValueError("header too short for STREAMINFO")
    if head[4] & 0x7F != 0:
        raise ValueError("first metadata block is not STREAMINFO")
    if int.from_bytes(head[5:8], "big") != 34:
        raise ValueError("STREAMINFO length is not 34")
    bits = int.from_bytes(head[18:26], "big")  # sr(20) ch-1(3) bps-1(5) total(36)
    return {
        "sample_rate": bits >> 44,
        "channels": ((bits >> 41) & 0x7) + 1,
        "bits_per_sample": ((bits >> 36) & 0x1F) + 1,
        "total_samples": bits & ((1 << 36) - 1),
        "md5": head[26:42].hex(),
    }


def _synthetic_header(sr, ch, bps, total, md5):
    packed = (sr << 44) | ((ch - 1) << 41) | ((bps - 1) << 36) | total
    si = (4096).to_bytes(2, "big") * 2 + (14).to_bytes(3, "big") + (9000).to_bytes(3, "big")
    si += packed.to_bytes(8, "big") + md5
    assert len(si) == 34
    pad = b"\x00" * 100
    return b"fLaC" + b"\x00" + (34).to_bytes(3, "big") + si + bytes([0x81]) + len(pad).to_bytes(3, "big") + pad


# ---------------------------------------------------------------- conversion
def s24_to_i32(s24: bytes) -> bytes:
    """Mono packed signed 24-bit LE (3 bytes/sample) -> int32 LE (sign-extended)."""
    if len(s24) % 3:
        raise ValueError("s24 buffer is not a whole number of samples")
    n = len(s24) // 3
    out = bytearray(4 * n)
    out[0::4] = s24[0::3]
    out[1::4] = s24[1::3]
    out[2::4] = s24[2::3]
    out[3::4] = s24[2::3].translate(SIGN)
    return bytes(out)


# ---------------------------------------------------------------- selection
def selection_dates() -> list[str]:
    out = []
    for k in range(N_DATES):
        d = FIRST_DATE + dt.timedelta(days=STEP_DAYS * k)
        lo = dt.datetime.combine(d, dt.time(0, 0))
        if not (WINDOW[0].date() < d < WINDOW[1].date()) or lo < WINDOW[0]:
            raise SystemExit(f"selection date {d} not strictly inside the analysis window")
        out.append(d.strftime("%Y%m%d"))
    return out


def gcs_md5_hex(b64: str) -> str:
    raw = base64.b64decode(b64)
    if len(raw) != 16:
        raise ValueError("md5Hash is not 16 bytes")
    return raw.hex()


def pick_from_listing(date: str, listing: dict) -> dict:
    """First FLAC on `date` whose name timestamp HHMMSS >= 12:00:00."""
    if listing.get("nextPageToken"):
        raise SystemExit(f"FATAL: listing for {date} is paged; expected one page")
    items = listing.get("items", [])
    names = []
    for it in items:
        name = it["name"]
        base = name.rsplit("/", 1)[-1]
        if not (name.startswith(AUDIO_PREFIX + date + "-") and base.endswith(".flac") and len(base) == len("FRAM_F5-17_SV1088_20160810-120553.flac")):
            raise SystemExit(f"FATAL: unexpected object in {date} listing: {name}")
        names.append((base[27:33], it))
    if len(items) < 100:
        raise SystemExit(f"FATAL: listing for {date} has only {len(items)} files (expected ~144)")
    after = sorted((hms, it) for hms, it in names if hms >= START_HHMMSS)
    if not after:
        raise SystemExit(f"FATAL: no file at or after 12:00 on {date}")
    it = after[0][1]
    return {"name": it["name"], "size": int(it["size"]), "md5": gcs_md5_hex(it["md5Hash"])}


def sample_id_for(name: str) -> str:
    base = name.rsplit("/", 1)[-1]          # FRAM_F5-17_SV1088_20160810-120553.flac
    return f"f5_{base[18:26]}T{base[27:33]}"


def load_pinned() -> list[dict]:
    lines = PINNED_TSV.read_text(encoding="utf-8").splitlines()
    if lines[0].split("\t") != TSV_HEADER:
        raise SystemExit("pinned_files.tsv header mismatch")
    rows = []
    for line in lines[1:]:
        if not line.strip():
            continue
        row = dict(zip(TSV_HEADER, line.split("\t")))
        for key in ("size_bytes", "sample_rate_hz", "channels", "bits_per_sample", "total_samples"):
            row[key] = int(row[key])
        rows.append(row)
    if [r["date"] for r in rows] != selection_dates():
        raise SystemExit("pinned_files.tsv dates differ from the selection rule")
    for r in rows:
        if (r["sample_rate_hz"], r["channels"], r["bits_per_sample"], r["total_samples"]) != (*EXPECTED_FORMAT, EXPECTED_TOTAL):
            raise SystemExit(f"pinned row outside 48 kHz/mono/24-bit/28.8M: {r['sample_id']}")
        if r["sample_id"] != sample_id_for(r["gcs_name"]) or not r["gcs_name"].startswith(AUDIO_PREFIX + r["date"] + "-"):
            raise SystemExit(f"pinned sample_id/name inconsistent: {r['sample_id']}")
    return rows


def object_url(name: str) -> str:
    return OBJECT_BASE + name


def md5_file(path: Path) -> str:
    h = hashlib.md5()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


# ---------------------------------------------------------------- statistics
class Stats:
    """Streaming statistics of the emitted int32 series (degenerate-output policy)."""

    def __init__(self):
        self.n = 0
        self.s1 = 0
        self.s2 = 0
        self.lo = None
        self.hi = None
        self.zero = 0
        self.clip = 0
        self.above16 = 0
        self.low = [0] * 256
        self.block_sd = []

    def update(self, arr: array, low_bytes: bytes) -> None:
        n = len(arr)
        s1 = sum(arr)
        s2 = sum(map(operator.mul, arr, arr))
        self.n += n
        self.s1 += s1
        self.s2 += s2
        lo, hi = min(arr), max(arr)
        self.lo = lo if self.lo is None else min(self.lo, lo)
        self.hi = hi if self.hi is None else max(self.hi, hi)
        self.zero += arr.count(0)
        self.clip += arr.count(FULL_SCALE_POS) + arr.count(FULL_SCALE_NEG)
        self.above16 += sum(1 for v in arr if v >= 32768 or v < -32768)
        for b in range(256):
            self.low[b] += low_bytes.count(bytes([b]))
        mean = s1 / n
        self.block_sd.append(math.sqrt(max(s2 / n - mean * mean, 0.0)))

    def summary(self) -> dict:
        mean = self.s1 / self.n
        sd = math.sqrt(max(self.s2 / self.n - mean * mean, 0.0))
        return {
            "min": self.lo, "max": self.hi,
            "mean": round(mean, 3), "sd": round(sd, 3),
            "zero_fraction": round(self.zero / self.n, 8),
            "clip_count": self.clip,
            "above_16bit_fraction": round(self.above16 / self.n, 8),
            "low_byte_distinct": sum(1 for c in self.low if c),
            "low_byte_max_share": round(max(self.low) / self.n, 8),
            "block_sd_min": round(min(self.block_sd), 3),
            "block_sd_max": round(max(self.block_sd), 3),
            "blocks": len(self.block_sd),
        }


def problems_of(s: dict, n: int) -> list[str]:
    p = []
    if s["min"] == s["max"]:
        p.append("constant")
    if s["zero_fraction"] > MAX_ZERO_FRACTION:
        p.append(f"zero fraction {s['zero_fraction']}")
    if s["clip_count"] / n > MAX_CLIP_FRACTION:
        p.append(f"clipping {s['clip_count']} values at +-2^23")
    if s["low_byte_distinct"] < 256 or s["low_byte_max_share"] > MAX_LOW_BYTE_SHARE:
        p.append(f"low byte not 24-bit-like ({s['low_byte_distinct']}, {s['low_byte_max_share']})")
    if s["above_16bit_fraction"] < MIN_ABOVE_16BIT_FRACTION:
        p.append(f"third byte barely used ({s['above_16bit_fraction']})")
    if s["block_sd_min"] < MIN_BLOCK_SD:
        p.append(f"10-s block sd {s['block_sd_min']} < {MIN_BLOCK_SD} (dead channel / gain collapse)")
    return p


# ---------------------------------------------------------------- commands
def cmd_selftest(_: argparse.Namespace) -> None:
    if sys.byteorder != "little":
        raise SystemExit("selftest assumes a little-endian host")
    md5 = bytes(range(16))
    for sr, ch, bps, total in [(48000, 1, 24, 28_800_000), (44100, 2, 16, 7036294), (96000, 8, 32, 2**35 + 17), (8000, 1, 4, 1)]:
        info = parse_streaminfo(_synthetic_header(sr, ch, bps, total, md5))
        got = (info["sample_rate"], info["channels"], info["bits_per_sample"], info["total_samples"], info["md5"])
        if got != (sr, ch, bps, total, md5.hex()):
            raise SystemExit(f"selftest STREAMINFO mismatch: {got}")
    hdr = _synthetic_header(48000, 1, 24, 5, md5)
    for bad in (b"RIFF" + hdr[4:], hdr[:30], hdr[:4] + b"\x04" + hdr[5:]):
        try:
            parse_streaminfo(bad)
        except ValueError:
            continue
        raise SystemExit("selftest accepted an invalid header")
    vals = [0, 1, -1, 8388607, -8388608, 123456, -654321, 255, -256, 65536, -28800, 32768, -32769]
    raw = b"".join((v & 0xFFFFFF).to_bytes(3, "little") for v in vals)
    got = array("i")
    got.frombytes(s24_to_i32(raw))
    if list(got) != vals:
        raise SystemExit(f"selftest s24->i32 mismatch: {list(got)}")
    # equivalence with the verify path: s32le words (24-bit left-justified) >> 8
    words = array("i", [v << 8 for v in vals])
    if [w >> 8 for w in words] != vals:
        raise SystemExit("selftest s32le>>8 mismatch")
    # selection rule on a synthetic listing
    d = "20161108"
    items = []
    for i, hms in enumerate(["115305", "120306", "114305", "121307"]):
        items.append({"name": f"{AUDIO_PREFIX}{d}-{hms}.flac", "size": str(1000 + i),
                      "md5Hash": base64.b64encode(bytes([i]) * 16).decode()})
    items += [{"name": f"{AUDIO_PREFIX}{d}-0{h:01d}0000.flac", "size": "1", "md5Hash": base64.b64encode(b"\x09" * 16).decode()} for h in range(10)]
    items += [{"name": f"{AUDIO_PREFIX}{d}-2{h:01d}0000.flac", "size": "1", "md5Hash": base64.b64encode(b"\x09" * 16).decode()} for h in range(4)]
    items = items * 8  # >= 100 entries
    pick = pick_from_listing(d, {"items": items})
    if pick["name"] != f"{AUDIO_PREFIX}{d}-120306.flac" or pick["size"] != 1001 or pick["md5"] != "01" * 16:
        raise SystemExit(f"selftest selection rule mismatch: {pick}")
    if sample_id_for(pick["name"]) != "f5_20161108T120306":
        raise SystemExit("selftest sample id mismatch")
    if selection_dates() != ["20160810", "20160924", "20161108", "20161223", "20170206", "20170323", "20170507", "20170621"]:
        raise SystemExit(f"selftest dates mismatch: {selection_dates()}")
    # statistics on a synthetic block
    st = Stats()
    arr = array("i", [FULL_SCALE_POS, FULL_SCALE_NEG, 0, 40000, -40000, 5, 6, 7])
    st.update(arr, s24_to_i32(b"".join((v & 0xFFFFFF).to_bytes(3, "little") for v in arr))[0::4])
    s = st.summary()
    if (s["clip_count"], s["above_16bit_fraction"], s["zero_fraction"], s["min"], s["max"]) != (2, 0.5, 0.125, FULL_SCALE_NEG, FULL_SCALE_POS):
        raise SystemExit(f"selftest stats mismatch: {s}")
    print("selftest ok")


def cmd_dates(_: argparse.Namespace) -> None:
    print("\n".join(selection_dates()))


def picks_from_dir(listing_dir: Path) -> list[tuple[str, dict]]:
    out = []
    for d in selection_dates():
        listing = json.loads((listing_dir / f"{d}.json").read_text(encoding="utf-8"))
        out.append((d, pick_from_listing(d, listing)))
    return out


def cmd_discover(args: argparse.Namespace) -> None:
    picks = picks_from_dir(Path(args.listing_dir))
    if args.list_urls:
        for d, p in picks:
            print(f"{d}\t{object_url(p['name'])}")
        return
    print("\t".join(TSV_HEADER))
    for d, p in picks:
        info = parse_streaminfo((Path(args.headers_dir) / f"{d}.bin").read_bytes()[:42])
        fmt = (info["sample_rate"], info["channels"], info["bits_per_sample"])
        if fmt != EXPECTED_FORMAT or info["total_samples"] != EXPECTED_TOTAL:
            raise SystemExit(f"FATAL: {p['name']} STREAMINFO {fmt} {info['total_samples']} unexpected")
        print("\t".join(map(str, [sample_id_for(p["name"]), d, p["name"], p["size"], p["md5"], *fmt,
                                  info["total_samples"], info["md5"]])))


def cmd_check_listing(args: argparse.Namespace) -> None:
    picks = picks_from_dir(Path(args.listing_dir))
    pinned = load_pinned()
    for (d, p), r in zip(picks, pinned):
        if (p["name"], p["size"], p["md5"]) != (r["gcs_name"], r["size_bytes"], r["gcs_md5"]):
            raise SystemExit(f"FATAL: listing for {d} no longer matches the pinned file: {p} vs {r['gcs_name']} {r['size_bytes']} {r['gcs_md5']}")
    print(f"listing_ok pinned={len(pinned)}")


def cmd_plan(args: argparse.Namespace) -> None:
    flac_dir = Path(args.flac_dir)
    for row in load_pinned():
        out = flac_dir / f"{row['sample_id']}.flac"
        if out.is_file() and out.stat().st_size == row["size_bytes"]:
            continue
        print(f"{row['sample_id']}\t{object_url(row['gcs_name'])}\t{out}")


def check_flac(row: dict, path: Path, check_md5: bool = True) -> dict:
    size = path.stat().st_size
    if size != row["size_bytes"]:
        raise ValueError(f"size {size} != pinned {row['size_bytes']}")
    with path.open("rb") as fh:
        info = parse_streaminfo(fh.read(42))
    if (info["sample_rate"], info["channels"], info["bits_per_sample"]) != EXPECTED_FORMAT:
        raise ValueError("STREAMINFO format is not 48 kHz / mono / 24-bit")
    if info["total_samples"] != row["total_samples"] or info["md5"] != row["streaminfo_md5"]:
        raise ValueError("STREAMINFO total_samples/md5 differ from pinned values")
    if check_md5:
        digest = md5_file(path)
        if digest != row["gcs_md5"]:
            raise ValueError(f"md5 {digest} != pinned GCS md5 {row['gcs_md5']}")
    return info


def cmd_check_flac(args: argparse.Namespace) -> None:
    row = {r["sample_id"]: r for r in load_pinned()}[args.sample_id]
    try:
        info = check_flac(row, Path(args.path))
    except ValueError as exc:
        print(f"INVALID {args.sample_id}: {exc}", file=sys.stderr)
        raise SystemExit(1)
    print(f"flac_ok {args.sample_id} total_samples={info['total_samples']}")


def decode_file(src: Path, out_part: Path, total: int) -> tuple[str, int, dict]:
    cmd = ["ffmpeg", "-nostdin", "-hide_banner", "-loglevel", "error", "-i", str(src),
           "-map", "0:a:0", "-vn", "-f", "s24le", "-acodec", "pcm_s24le", "-"]
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE)
    md5 = hashlib.md5()
    st = Stats()
    n = 0
    carry = b""
    with out_part.open("wb") as out:
        while True:
            chunk = proc.stdout.read(3 * CHUNK - len(carry))
            if not chunk:
                break
            buf = carry + chunk
            if len(buf) < 3 * CHUNK:
                carry = buf
                continue
            carry = b""
            md5.update(buf)
            i32 = s24_to_i32(buf)
            out.write(i32)
            arr = array("i")
            arr.frombytes(i32)
            st.update(arr, buf[0::3])
            n += len(arr)
        if carry:
            usable = len(carry) - len(carry) % 3
            buf, rest = carry[:usable], carry[usable:]
            if rest:
                raise SystemExit(f"FATAL: ffmpeg left a partial sample for {src.name}")
            if buf:
                md5.update(buf)
                i32 = s24_to_i32(buf)
                out.write(i32)
                arr = array("i")
                arr.frombytes(i32)
                st.update(arr, buf[0::3])
                n += len(arr)
    rc = proc.wait()
    if rc != 0:
        raise SystemExit(f"FATAL: ffmpeg failed (rc={rc}) for {src.name}")
    if n != total:
        raise SystemExit(f"FATAL: {src.name} decoded {n} samples != STREAMINFO total {total}")
    return md5.hexdigest(), n, st.summary()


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
    rows = []
    for r in pinned:
        sid = r["sample_id"]
        src = flac_dir / f"{sid}.flac"
        if not src.is_file():
            raise SystemExit(f"FATAL: missing local FLAC {src}; run download.sh")
        info = check_flac(r, src, check_md5=True)
        out = out_dir / f"{sid}.bin"
        part = out.with_name(out.name + ".part")
        digest, n, s = decode_file(src, part, info["total_samples"])
        if digest != info["md5"]:
            part.unlink()
            raise SystemExit(f"FATAL: {sid} MD5 of decoded 24-bit PCM != FLAC STREAMINFO MD5 (not a lossless decode)")
        probs = problems_of(s, n)
        if probs:
            part.unlink()
            raise SystemExit(f"FATAL: degenerate file {sid}: {probs}")
        part.replace(out)
        size = out.stat().st_size
        if size != n * 4:
            raise SystemExit(f"FATAL: {sid} sample size {size} != n*4")
        base = r["gcs_name"].rsplit("/", 1)[-1]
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
            "value_count": n,
            "source_bits_per_sample": 24,
            "sample_rate_hz": SR,
            "gcs_name": r["gcs_name"],
            "file_start_utc": f"{base[18:22]}-{base[22:24]}-{base[24:26]}T{base[27:29]}:{base[29:31]}:{base[31:33]}Z",
            "streaminfo_md5": info["md5"],
            "duration_s": round(n / SR, 4),
            **s,
        }
        rows.append(row)
        print(f"built {sid} n={n} range={s['min']}..{s['max']} mean={s['mean']} sd={s['sd']} "
              f"block_sd={s['block_sd_min']}..{s['block_sd_max']} above16={s['above_16bit_fraction']} "
              f"low_share={s['low_byte_max_share']} clip={s['clip_count']} zero={s['zero_fraction']} md5_ok")
    with (index_dir / "samples.jsonl").open("w", encoding="utf-8") as fh:
        for row in rows:
            fh.write(json.dumps(row, sort_keys=True) + "\n")
    total_bytes = sum(r["sample_size_bytes"] for r in rows)
    total_values = sum(r["value_count"] for r in rows)
    (filtered_dir / "ingest_stats.json").write_text(json.dumps({
        "samples": len(rows), "total_values": total_values, "total_bytes": total_bytes,
        "hours": round(total_values / SR / 3600, 4),
        "per_sample": [{k: r[k] for k in ("sample_id", "file_start_utc", "min", "max", "mean", "sd", "block_sd_min", "block_sd_max", "clip_count")} for r in rows]},
        indent=1) + "\n", encoding="utf-8")
    print(f"build_summary samples={len(rows)} values={total_values} bytes={total_bytes}")


def main() -> None:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("selftest")
    sub.add_parser("dates")
    p = sub.add_parser("discover")
    p.add_argument("--listing-dir", required=True)
    p.add_argument("--list-urls", action="store_true")
    p.add_argument("--headers-dir")
    p = sub.add_parser("check-listing")
    p.add_argument("--listing-dir", required=True)
    p = sub.add_parser("plan")
    p.add_argument("--flac-dir", required=True)
    p = sub.add_parser("check-flac")
    p.add_argument("sample_id")
    p.add_argument("path")
    p = sub.add_parser("build")
    p.add_argument("--data-root", required=True)
    args = ap.parse_args()
    {"selftest": cmd_selftest, "dates": cmd_dates, "discover": cmd_discover, "check-listing": cmd_check_listing,
     "plan": cmd_plan, "check-flac": cmd_check_flac, "build": cmd_build}[args.cmd](args)


if __name__ == "__main__":
    main()
