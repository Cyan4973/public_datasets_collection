#!/usr/bin/env python3
"""Download-time semantic checks (no network; curl fetched everything).

  evidence: rights and pin checks on the fetched Internet Archive metadata,
            the official LibriVox Internet Archive item metadata and the
            LibriVox public-domain policy page.
  file:     container/format check of one downloaded audio file against the
            pinned regime (IEEE float, mono, 192 kHz, 32 bit) and pinned
            data-chunk position.
"""
from __future__ import annotations

import argparse
import csv
import html
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import wavecodec  # noqa: E402

PD_MARK = "creativecommons.org/publicdomain/mark/1.0"
UPLOADER = "edwards.geoffrey@gmail.com"
OFFICIAL_ITEMS = {
    "pseudodionysius": "divinenames_2608_librivox",
    "buddhistpsalms": "buddhistpsalms_2603_librivox",
}


def load_pins(path: Path) -> list[dict]:
    with path.open(newline="", encoding="utf-8") as fh:
        return list(csv.DictReader(fh, delimiter="\t"))


def fail(message: str) -> None:
    raise SystemExit(f"FATAL: {message}")


def cmd_evidence(args) -> None:
    pins = load_pins(Path(args.pinned))
    meta_dir = Path(args.meta_dir)
    items = sorted({pin["item"] for pin in pins})
    for item in items:
        doc = json.loads((meta_dir / f"{item}.metadata.json").read_text(encoding="utf-8"))
        md = doc.get("metadata", {})
        if md.get("identifier") != item:
            fail(f"{item}: metadata identifier {md.get('identifier')!r}")
        if PD_MARK not in str(md.get("licenseurl", "")):
            fail(f"{item}: licenseurl {md.get('licenseurl')!r} is not the Public Domain Mark 1.0")
        if md.get("uploader") != UPLOADER:
            fail(f"{item}: uploader {md.get('uploader')!r} != {UPLOADER}")
        if "LibriVox.org public domain audiobook" not in str(md.get("description", "")):
            fail(f"{item}: description lacks the LibriVox public-domain statement")
        files = {f.get("name"): f for f in doc.get("files", [])}
        for pin in (p for p in pins if p["item"] == item):
            entry = files.get(pin["file_name"])
            if entry is None:
                fail(f"{item}/{pin['file_name']}: not listed in item metadata")
            for key, want in (("size", pin["size_bytes"]), ("md5", pin["md5"]), ("sha1", pin["sha1"])):
                if str(entry.get(key)) != want:
                    fail(f"{item}/{pin['file_name']}: metadata {key} {entry.get(key)!r} != pinned {want}")
        print(f"item_ok item={item} licenseurl={md.get('licenseurl')} uploader={md.get('uploader')} pinned_files={sum(p['item'] == item for p in pins)}")

    for item, official in OFFICIAL_ITEMS.items():
        if item not in items:
            continue
        doc = json.loads((meta_dir / f"{official}.metadata.json").read_text(encoding="utf-8"))
        md = doc.get("result", doc.get("metadata", {}))
        if md.get("identifier") != official:
            fail(f"{official}: identifier {md.get('identifier')!r}")
        if md.get("uploader") != "info@librivox.org":
            fail(f"{official}: uploader {md.get('uploader')!r} != info@librivox.org")
        if PD_MARK not in str(md.get("licenseurl", "")):
            fail(f"{official}: licenseurl {md.get('licenseurl')!r}")
        if "Read in English by Geoffrey Edwards" not in str(md.get("description", "")):
            fail(f"{official}: description does not credit reader Geoffrey Edwards")
        print(f"official_librivox_item_ok item={official} uploader=info@librivox.org reader='Geoffrey Edwards'")

    page = Path(args.policy_page).read_text(encoding="utf-8", errors="replace")
    text = html.unescape(re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", page)))
    if not re.search(r"all our recordings are public domain", text, re.IGNORECASE):
        fail("LibriVox policy page lacks 'all our recordings are public domain'")
    if not re.search(r"LibriVox recordings are in the public domain", text, re.IGNORECASE):
        fail("LibriVox policy page lacks 'LibriVox recordings are in the public domain'")
    print("librivox_policy_ok statement='all our recordings are public domain'")


def cmd_file(args) -> None:
    pins = {p["sample_id"]: p for p in load_pins(Path(args.pinned))}
    pin = pins[args.sample_id]
    path = Path(args.path)
    info = wavecodec.parse(path)
    wavecodec.require_float32_mono_192k(info, pin["file_name"])
    want = (pin["container"], int(pin["data_offset"]), int(pin["data_bytes"]))
    got = (info.container, info.data_offset, info.data_size)
    if got != want:
        fail(f"{pin['file_name']}: container/data_offset/data_bytes {got} != pinned {want}")
    print(
        f"header_ok file={pin['file_name']} container={info.container} tag={info.format_tag} ch={info.channels} "
        f"sr={info.sample_rate} bits={info.bits_per_sample} data_offset={info.data_offset} data_bytes={info.data_size} "
        f"chunks={','.join(c if len(c) == 4 else 'list-guid' for c in info.chunk_ids)}"
    )


def main() -> None:
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("evidence")
    p.add_argument("--pinned", required=True)
    p.add_argument("--meta-dir", required=True)
    p.add_argument("--policy-page", required=True)
    p = sub.add_parser("file")
    p.add_argument("--pinned", required=True)
    p.add_argument("--sample-id", required=True)
    p.add_argument("--path", required=True)
    args = parser.parse_args()
    {"evidence": cmd_evidence, "file": cmd_file}[args.cmd](args)


if __name__ == "__main__":
    main()
