"""Download-stage extractor for one PXD073787 timsTOF SCP run (.d.zip).

Network I/O is done by curl subprocesses over plain http (HTTPS to
ftp.pride.ebi.ac.uk is refused by the proxy used here).  The 237-342 MB zip
is never stored: each pinned DEFLATE member is fetched by exact byte range and
inflated as a stream.

  1. Fetch and validate both local file headers (name, method 8, no data
     descriptor, pinned CRC32 and sizes, pinned data offset).
  2. Stream the analysis.tdf member, inflate, check size + CRC32, keep it.
  3. Validate GlobalMetadata pins and select FRAMES_PER_RUN MS1 frames
     (MsMsType = 0, NumPeaks > 0) evenly spaced in retention time.
  4. Stream the analysis.tdf_bin member, inflate, check size + CRC32 of the
     whole inflated stream, and keep only the verbatim frame blobs
     [TimsId, TimsId + blob_size) of the selected frames (frame groups are
     zero-padded, so blobs are located by TimsId, never by walking the file).
  5. Decode the kept blobs, derive the run's intensity scale k and prove that
     no MS1 frame of the run can hold a raw intensity >= 65536 (hard failure,
     never clipping or skipping).

If curl drops mid-transfer the stream is resumed by issuing a new range
request starting at the next unconsumed byte (never curl --retry, which would
replay bytes into the pipe).
"""

from __future__ import annotations

import argparse
import bisect
import csv
import hashlib
import json
from pathlib import Path
import re
import sqlite3
import struct
import subprocess
import sys
import time
import zlib

sys.path.insert(0, str(Path(__file__).resolve().parent))
import tdf_intensity  # noqa: E402

BASE_URL = "http://ftp.pride.ebi.ac.uk/pride/data/archive/2026/06/PXD073787/"
FRAMES_PER_RUN = 256
MAX_RESTARTS = 40
CHUNK = 1 << 20
ZSTD_MAGIC = b"\x28\xb5\x2f\xfd"
GLOBAL_PINS = {
    "SchemaType": "TDF",
    "TimsCompressionType": "2",
    "DigitizerNumSamples": "396769",
    "DigitizerType": "NI5155",
    "AcquisitionSoftware": "timsTOF",
    "AcquisitionSoftwareVersion": "5.0.9",
    "InstrumentName": "timsTOF SCP",
    "MethodName": "DDA01_PASEFDDA6F_75-125-150-FilterON_231018.NoPaSer.m",
    "MzAcqRangeLower": "100.000000",
    "MzAcqRangeUpper": "1700.000000",
}
DIGITIZER = int(GLOBAL_PINS["DigitizerNumSamples"])
NUM_SCANS = 1377


def log(msg: str) -> None:
    print(f"[{time.strftime('%Y-%m-%dT%H:%M:%S')}] {msg}", flush=True)


def load_runs(path: Path) -> dict[str, dict]:
    runs = {}
    with path.open(newline="") as fh:
        for row in csv.DictReader(fh, delimiter="\t"):
            for key in row:
                if key not in ("run_zip", "tdf_member", "bin_member", "tdf_crc32", "bin_crc32"):
                    row[key] = int(row[key])
            runs[row["run_zip"]] = row
    return runs


