"""Metadata-only discovery for aws_ideam_munchique_sigmet_sqi_u8.

Resolves sources.tsv; not run by download.sh, build.sh or verify.sh.
Network I/O goes through curl (subprocess); only listings, 12 KiB range
requests (the two IRIS header records) and HEADs are issued.

Selection:
  * target dates every STRIDE days from FIRST_DAY to LAST_DAY; the target hour
    cycles through 00, 06, 12, 18 UTC with the target index, so the diurnal
    cycle is sampled evenly;
  * for each target, list l2_data/YYYY/MM/DD/Munchique/, take the files of
    the target hour (CEMyymmddHH*) of at least MIN_PROBE_SIZE bytes in time
    order and range-fetch the first 12288 bytes of up to MAX_PROBES_PER_HOUR
    of them; the first
    file whose header matches the pinned PRECA configuration
    (scripts/iris_raw.py PINNED via header_matches) is chosen;
  * if the target hour has none, the following hours are tried, then the
    following days, up to FALLBACK_DAYS days later (so picks stay inside
    their stride window); otherwise the target is recorded as missing;
  * the chosen object is HEADed for its size, ETag (single-part MD5) and S3
    version id.
"""
import datetime as dt
import os
import re
import subprocess
import sys
import urllib.parse  # quoting only; all network I/O is curl

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import iris_raw as ir  # noqa: E402

BASE = "https://s3-radaresideam.s3.amazonaws.com"
UA = "openzl-public-datasets-ideam-sqi-discover/1.0"
FIRST_DAY = dt.date(2022, 5, 1)
LAST_DAY = dt.date(2026, 10, 31)
STRIDE = 10
FALLBACK_DAYS = 4
HOURS = (0, 6, 12, 18)
# Probe-cost limits only (the header check stays authoritative): PRECA volumes
# observed 2022-2026 are 2.4-5.6 MB, the SURVP/PRECB/PRECC files that share
# the directory are mostly smaller; within an hour that runs PRECA, PRECA is
# among the first three large files.
MIN_PROBE_SIZE = 1_800_000
MAX_PROBES_PER_HOUR = 3


def curl(args, binary=False):
    for attempt in range(6):
        p = subprocess.run(["curl", "--globoff", "--silent", "--show-error", "--fail",
                            "--max-time", "120", "--user-agent", UA] + args, capture_output=True)
        if p.returncode == 0:
            return p.stdout if binary else p.stdout.decode("utf-8", "replace")
    raise RuntimeError(f"curl failed: {args} {p.stderr[-300:]!r}")


def list_prefix(prefix):
    out = []
    token = None
    while True:
        url = f"{BASE}/?list-type=2&prefix={prefix}"
        if token:
            url += "&continuation-token=" + urllib.parse.quote(token, safe="")
        x = curl([url])
        if "<ListBucketResult" not in x:
            raise RuntimeError(f"bad listing for {prefix}")
        out += [(k, int(s)) for k, s in re.findall(r"<Key>(.*?)</Key>.*?<Size>(\d+)</Size>", x)]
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


def find_preca(day, hour, log):
    for d in range(FALLBACK_DAYS + 1):
        day2 = day + dt.timedelta(days=d)
        if day2 > LAST_DAY:
            return None
        hours = range(hour, 24) if d == 0 else range(0, 24)
        day_keys = None
        for hh in hours:
            if day_keys is None:
                day_keys = list_prefix(f"l2_data/{day2:%Y/%m/%d}/Munchique/")
                if not day_keys:
                    log.write(f"{day2}\tno Munchique files\n")
                    break
            stem = f"CEM{day2:%y%m%d}{hh:02d}"
            cands = sorted((k, s) for k, s in day_keys
                           if k.rsplit("/", 1)[-1].startswith(stem) and s >= MIN_PROBE_SIZE)
            for key, size in cands[:MAX_PROBES_PER_HOUR]:
                b = curl(["--range", f"0-{2 * ir.REC - 1}", f"{BASE}/{key}"], binary=True)
                try:
                    h = ir.parse_headers(b)
                except ValueError as e:
                    log.write(f"{key}\theader error {e}\n")
                    continue
                if h["task"] != "PRECA":
                    continue
                ok, why = ir.header_matches(h, size)
                log.write(f"{key}\tPRECA\t{'ok' if ok else 'reject ' + why}\n")
                if ok:
                    return key, h
    return None


def main():
    out_dir = sys.argv[1] if len(sys.argv) > 1 else os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    rows = []
    misses = []
    with open(os.path.join(out_dir, "discover_log.tsv"), "w", buffering=1) as log:
        k = 0
        day = FIRST_DAY
        while day <= LAST_DAY:
            hour = HOURS[k % len(HOURS)]
            got = find_preca(day, hour, log)
            if got is None:
                misses.append(f"{day}T{hour:02d}")
                print(f"miss {day} {hour:02d}", flush=True)
            else:
                key, h = got
                size, etag, vid = head(key)
                if "-" in etag or not re.fullmatch(r"[0-9a-f]{32}", etag):
                    raise RuntimeError(f"non-MD5 ETag for {key}: {etag}")
                y, mo, dd, sec = h["volume_start"]
                vt = f"{y:04d}-{mo:02d}-{dd:02d}T{sec // 3600:02d}:{sec // 60 % 60:02d}:{sec % 60:02d}"
                url = f"{BASE}/{key}?versionId={vid}" if vid else f"{BASE}/{key}"
                rows.append((f"{day}T{hour:02d}", vt, key, str(size), etag, vid, url))
                print(f"pick {day} {hour:02d} {key} {size}", flush=True)
            k += 1
            day += dt.timedelta(days=STRIDE)
    with open(os.path.join(out_dir, "sources.tsv.new"), "w") as f:
        f.write("target\tvolume_start_utc\tkey\tsize_bytes\tmd5\tversion_id\turl\n")
        for r in rows:
            f.write("\t".join(r) + "\n")
    with open(os.path.join(out_dir, "discover_misses.txt"), "w") as f:
        f.write("\n".join(misses) + ("\n" if misses else ""))
    print(f"targets={k} picked={len(rows)} missed={len(misses)} bytes={sum(int(r[3]) for r in rows)}")


if __name__ == "__main__":
    main()
