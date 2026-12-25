#!/usr/bin/env python3
"""Phrase checks for the rights evidence captured by download.sh.

kinds:
  registry  AWS Open Data Registry YAML for RADARSAT-1: names the bucket
            radarsat-r1-l1-cog, NRCan as manager, and the OGL-Canada licence.
  ogl       Open Government Licence - Canada page: the grant and the
            attribution statement.
Usage: rights_check.py <kind> <file>
"""
from __future__ import annotations

import html
import re
import sys

PHRASES = {
    "registry": ["Name: RADARSAT-1", "arn:aws:s3:::radarsat-r1-l1-cog", "Natural Resources Canada",
                 "open.canada.ca/en/open-government-licence-canada", "Open Government Licen"],
    "ogl": ["Open Government Licence - Canada", "You are free to:",
            "Copy, modify, publish, translate, adapt, distribute or otherwise use the Information in any medium, "
            "mode or format for any lawful purpose",
            "Contains information licensed under the Open Government Licence"],
}


def normalise(text: str) -> str:
    text = html.unescape(re.sub(r"<[^>]+>", " ", text))
    text = text.replace("\u2013", "-").replace("\u2014", "-").replace("\u00a0", " ")
    return re.sub(r"\s+", " ", text)


def main(argv: list[str]) -> int:
    if len(argv) != 3 or argv[1] not in PHRASES:
        print(__doc__, file=sys.stderr)
        return 2
    with open(argv[2], encoding="utf-8", errors="replace") as fh:
        text = normalise(fh.read())
    missing = [p for p in PHRASES[argv[1]] if p not in text]
    if missing:
        print(f"rights_check {argv[1]}: missing phrases {missing}", file=sys.stderr)
        return 1
    print(f"rights_check {argv[1]}: ok ({len(PHRASES[argv[1]])} phrases)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
