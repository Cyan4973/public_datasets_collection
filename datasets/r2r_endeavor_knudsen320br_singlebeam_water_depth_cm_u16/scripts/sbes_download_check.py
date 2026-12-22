#!/usr/bin/env python3
"""Payload validation for download.sh.

head: check a 64 KB bag prefix (bag-info.txt license/model/format/identity,
      file-info.txt member list equals the pinned files.tsv rows).
bags: stream every downloaded bag (tarfile 'r|gz', nothing extracted) and
      check bag-info.txt, tagmanifest md5s, and every payload member's size
      and md5 against files.tsv; the member set must match exactly. It also
      requires that at least one member per bag (normally all) has, within
      its first 4 KB, a 12-field $PKEL99 line whose 12 kHz slot reads
      '12.0kHz,<depth>,<flag>,5.00' with sound speed 1500 (the only
      configuration this recipe uses; the build re-checks every line).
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
    if not members.get("bag-info.txt") or not members.get("file-info.txt"):
        fail(f"{a.cruise}/{a.fileset} head lacks bag-info.txt/file-info.txt")
    info = r2r_bag.parse_bag_info(members["bag-info.txt"].decode("utf-8"))
    problems = r2r_bag.check_bag_info(info, a.cruise, a.fileset)
    if problems:
        fail(f"{a.cruise}/{a.fileset} bag-info: {'; '.join(problems)}")
    listed = {p: (s, m) for p, m, s in r2r_bag.parse_file_info(members["file-info.txt"].decode("utf-8"))}
    if listed != pinned:
        fail(f"{a.cruise}/{a.fileset} file-info.txt differs from pinned files.tsv")
    layout = r2r_bag.head_layout(a.head.read_bytes())
    if layout != "lf12_v2":
        fail(f"{a.cruise}/{a.fileset} head layout {layout}")
    print(f"head_ok bag={a.cruise}/{a.fileset} license={info['R2R-License']!r} members={len(listed)}")


def cmd_bags(a) -> None:
    pinned_all = load_files(a.files)
    report = []
    with a.sources.open(newline="") as fh:
        sources = list(csv.DictReader(fh, delimiter="\t"))
    for src in sources:
        cruise, fileset = src["cruise_id"], src["fileset_id"]
        pinned = pinned_all[(cruise, fileset)]
        bag = a.bag_dir / r2r_bag.bag_name(cruise, fileset)
        root = f"{cruise}/{fileset}/"
        seen: dict[str, tuple[int, str]] = {}
        tags: dict[str, bytes] = {}
        n_lf12 = 0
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
                    body = bytearray() if not is_data else None
                    first = b""
                    while True:
                        chunk = fh2.read(1 << 20)
                        if not chunk:
                            break
                        if is_data and not first:
                            first = chunk[:4096]
                        h.update(chunk)
                        if body is not None:
                            body += chunk
                    if is_data:
                        if m.size and not any(r2r_bag.lf_config(l.rstrip(b"\r")) == "lf12"
                                              for l in first.split(b"\n")):
                            print(f"note {bag.name}: {rel} has no 12.0kHz $PKEL99 line in its first 4 KB "
                                  f"(the build will drop it): {first[:80]!r}")
                        elif m.size:
                            n_lf12 += 1
                        seen[rel] = (m.size, h.hexdigest())
                    else:
                        tags[rel] = bytes(body)
        except (tarfile.TarError, OSError, EOFError) as exc:
            fail(f"{bag.name}: corrupt archive: {exc}")
        if n_lf12 == 0:
            fail(f"{bag.name}: no payload member in the 12.0kHz $PKEL99 layout")
        if "bag-info.txt" not in tags:
            fail(f"{bag.name}: no bag-info.txt")
        info = r2r_bag.parse_bag_info(tags["bag-info.txt"].decode("utf-8"))
        problems = r2r_bag.check_bag_info(info, cruise, fileset)
        if problems:
            fail(f"{bag.name}: bag-info: {'; '.join(problems)}")
        if info["R2R-License"] != src["license"]:
            fail(f"{bag.name}: license changed from pinned {src['license']!r}")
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
        report.append((cruise, fileset, len(seen), sum(s for s, _ in seen.values()), info["R2R-License"]))
        print(f"bag_ok {cruise}/{fileset} members={len(seen)} license={info['R2R-License']!r}")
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
