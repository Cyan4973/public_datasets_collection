#!/usr/bin/env python3
"""Payload validation for download.sh.

head: check a 64 KB bag prefix (bag-info.txt license/model/format/identity,
      file-info.txt and manifest-md5.txt member lists equal the pinned
      files.tsv rows).
bags: stream every downloaded bag (tarfile 'r|gz', nothing extracted) and
      check bag-info.txt, tagmanifest md5s, and every payload member's size
      and md5 against files.tsv; the member set must match exactly. The first
      data line of every member must carry the '$AT1M_' serial head.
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
    for tag in ("bag-info.txt", "file-info.txt", "manifest-md5.txt"):
        if not members.get(tag):
            fail(f"{a.cruise}/{a.fileset} head lacks {tag}")
    info = r2r_bag.parse_bag_info(members["bag-info.txt"].decode("utf-8"))
    problems = r2r_bag.check_bag_info(info, a.cruise, a.fileset)
    if problems:
        fail(f"{a.cruise}/{a.fileset} bag-info: {'; '.join(problems)}")
    if info["R2R-License"] != a.license:
        fail(f"{a.cruise}/{a.fileset} license changed from pinned {a.license!r} to {info['R2R-License']!r}")
    listed = {p: (s, m) for p, m, s in r2r_bag.parse_file_info(members["file-info.txt"].decode("utf-8"))}
    if listed != pinned:
        fail(f"{a.cruise}/{a.fileset} file-info.txt differs from pinned files.tsv")
    man = r2r_bag.parse_manifest_md5(members["manifest-md5.txt"].decode("utf-8"))
    if man != {p: m for p, (_, m) in pinned.items()}:
        fail(f"{a.cruise}/{a.fileset} manifest-md5.txt differs from pinned files.tsv")
    print(f"head_ok bag={a.cruise}/{a.fileset} license={info['R2R-License']!r} members={len(listed)}")


def cmd_bags(a) -> None:
    pinned_all = load_files(a.files)
    report = []
    with a.sources.open(newline="") as fh:
        sources = list(csv.DictReader(fh, delimiter="\t"))
    for src in sources:
        cruise, fileset = src["cruise_id"], src["fileset_id"]
        pinned = pinned_all[(cruise, fileset)]
        bag = a.bag_dir / f"{cruise}_{fileset}_gravimeter.tar.gz"
        root = f"{cruise}/{fileset}/"
        seen: dict[str, tuple[int, str]] = {}
        tags: dict[str, bytes] = {}
        try:
            with tarfile.open(bag, mode="r|gz") as tf:
                for m in tf:
                    if not m.isfile():
                        continue
                    if not m.name.startswith(root):
                        fail(f"{bag.name}: member outside bag root: {m.name}")
                    rel = m.name[len(root):]
                    fh2 = tf.extractfile(m)
                    h = hashlib.md5()
                    is_data = rel.startswith("data/")
                    body = bytearray()
                    first = b""
                    while True:
                        chunk = fh2.read(1 << 20)
                        if not chunk:
                            break
                        h.update(chunk)
                        if not is_data:
                            body += chunk
                        elif len(first) < 65536:
                            first += chunk[:65536]
                    if is_data:
                        seen[rel] = (m.size, h.hexdigest())
                        data_lines = [l for l in first.split(b"\n")[:-1]
                                      if l and not l.startswith(b"#")]
                        if not data_lines or b"\t$AT1M_" not in data_lines[0]:
                            fail(f"{bag.name}: {rel} first data line lacks the $AT1M_ serial head")
                    else:
                        tags[rel] = bytes(body)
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
        tm = tags.get("tagmanifest-md5.txt", b"").decode("utf-8")
        if not tm.strip():
            fail(f"{bag.name}: empty tagmanifest-md5.txt")
        for name, md5 in r2r_bag.parse_manifest_md5(tm).items():
            if name not in tags or hashlib.md5(tags[name]).hexdigest() != md5:
                fail(f"{bag.name}: tag file {name} fails tagmanifest md5")
        if seen != pinned:
            missing = sorted(set(pinned) - set(seen))
            extra = sorted(set(seen) - set(pinned))
            bad = sorted(k for k in set(seen) & set(pinned) if seen[k] != pinned[k])
            fail(f"{bag.name}: payload mismatch missing={missing[:3]} extra={extra[:3]} bad={bad[:3]}")
        report.append((cruise, fileset, len(seen), sum(s for s, _ in seen.values()), info["R2R-License"]))
        print(f"bag_ok {cruise}/{fileset} members={len(seen)} license={info['R2R-License']!r}", flush=True)
    with a.report.open("w") as fh:
        fh.write("cruise_id\tfileset_id\tdata_members\tdata_bytes\tlicense\n")
        for r in report:
            fh.write("\t".join(map(str, r)) + "\n")
    print(f"validated bags={len(report)} members={sum(r[2] for r in report)} data_bytes={sum(r[3] for r in report)}")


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