def select_ms1(frames: list[tuple]) -> list[tuple]:
    """frames: rows starting (Id, TimsId, NumScans, NumPeaks, MsMsType, Time, ...).

    Candidates are MS1 frames (MsMsType 0) with at least one peak, ordered by
    Id.  For k = 0..N-1 the target time is t0 + (k + 0.5) (t1 - t0) / N over
    the candidates' first/last Time; the candidate nearest in Time is picked
    (ties go to the earlier frame).  Picks must be distinct.  Time-uniform
    spacing is used because the MS1 cadence is 4-5x higher in the LC void and
    wash (no precursors, MS1-only cycles) than during peptide elution.
    """
    ms1 = sorted((f for f in frames if f[4] == 0 and f[3] > 0), key=lambda f: f[0])
    n = len(ms1)
    if n < FRAMES_PER_RUN:
        raise SystemExit(f"only {n} non-empty MS1 frames")
    times = [f[5] for f in ms1]
    if any(b <= a for a, b in zip(times, times[1:])):
        raise SystemExit("MS1 frame times are not strictly increasing with Id")
    t0, t1 = times[0], times[-1]
    picks = []
    for k in range(FRAMES_PER_RUN):
        t = t0 + (k + 0.5) * (t1 - t0) / FRAMES_PER_RUN
        i = bisect.bisect_left(times, t)
        if i > 0 and (i == n or t - times[i - 1] <= times[i] - t):
            i -= 1
        picks.append(i)
    if len(set(picks)) != FRAMES_PER_RUN:
        raise SystemExit("degenerate MS1 frame selection (duplicate picks)")
    return [ms1[i] for i in picks]


def http_get_small(url: str, start: int, end: int) -> bytes:
    for attempt in range(1, 8):
        proc = subprocess.run(
            ["curl", "-sS", "-fL", "--connect-timeout", "60", "--max-time", "120",
             "-r", f"{start}-{end}", url],
            capture_output=True,
        )
        if proc.returncode == 0 and len(proc.stdout) == end - start + 1:
            return proc.stdout
        log(f"small range retry {attempt}: rc={proc.returncode} got={len(proc.stdout)} err={proc.stderr.decode(errors='replace').strip()[:200]}")
        time.sleep(5 * attempt)
    raise SystemExit(f"failed to fetch bytes {start}-{end} of {url}")


def check_local_header(url: str, lho: int, name: str, data_off: int, csize: int,
                       usize: int, crc: str) -> None:
    raw = http_get_small(url, lho, lho + 511)
    sig, ver, flags, method, mtime, mdate, hcrc, hcsize, husize, nl, el = struct.unpack_from("<4s5H3I2H", raw, 0)
    hname = raw[30 : 30 + nl].decode("cp437")
    problems = []
    if sig != b"PK\x03\x04":
        problems.append("bad local header signature")
    if hname != name:
        problems.append(f"member name {hname!r}")
    if method != 8:
        problems.append(f"method {method}")
    if flags & 0x0009:
        problems.append(f"flags {flags:#x} (encrypted or data descriptor)")
    if lho + 30 + nl + el != data_off:
        problems.append(f"data offset {lho + 30 + nl + el} != pinned {data_off}")
    if (f"{hcrc:08x}", hcsize, husize) != (crc, csize, usize):
        problems.append(f"crc/sizes {hcrc:08x}/{hcsize}/{husize} != pinned {crc}/{csize}/{usize}")
    if problems:
        raise SystemExit(f"{name}: local header mismatch: {'; '.join(problems)}")


def stream_range(url: str, start: int, end: int, sink, header_dir: Path) -> None:
    """Feed bytes [start, end] of url into sink(chunk), resuming on failure."""
    pos = start
    restarts = 0
    hdr = header_dir / "range.headers"
    while pos <= end:
        req_start = pos
        cmd = ["curl", "-sS", "-fL", "--connect-timeout", "60",
               "--speed-limit", "1024", "--speed-time", "120",
               "--dump-header", str(hdr), "-r", f"{req_start}-{end}", url]
        proc = subprocess.Popen(cmd, stdout=subprocess.PIPE)
        assert proc.stdout is not None
        while True:
            chunk = proc.stdout.read(CHUNK)
            if not chunk:
                break
            if pos + len(chunk) > end + 1:
                proc.kill()
                raise SystemExit("server returned more bytes than the requested range")
            sink(chunk)
            pos += len(chunk)
        rc = proc.wait()
        if pos > req_start:
            text = hdr.read_text(encoding="iso-8859-1") if hdr.exists() else ""
            final = [part for part in re.split(r"(?=^HTTP/)", text, flags=re.M) if part.strip()]
            final_text = final[-1] if final else ""
            status = re.search(r"^HTTP/\S+\s+(\d+)", final_text, flags=re.M)
            crange = re.search(r"^Content-Range:\s*bytes\s+(\d+)-(\d+)/(\d+)", final_text, flags=re.M | re.I)
            if not status or status.group(1) != "206" or not crange or int(crange.group(1)) != req_start:
                raise SystemExit(f"range request {req_start}-{end} not honored (status={status and status.group(1)} range={crange and crange.groups()}); bytes already consumed are untrustworthy")
        if pos > end:
            if rc != 0:
                log(f"curl rc={rc} after delivering the complete range; continuing")
            break
        restarts += 1
        if restarts > MAX_RESTARTS:
            raise SystemExit(f"too many restarts streaming {url} at byte {pos}")
        delay = min(60, 5 * restarts)
        log(f"curl rc={rc} at byte {pos} of {end}; resuming in {delay}s (restart {restarts})")
        time.sleep(delay)


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        while block := fh.read(8 << 20):
            h.update(block)
    return h.hexdigest()


