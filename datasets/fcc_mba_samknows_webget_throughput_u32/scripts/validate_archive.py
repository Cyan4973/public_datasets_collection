#!/usr/bin/env python3
"""Stream-validate the FCC MBA raw monthly tar.gz without extracting it.

* decompresses the whole archive (pigz/gzip, so the gzip CRC and length
  trailer are checked) and walks every tar member;
* writes the complete member list (name, size) to a TSV;
* requires the target member (202301/curr_webget.csv) with the documented
  header, and scans all its rows: bytes_sec on kept rows (successes>0,
  failures==0) must be printed as an unsigned decimal integer fitting uint32;
* writes a JSON marker only when everything passes.
"""
from __future__ import annotations

import argparse
import collections
import csv
import io
import json
import re
import shutil
import subprocess
import sys
import tarfile

REQUIRED_COLUMNS = ["unit_id", "dtime", "target", "bytes_sec", "successes", "failures"]
INT_RE = re.compile(r"^[0-9]+$")



class _RawMember(io.RawIOBase):
    """Non-seekable raw adapter so TextIOWrapper can read a streamed tar member."""

    def __init__(self, fh):
        self._fh = fh

    def readable(self):
        return True

    def readinto(self, buf):
        data = self._fh.read(len(buf))
        n = len(data)
        buf[:n] = data
        return n


def open_member_text(fh):
    return io.TextIOWrapper(io.BufferedReader(_RawMember(fh), 1 << 20), encoding="utf-8", newline="")

def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--archive", required=True)
    ap.add_argument("--member", required=True)
    ap.add_argument("--members-out", required=True)
    ap.add_argument("--marker", required=True)
    ap.add_argument("--archive-bytes", type=int, required=True)
    ap.add_argument("--archive-sha256", required=True)
    args = ap.parse_args()

    tool = shutil.which("pigz") or shutil.which("gzip")
    if not tool:
        raise SystemExit("FATAL: neither pigz nor gzip found")
    proc = subprocess.Popen([tool, "-dc", args.archive], stdout=subprocess.PIPE, bufsize=1 << 20)
    members: list[tuple[str, int]] = []
    found = False
    header: list[str] = []
    stats = collections.Counter()
    unit_kept: collections.Counter[str] = collections.Counter()
    bad_examples: list[str] = []
    with tarfile.open(fileobj=proc.stdout, mode="r|") as tar:
        for info in tar:
            members.append((info.name, info.size))
            print(f"member {info.name} size={info.size}", flush=True)
            if info.name != args.member or not info.isfile():
                continue
            found = True
            fh = tar.extractfile(info)
            text = open_member_text(fh)
            reader = csv.reader(text)
            header = next(reader)
            print("webget_header " + ",".join(header), flush=True)
            missing = [c for c in REQUIRED_COLUMNS if c not in header]
            if missing:
                raise SystemExit(f"FATAL: {args.member} lacks columns {missing}; header={header}")
            iu, ib = header.index("unit_id"), header.index("bytes_sec")
            isu, ifa = header.index("successes"), header.index("failures")
            width = len(header)
            for row in reader:
                stats["rows"] += 1
                if len(row) != width:
                    stats["malformed_width"] += 1
                    continue
                s, f = row[isu], row[ifa]
                if not (INT_RE.match(s) and INT_RE.match(f)):
                    stats["malformed_success_fields"] += 1
                    continue
                if int(s) <= 0 or int(f) != 0:
                    stats["not_success"] += 1
                    continue
                b = row[ib]
                if b == "":
                    stats["kept_empty_bytes_sec"] += 1
                    continue
                if not INT_RE.match(b) or int(b) > 0xFFFFFFFF:
                    stats["kept_non_integer_or_overflow_bytes_sec"] += 1
                    if len(bad_examples) < 10:
                        bad_examples.append(b)
                    continue
                stats["kept"] += 1
                unit_kept[row[iu]] += 1
    rc = proc.wait()
    if rc != 0:
        raise SystemExit(f"FATAL: decompressor exited {rc} (corrupt or truncated gzip stream)")

    with open(args.members_out, "w", encoding="utf-8") as out:
        out.write("name\tsize\n")
        for name, size in members:
            out.write(f"{name}\t{size}\n")
    print(f"member_count={len(members)}")
    if not found:
        names = [n for n, _ in members]
        raise SystemExit(
            f"FATAL: member {args.member} not present in archive; members={names}. "
            "Fallback per screener: curr_httpgetmt.csv bytes_sec under a renamed id."
        )
    eligible = sorted(n for n in unit_kept.values() if n >= 1000)
    summary = {
        "ok": False,
        "archive_bytes": args.archive_bytes,
        "archive_sha256": args.archive_sha256,
        "member": args.member,
        "member_count": len(members),
        "header": header,
        "stats": dict(stats),
        "units_with_kept_rows": len(unit_kept),
        "units_with_at_least_1000_kept": len(eligible),
        "median_kept_rows_eligible_units": eligible[len(eligible) // 2] if eligible else 0,
        "non_integer_examples": bad_examples,
    }
    print(json.dumps(summary, indent=1))
    if stats["kept_non_integer_or_overflow_bytes_sec"]:
        raise SystemExit("FATAL: bytes_sec is not an unsigned integer on kept rows; uint32 recipe invalid")
    if stats["kept"] < 100000 or len(eligible) < 20:
        raise SystemExit("FATAL: curr_webget.csv too thin for this recipe")
    summary["ok"] = True
    with open(args.marker, "w", encoding="utf-8") as out:
        json.dump(summary, out, indent=1)
    print("archive_validation=ok")
    return 0


if __name__ == "__main__":
    sys.exit(main())
