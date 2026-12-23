"""Metadata-only discovery for aws_ideam_santa_elena_eec_cfradial_rhohv_ccorh_i16.

Resolves sources.tsv; never run by download.sh, build.sh or verify.sh.
All network I/O is curl (subprocess): S3 list-type=2 listings restricted to one
hour of file names, 80 KiB range GETs of file prefixes (netCDF header plus the
metadata variables) and HEADs.

Selection:
  * target dates every STRIDE days from FIRST_DAY to LAST_DAY (the span of the
    pinned 0.8 us / 900 Hz / 40-sample EDGE configuration with 49,358,028-byte
    2.0/4.0-degree sweep files); the target hour cycles through 00, 06, 12,
    18 UTC with the target index, so the diurnal cycle is sampled evenly;
  * for each target, list l2_data/YYYY/MM/DD/santa_elena/9100SAN-YYYYMMDD-HH,
    take the 49,358,028-byte files in time order and range-fetch their first
    80 KiB; the first whose header and metadata pass cfradial_pin.check_prefix
    (fixed_angle 2.0 among the other pins) is chosen;
  * if the target hour has none, the following hours are tried, then the next
    days up to FALLBACK_DAYS later (picks stay inside their stride window);
    otherwise the target is recorded as missing;
  * the chosen object is HEADed for size, ETag and S3 version id.
"""
import datetime as dt
import os
import re
import subprocess
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import cfradial_pin as pin  # noqa: E402

BASE = "https://s3-radaresideam.s3.amazonaws.com"
UA = "openzl-public-datasets-ideam-santa-elena-discover/1.0"
FIRST_DAY = dt.date(2023, 12, 1)
LAST_DAY = dt.date(2025, 9, 30)
STRIDE = 7
FALLBACK_DAYS = 3
HOURS = (0, 6, 12, 18)
MAX_PROBES_PER_HOUR = 4
PACE_S = 0.25


def curl(args, binary=False):
    delay = 2.0
    for attempt in range(8):
        time.sleep(PACE_S)
        p = subprocess.run(["curl", "--globoff", "--silent", "--show-error", "--fail", "--location",
                            "--max-time", "120", "--user-agent", UA] + args, capture_output=True)
        out = p.stdout if binary else p.stdout.decode("utf-8", "replace")
        if p.returncode == 0 and (binary or "<Error>" not in out):
            return out
        # S3 SlowDown / 503 / transient: back off exponentially
        time.sleep(delay)
        delay = min(delay * 2, 60)
    raise RuntimeError(f"curl failed: {args} {p.stderr[-300:]!r}")


def list_prefix(prefix):
    out = []
    token = None
    while True:
        url = f"{BASE}/?list-type=2&prefix={prefix}"
        if token:
            from urllib.parse import quote  # quoting only
            url += "&continuation-token=" + quote(token, safe="")
        x = curl([url])
        if "<ListBucketResult" not in x:
            raise RuntimeError(f"bad listing for {prefix}")
        for blk in x.split("<Contents>")[1:]:
            k = re.search(r"<Key>(.*?)</Key>", blk).group(1)
            s = int(re.search(r"<Size>(\d+)</Size>", blk).group(1))
            out.append((k, s))
        m = re.search(r"<NextContinuationToken>(.*?)</NextContinuationToken>", x)
        if "<IsTruncated>true</IsTruncated>" in x and m:
            token = m.group(1)
        else:
            return out


def head(key):
    raw = curl(["--head", f"{BASE}/{key}"])
    hdr = {}
    for line in raw.replace("\r", "").split("\n"):
        if ":" in line:
            k, v = line.split(":", 1)
            hdr[k.strip().lower()] = v.strip()
    return int(hdr["content-length"]), hdr["etag"].strip('"'), hdr.get("x-amz-version-id", "")


def find_sweep(day, hour, log):
    for d in range(FALLBACK_DAYS + 1):
        day2 = day + dt.timedelta(days=d)
        if day2 > LAST_DAY:
            return None
        hours = range(hour, 24) if d == 0 else range(0, 24)
        for hh in hours:
            keys = list_prefix(f"l2_data/{day2:%Y/%m/%d}/santa_elena/9100SAN-{day2:%Y%m%d}-{hh:02d}")
            cands = sorted(k for k, s in keys if s == pin.FILE_SIZE)
            for key in cands[:MAX_PROBES_PER_HOUR]:
                b = curl(["--range", f"0-{pin.META_MAX - 1}", f"{BASE}/{key}"], binary=True)
                try:
                    info = pin.check_prefix(b, pin.FILE_SIZE, key)
                except ValueError as e:
                    log.write(f"{key}\treject\t{e}\n")
                    continue
                log.write(f"{key}\tok\n")
                return key, info
    return None


def main():
    out_dir = sys.argv[1] if len(sys.argv) > 1 else os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    rows, misses = [], []
    with open(os.path.join(out_dir, "discover_log.tsv"), "w", buffering=1) as log:
        k = 0
        day = FIRST_DAY
        while day <= LAST_DAY:
            hour = HOURS[k % len(HOURS)]
            got = find_sweep(day, hour, log)
            if got is None:
                misses.append(f"{day}T{hour:02d}")
                print(f"miss {day} {hour:02d}", flush=True)
            else:
                key, info = got
                size, etag, vid = head(key)
                if size != pin.FILE_SIZE or not re.fullmatch(r"[0-9a-f]{32}(-\d+)?", etag) or not vid:
                    raise RuntimeError(f"unexpected HEAD for {key}: {size} {etag} {vid}")
                (rb, rv), (cb, cv) = info["layout"]["RHOHV"], info["layout"]["CCORH"]
                url = f"{BASE}/{key}?versionId={vid}"
                rows.append((f"{day}T{hour:02d}", info["time_coverage_start"], key, str(size), etag, vid,
                             str(info["meta_len"]), str(rb), str(rv), str(cb), str(cv), url))
                print(f"pick {day} {hour:02d} {key}", flush=True)
            k += 1
            day += dt.timedelta(days=STRIDE)
    with open(os.path.join(out_dir, "sources.tsv.new"), "w") as f:
        f.write("target\tsweep_start_utc\tkey\tsize_bytes\tetag\tversion_id\tmeta_len\t"
                "rhohv_begin\trhohv_vsize\tccorh_begin\tccorh_vsize\turl\n")
        for r in rows:
            f.write("\t".join(r) + "\n")
    with open(os.path.join(out_dir, "discover_misses.txt"), "w") as f:
        f.write("\n".join(misses) + ("\n" if misses else ""))
    print(f"targets={k} picked={len(rows)} missed={len(misses)}")


if __name__ == "__main__":
    main()