def read_tdf(path: Path):
    """Return (GlobalMetadata dict, frame rows ordered by TimsId).
    Row: (Id, TimsId, NumScans, NumPeaks, MsMsType, Time, MaxIntensity, SummedIntensities)."""
    con = sqlite3.connect(f"file:{path}?mode=ro&immutable=1", uri=True)
    try:
        meta = dict(con.execute("SELECT Key, Value FROM GlobalMetadata"))
        frames = con.execute(
            "SELECT Id, TimsId, NumScans, NumPeaks, MsMsType, Time, MaxIntensity, SummedIntensities "
            "FROM Frames ORDER BY TimsId"
        ).fetchall()
    finally:
        con.close()
    return meta, frames


def check_meta(meta: dict, frames: list[tuple], label: str) -> None:
    for key, value in GLOBAL_PINS.items():
        if meta.get(key) != value:
            raise SystemExit(f"{label}: GlobalMetadata {key}={meta.get(key)!r} != pinned {value!r}")
    bad = [f[0] for f in frames if f[2] != NUM_SCANS]
    if bad:
        raise SystemExit(f"{label}: {len(bad)} frames with NumScans != {NUM_SCANS} (first {bad[0]})")
    types = {f[4] for f in frames}
    if not types <= {0, 8}:
        raise SystemExit(f"{label}: unexpected MsMsType values {sorted(types)}")


def scale_and_overflow(frames: list[tuple], selected_blobs: list[tuple[tuple, bytes]], label: str):
    """Decode the selected blobs, derive k and prove u16 fits for every MS1 frame.
    Returns (k, worst MaxIntensity, raw bound, decoded intensity arrays by frame id)."""
    decoded = []
    arrays = {}
    for f, blob in selected_blobs:
        intens, _ = tdf_intensity.decode_frame(blob, f[2], DIGITIZER)
        if len(intens) != f[3]:
            raise SystemExit(f"{label} frame {f[0]}: decoded {len(intens)} peaks != NumPeaks {f[3]}")
        decoded.append((f[0], f[7], f[6], sum(intens), max(intens)))
        arrays[f[0]] = intens
    k = tdf_intensity.derive_scale(decoded)
    worst, bound = tdf_intensity.check_overflow([(f[0], f[6]) for f in frames if f[4] == 0], k)
    return k, worst, bound, arrays


def validate_existing(out_dir: Path, run: dict) -> bool:
    marker = out_dir / "extract_ok.json"
    if not marker.is_file():
        return False
    try:
        info = json.loads(marker.read_text())
        tdf = out_dir / "analysis.tdf"
        if info.get("frames_per_run") != FRAMES_PER_RUN:
            return False
        if tdf.stat().st_size != run["tdf_usize"] or sha256_file(tdf) != info["analysis_tdf_sha256"]:
            return False
        for fr in info["frames"]:
            blob = (out_dir / fr["blob_file"]).read_bytes()
            if len(blob) != fr["blob_size"] or sha256_bytes(blob) != fr["sha256"]:
                return False
    except (OSError, KeyError, ValueError):
        return False
    return True


