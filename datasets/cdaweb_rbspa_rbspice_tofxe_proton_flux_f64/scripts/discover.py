#!/usr/bin/env python3
"""Author-time discovery for cdaweb_rbspa_rbspice_tofxe_proton_flux_f64.

Not part of the download/build/verify path. Called by discover.sh after it has
saved the HelioCloud S3 ListObjectsV2 pages of the RBSP-A RBSPICE L2 TOFxEH
holdings for 2014 and 2015.

  select <listing_dir> <out_sources.tsv> <cache_dir>

For a fixed grid of calendar days inside the instrument-configuration window
(WINDOW_START..WINDOW_END, every STEP days from WINDOW_START) the tool takes
the listed daily file and checks its configuration with HTTP range reads
(curl): header (MaxRec, schema), the Duration and Sector variables (every
record) and the FPDU_Energy table. A grid day that fails is replaced by the
next listed day (up to MAX_SHIFT days later, never past the next grid day).
The accepted days are pinned with key, size, ETag, LastModified and FPDU
record count in sources.tsv.

Configuration (the "12-sector" TOFxE mode used from 2014-11-13 to 2015-08):
  * Sector values are exactly the 12 sectors {0, 3, ..., 33} (every third of
    the 36 spin sectors);
  * every Duration (accumulation time) lies in [0.430, 0.460] s;
  * FPDU_Energy equals the pinned 6 x 14 table (SHA-256 ENERGY_SHA256);
  * FPDU is CDF_DOUBLE [6,14], GZIP, with the same record count as Duration
    and Sector;
  * at most QUALITY_MAX_FLAGGED (1%) of the records carry a non-zero
    FPDU_Quality flag (added after the first build: the v1.2.9-00 files of
    2014-11-15, 2015-01-02 and 2015-02-07 flag every cell of every record with
    quality 10 = VALIDMAX, so the record policy dropped those days whole).
"""

from __future__ import annotations

import array
import datetime
import hashlib
import re
import subprocess
import sys
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
import cdfread  # noqa: E402

BUCKET = "https://gov-nasa-hdrl-data1.s3.amazonaws.com/"
PREFIX = "spdf/cdaweb/data/rbsp/rbspa/l2/rbspice/tofxeh/"
KEY_RE = re.compile(r"^spdf/cdaweb/data/rbsp/rbspa/l2/rbspice/tofxeh/(\d{4})/"
                    r"rbsp-a-rbspice_lev-2_tofxeh_(\d{8})_v1\.2\.9-(\d\d)\.cdf$")
WINDOW_START = datetime.date(2014, 11, 15)
WINDOW_END = datetime.date(2015, 8, 5)
STEP = 12
MAX_SHIFT = 11  # up to the day before the next grid day
SECTORS = set(range(0, 36, 3))
DUR_MIN, DUR_MAX = 0.430, 0.460
ENERGY_SHA256 = "a097daba1dd0679f1e55bd7abf258a1a5af19344d4c9ef15729a4877c6657e77"
QUALITY_MAX_FLAGGED = 0.01
BLOCK = 65536
HEADER = ["date", "key", "size_bytes", "etag", "last_modified", "fpdu_records"]


