#!/usr/bin/env python3
"""Payload validation for the GeoNet benchmark event-metadata CSVs.

  validate <file> <size> <etag>   -> exit 0 if the file is the pinned object
  inventory <download_dir> <pins> -> TSV (year, file, bytes, sha256, etag, rows)

The S3 ETags of these objects are multipart ETags ("<md5>-<parts>"), computed
as md5(concat(md5(part_i))) over 8 MiB parts (part counts equal
ceil(size / 8 MiB) for all 13 objects). Recomputing that locally checks the
full content against the pinned listing, not just the size.
"""
import hashlib
import sys
from pathlib import Path

PART = 8 * 1024 * 1024
HEADER = (
    "source_id,source_earth_model,source_method,source_origin_time,source_latitude_deg,"
    "source_longitude_deg,source_depth_km,source_origin_time_uncertainty_s,"
    "source_latitude_uncertainty_km,source_longitude_uncertainty_km,source_depth_uncertainty_km,"
    "source_rms_s,source_azimuthal_gap_deg,source_horizontal_uncertainty_km,source_type,"
    "source_eval_mode,source_eval_status,source_magnitude,source_magnitude_type,"
    "source_magnitude_uncertainty,source_mt_scalar_moment_Nm,source_mt_Nm,source_mt_method_detail,"
    "source_mechanism_strike_dip_rake,source_moment_magnitude,source_centroid_depth_km,"
    "source_double_couple_percentage,station_network_code,station_code,station_location_code,"
    "station_channels,station_channel_azimuths_deg,station_channel_dips_deg,"
    "station_channel_elevations_m,station_channel_local_depths_m,station_component_order,"
    "station_latitude_deg,station_longitude_deg,station_elevation_m,path_ep_distance_deg,"
    "path_azimuth_deg,path_residual_P_s,path_residual_S_s,path_travel_time_P_s,path_travel_time_S_s,"
    "trace_name,trace_start_time,trace_sampling_rate_Hz,trace_dt_s,trace_npts,trace_P_channel,"
    "trace_P_waveform_filter,trace_P_arrival_time,trace_P_arrival_sample,trace_P_status,"
    "trace_S_channel,trace_S_waveform_filter,trace_S_arrival_time,trace_S_arrival_sample,"
    "trace_S_status,trace_ch1_snr_db,trace_ch2_snr_db,trace_ch3_snr_db"
)


def hashes(path: Path):
    """Return (multipart_etag, sha256_hex, newline_count, last_byte)."""
    sha = hashlib.sha256()
    part_md5s = []
    lines = 0
    last = b""
    with path.open("rb") as fh:
        while True:
            chunk = fh.read(PART)
            if not chunk:
                break
            sha.update(chunk)
            part_md5s.append(hashlib.md5(chunk).digest())
            lines += chunk.count(b"\n")
            last = chunk[-1:]
    if len(part_md5s) == 1:
        etag = part_md5s[0].hex()  # single-part objects carry a plain md5
    else:
        etag = hashlib.md5(b"".join(part_md5s)).hexdigest() + f"-{len(part_md5s)}"
    return etag, sha.hexdigest(), lines, last


def validate(path: Path, size: int, etag: str) -> int:
    actual = path.stat().st_size
    if actual != size:
        print(f"size mismatch {path.name}: {actual} != pinned {size}", file=sys.stderr)
        return 1
    with path.open("rb") as fh:
        head = fh.read(4096)
    first = head.split(b"\n", 1)[0]
    if first != HEADER.encode("ascii"):
        print(f"header mismatch {path.name}: {first[:200]!r}", file=sys.stderr)
        return 1
    got, _sha, lines, last = hashes(path)
    if got != etag:
        print(f"multipart ETag mismatch {path.name}: {got} != pinned {etag}", file=sys.stderr)
        return 1
    if last != b"\n" or lines < 1001:
        print(f"{path.name}: no final newline or fewer than 1000 data rows", file=sys.stderr)
        return 1
    print(lines - 1)
    return 0


def inventory(download_dir: Path, pins: Path) -> int:
    print("year\tfile\tbytes\tsha256\tetag\tdata_lines")
    for line in pins.read_text().splitlines():
        year, _version, size, etag = line.split()
        path = download_dir / f"metadata_events_{year}.csv"
        got, sha, lines, _last = hashes(path)
        if got != etag or path.stat().st_size != int(size):
            print(f"inventory: {path.name} does not match its pin", file=sys.stderr)
            return 1
        print(f"{year}\t{path.name}\t{size}\t{sha}\t{etag}\t{lines - 1}")
    return 0


def main() -> int:
    cmd = sys.argv[1]
    if cmd == "validate":
        return validate(Path(sys.argv[2]), int(sys.argv[3]), sys.argv[4])
    if cmd == "inventory":
        return inventory(Path(sys.argv[2]), Path(sys.argv[3]))
    if cmd == "selftest":
        # multipart ETag self-test on synthetic data: 2 parts + remainder.
        import os
        import tempfile
        data = os.urandom(PART * 2 + 12345)
        with tempfile.NamedTemporaryFile(delete=False) as tf:
            tf.write(data)
        p = Path(tf.name)
        parts = [data[i:i + PART] for i in range(0, len(data), PART)]
        want = hashlib.md5(b"".join(hashlib.md5(x).digest() for x in parts)).hexdigest() + "-3"
        got = hashes(p)[0]
        p.unlink()
        assert got == want, (got, want)
        print("selftest ok")
        return 0
    print(f"unknown command {cmd}", file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main())