class FrameCollector:
    """Consume the inflated tdf_bin stream sequentially and keep the verbatim
    blobs of the target frames.  targets: sorted (start, stop, frame) where
    [start, stop) is the frame's region up to the next frame's TimsId."""

    def __init__(self, targets: list[tuple]):
        self.targets = targets
        self.ti = 0
        self.upos = 0
        self.crc = 0
        self.buf = bytearray()
        self.blobs: list[tuple[int, tuple, bytes]] = []

    def _finish(self, start: int, frame: tuple, region: bytes) -> None:
        if len(region) < 12:
            raise SystemExit(f"frame {frame[0]}: region too short")
        size, nscans = struct.unpack_from("<II", region, 0)
        if not (12 <= size <= len(region)):
            raise SystemExit(f"frame {frame[0]}: blob size {size} outside region {len(region)}")
        if nscans != frame[2] or region[8:12] != ZSTD_MAGIC:
            raise SystemExit(f"frame {frame[0]}: bad blob header (nscans={nscans})")
        if any(region[size:]):
            raise SystemExit(f"frame {frame[0]}: non-zero bytes between blob end and next TimsId")
        self.blobs.append((start, frame, bytes(region[:size])))

    def consume(self, data: bytes) -> None:
        base = self.upos
        self.crc = zlib.crc32(data, self.crc) & 0xFFFFFFFF
        end = base + len(data)
        while self.ti < len(self.targets):
            start, stop, frame = self.targets[self.ti]
            if start >= end:
                break
            lo = max(start, base)
            hi = min(stop, end)
            if hi > lo:
                self.buf += data[lo - base : hi - base]
            if stop <= end:
                self._finish(start, frame, bytes(self.buf))
                self.buf = bytearray()
                self.ti += 1
            else:
                break
        self.upos = end


