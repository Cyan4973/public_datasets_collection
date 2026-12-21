#!/usr/bin/env python3
"""Payload validation for download.sh.

head: check a 64 KB bag prefix (bag-info.txt license/model/format/identity,
      file-info.txt member list equals the pinned files.tsv rows).
bags: stream every downloaded bag (tarfile 'r|gz', nothing extracted) and
      check bag-info.txt (license unchanged from the pinned value),
      tagmanifest md5s, and every payload member's size and md5 against
      files.tsv; the member set must match exactly. Each bag must also hold
      complete SeaSPY transceiver readings (semantic payload check).
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import sys
import tarfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import r2r_bag  # noqa: E402

MIN_BAG_RECORDS = 1000


def load_files(path: Path) -> dict[tuple[str, str], dict[str, tuple[int, str]]]:
    out: dict[tuple[str, str], dict[str, tuple[int, str]]] = {}
    with path.open(newline="") as fh:
        for row in csv.DictReader(fh, delimiter="\t"):
            out.setdefault((row["cruise_id"], row["fileset_id"]), {})[row["member"]] = (
                int(row["size_bytes"]), row["md5"].lower())
    return out


def fail(msg: str) -> None:
    print(f"INVALID: {msg}", file=sys.stderr)
    sys.exit(1)


def cmd_head(a) -> None:
    pinned = load_files(a.files).get((a.cruise, a.fileset))
    if not pinned:
        fail(f"{a.cruise}/{a.fileset} not pinned in files.tsv")
    try:
        members = r2r_bag.tar_prefix_members(a.head.read_bytes())
    except Exception as exc:
        fail(f"{a.cruise}/{a.fileset} head is not a gzip tar prefix: {exc}")
    if not members.get("bag-info.txt") or not members.get("file-info.txt"):
        fail(f"{a.cruise}/{a.fileset} head lacks bag-info.txt/file-info.txt")
    info = r2r_bag.parse_bag_info(members["bag-info.txt"].decode("utf-8"))
    problems = r2r_bag.check_bag_info(info, a.cruise, a.fileset)
    if problems:
        fail(f"{a.cruise}/{a.fileset} bag-info: {'; '.join(problems)}")
    if info["R2R-License"] != a.license:
        fail(f"{a.cruise}/{a.fileset} license changed from pinned {a.license!r} to {info['R2R-License']!r}")
    listed = {p: (s, m) for p, m, s in r2r_bag.parse_file_info(members["file-info.txt"].decode("utf-8"))}
    if listed != pinned:
        fail(f"{a.cruise}/{a.fileset} file-info.txt differs from pinned files.tsv")
    print(f"head_ok bag={a.cruise}/{a.fileset} license={info['R2R-License']!r} members={len(listed)}")


def cmd_bags(a) -> None:
    pinned_all = load_files(a.files)
    report = []
    with a.sources.open(newline="") as fh:
        sources = list(csv.DictReader(fh, delimiter="\t"))
    for src in sources:
        cruise, fileset = src["cruise_id"], src["fileset_id"]
        pinned = pinned_all[(cruise, fileset)]
        bag = a.bag_dir / f"{cruise}_{fileset}_magnetometer.tar.gz"
        root = f"{cruise}/{fileset}/"
        seen: dict[str, tuple[int, str]] = {}
        tags: dict[str, bytes] = {}
        records = 0
        try:
            with tarfile.open(bag, mode="r|gz") as tf:
                for m in tf:
                    if not m.isfile():
                        continue
                    if not m.name.startswith(root):
                        fail(f"{bag.name}: member outside bag root: {m.name}")
                    rel = m.name[len(root):]
                    body = tf.extractfile(m).read()
                    if rel.startswith("data/"):
                        seen[rel] = (len(body), hashlib.md5(body).hexdigest())
                        records += len(r2r_bag.RECORD_RE.findall(body))
                    else:
                        tags[rel] = body
        except (tarfile.TarError, OSError, EOFError) as exc:
            fail(f"{bag.name}: corrupt archive: {exc}")
        if "bag-info.txt" not in tags:
            fail(f"{bag.name}: no bag-info.txt")
        info = r2r_bag.parse_bag_info(tags["bag-info.txt"].decode("utf-8"))
        problems = r2r_bag.check_bag_info(info, cruise, fileset)
        if problems:
            fail(f"{bag.name}: bag-info: {'; '.join(problems)}")
        if info["R2R-License"] != src["license"]:
            fail(f"{bag.name}: license changed from pinned {src['license']!r}")
        if info["R2R-FormatID"] != src["format_id"]:
            fail(f"{bag.name}: format changed from pinned {src['format_id']!r}")
        for line in tags.get("tagmanifest-md5.txt", b"").decode("utf-8").splitlines():
            if line.strip():
                md5, name = line.split(None, 1)
                name = name.strip()
                if name not in tags or hashlib.md5(tags[name]).hexdigest() != md5.lower():
                    fail(f"{bag.name}: tag file {name} fails tagmanifest md5")
        if seen != pinned:
            missing = sorted(set(pinned) - set(seen))
            extra = sorted(set(seen) - set(pinned))
            bad = sorted(k for k in set(seen) & set(pinned) if seen[k] != pinned[k])
            fail(f"{bag.name}: payload mismatch missing={missing[:3]} extra={extra[:3]} bad={bad[:3]}")
        if records < MIN_BAG_RECORDS:
            fail(f"{bag.name}: only {records} complete SeaSPY transceiver readings")
        report.append((cruise, fileset, len(seen), sum(s for s, _ in seen.values()), records, info["R2R-License"]))
        print(f"bag_ok {cruise}/{fileset} members={len(seen)} readings={records} license={info['R2R-License']!r}",
              flush=True)
    with a.report.open("w") as fh:
        fh.write("cruise_id\tfileset_id\tdata_members\tdata_bytes\ttransceiver_readings\tlicense\n")
        for r in report:
            fh.write("\t".join(map(str, r)) + "\n")
    print(f"validated bags={len(report)} members={sum(r[2] for r in report)} "
          f"data_bytes={sum(r[3] for r in report)} readings={sum(r[4] for r in report)}")


def main() -> None:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="command", required=True)
    h = sub.add_parser("head")
    h.add_argument("--head", type=Path, required=True)
    h.add_argument("--cruise", required=True)
    h.add_argument("--fileset", required=True)
    h.add_argument("--license", required=True)
    h.add_argument("--files", type=Path, required=True)
    b = sub.add_parser("bags")
    b.add_argument("--bag-dir", type=Path, required=True)
    b.add_argument("--sources", type=Path, required=True)
    b.add_argument("--files", type=Path, required=True)
    b.add_argument("--report", type=Path, required=True)
    a = ap.parse_args()
    cmd_head(a) if a.command == "head" else cmd_bags(a)


if __name__ == "__main__":
    main()