class RangeFile:
    """Read-only bytes-like view of a remote object, fetched in cached blocks
    with curl range requests."""

    def __init__(self, url: str, size: int, cache: Path):
        self.url, self.size, self.cache = url, size, cache
        cache.mkdir(parents=True, exist_ok=True)
        self.mem: dict[int, bytes] = {}

    def __len__(self) -> int:
        return self.size

    def _blk(self, i: int) -> bytes:
        if i in self.mem:
            return self.mem[i]
        p = self.cache / f"{i:06d}.blk"
        a, b = i * BLOCK, min(self.size, (i + 1) * BLOCK) - 1
        if not p.is_file() or p.stat().st_size != b - a + 1:
            out = subprocess.run(["curl", "-fsS", "--retry", "5", "--max-time", "120",
                                  "-r", f"{a}-{b}", self.url],
                                 capture_output=True, check=True).stdout
            if len(out) != b - a + 1:
                raise RuntimeError(f"short range read {a}-{b} of {self.url}")
            p.write_bytes(out)
        self.mem[i] = p.read_bytes()
        return self.mem[i]

    def __getitem__(self, sl):
        if isinstance(sl, int):
            return self[sl:sl + 1][0]
        a, b = sl.start or 0, min(sl.stop, self.size)
        if b <= a:
            return b""
        first = a // BLOCK
        buf = b"".join(self._blk(i) for i in range(first, (b - 1) // BLOCK + 1))
        return buf[a - first * BLOCK:b - first * BLOCK]


def parse_listing(listing_dir: Path) -> dict[str, dict]:
    days: dict[str, dict] = {}
    for f in sorted(listing_dir.glob("*.xml")):
        t = f.read_text()
        if "<IsTruncated>true</IsTruncated>" in t and "NextContinuationToken" not in t:
            raise SystemExit(f"{f}: truncated listing without continuation token")
        for c in re.findall(r"<Contents>(.*?)</Contents>", t, re.S):
            def g(tag: str) -> str:
                return re.search(f"<{tag}>(.*?)</{tag}>", c, re.S).group(1)
            key = g("Key")
            m = KEY_RE.match(key)
            if not m:
                print(f"note: unexpected key ignored: {key}")
                continue
            d = m.group(2)
            if d in days:
                raise SystemExit(f"two versions listed for {d}")
            days[d] = {"date": d, "key": key, "size_bytes": int(g("Size")),
                       "etag": g("ETag").replace("&quot;", "").strip('"'),
                       "last_modified": g("LastModified")}
    return days


def classify(row: dict, cache: Path) -> tuple[bool, str, int]:
    rf = RangeFile(BUCKET + row["key"], row["size_bytes"], cache / row["date"])
    cdf = cdfread.CDF(rf, check_md5=False, partial=True)
    cdf.limit = cdf.eof
    if cdf.eof + 16 != row["size_bytes"]:
        return False, f"eof {cdf.eof} + 16 != size", 0
    f = cdf.zvars.get("FPDU")
    if f is None or f.data_type != 45 or f.dims != [6, 14] or not f.compressed:
        return False, "FPDU schema", 0
    nrec = f.max_rec + 1

    def arr(name: str, code: str) -> array.array:
        a = array.array(code)
        a.frombytes(cdf.read_raw(name))
        if cdf.endian != (">" if sys.byteorder == "big" else "<"):
            a.byteswap()
        return a

    dur = arr("Duration", "d")
    sec = arr("Sector", "I")
    if len(dur) != nrec or len(sec) != nrec:
        return False, "record count mismatch", nrec
    if set(sec) != SECTORS:
        return False, f"sectors {sorted(set(sec))[:8]}...", nrec
    if min(dur) < DUR_MIN or max(dur) > DUR_MAX:
        return False, f"duration {min(dur):.4f}..{max(dur):.4f}", nrec
    esha = hashlib.sha256(cdf.read_raw("FPDU_Energy")).hexdigest()
    if esha != ENERGY_SHA256:
        return False, f"energy table {esha[:12]}", nrec
    q = arr("FPDU_Quality", "h")
    if len(q) != nrec * 84:
        return False, "FPDU_Quality record count mismatch", nrec
    flagged = sum(1 for i in range(0, len(q), 84) if any(q[i:i + 84]))
    if flagged > QUALITY_MAX_FLAGGED * nrec:
        return False, f"quality: {flagged}/{nrec} records flagged (values {sorted(set(q))})", nrec
    return True, f"ok duration {min(dur):.4f}..{max(dur):.4f} flagged={flagged}", nrec


def cmd_select(listing_dir: Path, out: Path, cache: Path) -> None:
    days = parse_listing(listing_dir)
    chosen = []
    g = WINDOW_START
    while g <= WINDOW_END:
        nxt = g + datetime.timedelta(days=STEP)
        for s in range(MAX_SHIFT + 1):
            d = g + datetime.timedelta(days=s)
            if d >= nxt or d > WINDOW_END:
                break
            key = d.strftime("%Y%m%d")
            if key not in days:
                print(f"{key}: not listed")
                continue
            ok, why, nrec = classify(days[key], cache)
            print(f"{key}: {why} records={nrec}", flush=True)
            if ok:
                chosen.append(dict(days[key], fpdu_records=nrec))
                break
        else:
            print(f"grid day {g}: no qualifying day within {MAX_SHIFT} days")
        g = nxt
    with open(out, "w") as fh:
        fh.write("\t".join(HEADER) + "\n")
        for r in chosen:
            fh.write("\t".join(str(r[h]) for h in HEADER) + "\n")
    tot_rec = sum(r["fpdu_records"] for r in chosen)
    print(f"selected {len(chosen)} days, {sum(r['size_bytes'] for r in chosen)} download bytes, "
          f"{tot_rec} records, {tot_rec * 84 * 8} FPDU bytes")


if __name__ == "__main__":
    if len(sys.argv) == 5 and sys.argv[1] == "select":
        cmd_select(Path(sys.argv[2]), Path(sys.argv[3]), Path(sys.argv[4]))
    else:
        raise SystemExit(__doc__)