def fetch(run: dict, out_dir: Path) -> None:
    name = run["run_zip"]
    url = BASE_URL + name
    if validate_existing(out_dir, run):
        log(f"cache_hit run={name}")
        return
    out_dir.mkdir(parents=True, exist_ok=True)
    for stale in out_dir.glob("*"):
        if stale.is_file():
            stale.unlink()
    (out_dir / "frames").mkdir(exist_ok=True)
    for stale in (out_dir / "frames").glob("*"):
        stale.unlink()

    check_local_header(url, run["tdf_lho"], run["tdf_member"], run["tdf_data_off"],
                       run["tdf_csize"], run["tdf_usize"], run["tdf_crc32"])
    check_local_header(url, run["bin_lho"], run["bin_member"], run["bin_data_off"],
                       run["bin_csize"], run["bin_usize"], run["bin_crc32"])
    log(f"local headers ok run={name}")

    # analysis.tdf
    tdf_part = out_dir / "analysis.tdf.part"
    inflater = zlib.decompressobj(-zlib.MAX_WBITS)
    state = {"crc": 0, "n": 0}
    with tdf_part.open("wb") as fh:
        def tdf_sink(chunk: bytes) -> None:
            data = inflater.decompress(chunk)
            fh.write(data)
            state["crc"] = zlib.crc32(data, state["crc"])
            state["n"] += len(data)
        stream_range(url, run["tdf_data_off"], run["tdf_data_off"] + run["tdf_csize"] - 1, tdf_sink, out_dir)
        tail = inflater.flush()
        fh.write(tail)
        state["crc"] = zlib.crc32(tail, state["crc"])
        state["n"] += len(tail)
    if not inflater.eof or inflater.unused_data:
        raise SystemExit("analysis.tdf DEFLATE stream did not end at the member boundary")
    if state["n"] != run["tdf_usize"] or f"{state['crc'] & 0xffffffff:08x}" != run["tdf_crc32"]:
        raise SystemExit(f"analysis.tdf size/crc mismatch: {state['n']} {state['crc'] & 0xffffffff:08x}")
    tdf_path = out_dir / "analysis.tdf"
    tdf_part.rename(tdf_path)
    log(f"analysis.tdf ok run={name} bytes={state['n']} crc32={run['tdf_crc32']}")

    meta, frames = read_tdf(tdf_path)
    check_meta(meta, frames, name)
    ms1_max = max(f[6] for f in frames if f[4] == 0)
    log(f"run={name} MS1 frames={sum(1 for f in frames if f[4] == 0)} max MS1 MaxIntensity={ms1_max}")
    selected = select_ms1(frames)
    next_tims = {}
    for i, f in enumerate(frames):
        next_tims[f[0]] = frames[i + 1][1] if i + 1 < len(frames) else run["bin_usize"]
    targets = sorted(((f[1], next_tims[f[0]], f) for f in selected), key=lambda t: t[0])
    log(f"selected {len(targets)} MS1 frames run={name} first_ids={[t[2][0] for t in targets[:8]]}")

    # analysis.tdf_bin
    inflater = zlib.decompressobj(-zlib.MAX_WBITS)
    collector = FrameCollector(targets)
    last_log = [time.time()]

    def bin_sink(chunk: bytes) -> None:
        collector.consume(inflater.decompress(chunk))
        if time.time() - last_log[0] > 60:
            log(f"  tdf_bin inflated {collector.upos}/{run['bin_usize']} frames_kept={len(collector.blobs)}")
            last_log[0] = time.time()

    stream_range(url, run["bin_data_off"], run["bin_data_off"] + run["bin_csize"] - 1, bin_sink, out_dir)
    collector.consume(inflater.flush())
    if not inflater.eof or inflater.unused_data:
        raise SystemExit("analysis.tdf_bin DEFLATE stream did not end at the member boundary")
    if collector.upos != run["bin_usize"] or f"{collector.crc:08x}" != run["bin_crc32"]:
        raise SystemExit(f"analysis.tdf_bin size/crc mismatch: {collector.upos} {collector.crc:08x}")
    if len(collector.blobs) != len(targets):
        raise SystemExit(f"kept {len(collector.blobs)} of {len(targets)} frames")

    k, worst, bound, _ = scale_and_overflow(frames, [(f, b) for _, f, b in collector.blobs], name)
    log(f"intensity scale run={name} k={k:.6f} worst MS1 MaxIntensity={worst} raw bound={bound:.0f} (< 65536)")

    done = []
    for start, frame, blob in collector.blobs:
        fname = f"frames/frame_{frame[0]:05d}.tdfblob"
        (out_dir / fname).write_bytes(blob)
        done.append({
            "frame_id": frame[0], "tims_id": start, "blob_size": len(blob),
            "num_scans": frame[2], "num_peaks": frame[3], "time_s": frame[5],
            "blob_file": fname, "sha256": sha256_bytes(blob),
        })
    info = {
        "run_zip": name,
        "url": url,
        "zip_bytes": run["zip_bytes"],
        "analysis_tdf_bytes": run["tdf_usize"],
        "analysis_tdf_crc32": run["tdf_crc32"],
        "analysis_tdf_sha256": sha256_file(tdf_path),
        "analysis_tdf_bin_bytes": run["bin_usize"],
        "analysis_tdf_bin_crc32": run["bin_crc32"],
        "frames_per_run": FRAMES_PER_RUN,
        "intensity_scale_k": k,
        "ms1_max_intensity": worst,
        "ms1_raw_upper_bound": bound,
        "frames": sorted(done, key=lambda d: d["frame_id"]),
    }
    (out_dir / "range.headers").unlink(missing_ok=True)
    marker_part = out_dir / "extract_ok.json.part"
    marker_part.write_text(json.dumps(info, indent=1) + "\n")
    marker_part.rename(out_dir / "extract_ok.json")
    kept = sum(d["blob_size"] for d in done)
    log(f"run ok {name} tdf_bin crc32={run['bin_crc32']} frames={len(done)} blob_bytes={kept}")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--runs", type=Path, required=True)
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--only", default="")
    args = ap.parse_args()
    runs = load_runs(args.runs)
    for name, run in runs.items():
        if args.only and args.only != name:
            continue
        fetch(run, args.out / name.removesuffix(".d.zip"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
