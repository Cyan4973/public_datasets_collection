#!/usr/bin/env python3
"""Parse anonymous S3 ListObjectsV2 XML pages of the openbluebrain bucket (no network).

Subcommands:
  next-token PAGE           print the URL-encoded NextContinuationToken of PAGE ("" if the page is last)
  pins PAGES_DIR OUT_TSV    derive the pinned file table of campaign ae0e75e96c from the listing pages
  check PAGES_DIR PINS_TSV  require that the listing pages reproduce PINS_TSV exactly

The campaign layout (from the paginated listing, 2026-12-21) is:
  .../SSCx/ae0e75e96c/<uuid>/<i>/reporting/spikes.h5
  .../SSCx/ae0e75e96c/stage_2_1st_connected_iteration/<uuid>/<i>/simulation_config.json
33 parameter-point UUIDs x 10 indices = 330 simulations, each with exactly one
spikes.h5 and one simulation_config.json. Single-part ETags equal the MD5.
"""

from __future__ import annotations

import html
import re
import sys
import urllib.parse
from pathlib import Path

CAMPAIGN_PREFIX = "Simulation_data/Simulation_Campaigns/Rat/SSCx/ae0e75e96c/"
SPIKES_RE = re.compile(r"^" + re.escape(CAMPAIGN_PREFIX) + r"([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})/(\d+)/reporting/spikes\.h5$")
CONFIG_RE = re.compile(r"^" + re.escape(CAMPAIGN_PREFIX) + r"stage_2_1st_connected_iteration/([0-9a-f-]{36})/(\d+)/simulation_config\.json$")
OTHER_CONFIG_RE = re.compile(r"^" + re.escape(CAMPAIGN_PREFIX) + r"stage_2_1st_connected_iteration/([0-9a-f-]{36})/(\d+)/simulation_config_(s3|updated)\.json$")
CONTENTS_RE = re.compile(r"<Contents>(.*?)</Contents>", re.S)
HEADER = ["sim_id", "spikes_key", "spikes_size", "spikes_md5", "config_key", "config_size", "config_md5"]
EXPECTED_SIMS = 330


def field(block: str, name: str) -> str:
    match = re.search(rf"<{name}>([^<]*)</{name}>", block)
    if not match:
        raise ValueError(f"listing entry without <{name}>")
    return html.unescape(match.group(1))


def read_pages(pages_dir: Path) -> list[tuple[str, int, str]]:
    pages = sorted(pages_dir.glob("page_*.xml"))
    if not pages:
        raise ValueError(f"no listing pages in {pages_dir}")
    entries: list[tuple[str, int, str]] = []
    for index, page in enumerate(pages):
        text = page.read_text(encoding="utf-8")
        if "<ListBucketResult" not in text or "<Name>openbluebrain</Name>" not in text:
            raise ValueError(f"{page} is not an openbluebrain ListBucketResult page")
        truncated = re.search(r"<IsTruncated>(true|false)</IsTruncated>", text)
        if not truncated:
            raise ValueError(f"{page}: no IsTruncated flag")
        if (truncated.group(1) == "true") != (index < len(pages) - 1):
            raise ValueError(f"{page}: pagination does not end exactly at the last page")
        for block in CONTENTS_RE.findall(text):
            key = field(block, "Key")
            if not key.startswith(CAMPAIGN_PREFIX):
                raise ValueError(f"listing key outside the campaign prefix: {key}")
            etag = field(block, "ETag").strip('"')
            entries.append((key, int(field(block, "Size")), etag))
    keys = [key for key, _, _ in entries]
    if len(keys) != len(set(keys)):
        raise ValueError("duplicate keys across listing pages")
    return entries


def derive(entries: list[tuple[str, int, str]]) -> list[list[str]]:
    spikes: dict[str, tuple[str, int, str]] = {}
    configs: dict[str, tuple[str, int, str]] = {}
    for key, size, etag in entries:
        if not re.fullmatch(r"[0-9a-f]{32}", etag):
            raise ValueError(f"{key}: ETag {etag!r} is not a single-part MD5")
        match = SPIKES_RE.match(key)
        if match:
            spikes[f"{match.group(1)}/{match.group(2)}"] = (key, size, etag)
            continue
        match = CONFIG_RE.match(key)
        if match:
            configs[f"{match.group(1)}/{match.group(2)}"] = (key, size, etag)
            continue
        if OTHER_CONFIG_RE.match(key):
            continue  # path-rewritten copies of the same config; not used
        raise ValueError(f"unexpected key in the campaign listing: {key}")
    if set(spikes) != set(configs):
        raise ValueError(f"spikes/config sets differ: {sorted(set(spikes) ^ set(configs))[:5]}")
    if len(spikes) != EXPECTED_SIMS:
        raise ValueError(f"expected {EXPECTED_SIMS} simulations, listing has {len(spikes)}")
    rows = []
    for sim_id in sorted(spikes, key=lambda s: (s.split("/")[0], int(s.split("/")[1]))):
        sk, ss, se = spikes[sim_id]
        ck, cs, ce = configs[sim_id]
        rows.append([sim_id, sk, str(ss), se, ck, str(cs), ce])
    return rows


def read_pins(path: Path) -> list[list[str]]:
    lines = path.read_text(encoding="utf-8").splitlines()
    if not lines or lines[0].split("\t") != HEADER:
        raise ValueError(f"{path}: bad header")
    rows = [line.split("\t") for line in lines[1:] if line]
    for row in rows:
        if len(row) != len(HEADER):
            raise ValueError(f"{path}: bad row {row}")
    return rows


def main(argv: list[str]) -> int:
    if len(argv) >= 2 and argv[0] == "next-token":
        text = Path(argv[1]).read_text(encoding="utf-8")
        match = re.search(r"<NextContinuationToken>([^<]*)</NextContinuationToken>", text)
        print(urllib.parse.quote(html.unescape(match.group(1)), safe="") if match else "")
        return 0
    if len(argv) == 3 and argv[0] == "pins":
        rows = derive(read_pages(Path(argv[1])))
        with open(argv[2], "w", encoding="utf-8") as handle:
            handle.write("\t".join(HEADER) + "\n")
            for row in rows:
                handle.write("\t".join(row) + "\n")
        total = sum(int(r[2]) for r in rows)
        print(f"pinned {len(rows)} simulations, spikes.h5 bytes={total}, configs bytes={sum(int(r[5]) for r in rows)}")
        return 0
    if len(argv) == 3 and argv[0] == "check":
        live = derive(read_pages(Path(argv[1])))
        pinned = read_pins(Path(argv[2]))
        if live != pinned:
            diff = [r[0] for r, p in zip(live, pinned) if r != p]
            raise SystemExit(f"ERROR: live listing differs from pins ({len(live)} vs {len(pinned)} rows; first diffs {diff[:5]})")
        print(f"listing matches {len(pinned)} pinned simulations")
        return 0
    print(__doc__, file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
