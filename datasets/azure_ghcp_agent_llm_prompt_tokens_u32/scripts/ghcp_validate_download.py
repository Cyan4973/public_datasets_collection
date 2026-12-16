#!/usr/bin/env python3
"""Semantic validation of the downloaded GHCP release assets.

Usage:
  ghcp_validate_download.py docs <schema.json> <dataset.md>
  ghcp_validate_download.py archive <date> <archive.tar.gz> <members.tsv>

`archive` streams the tar sequentially ('r|gz'), requires every member to be the
date=<date>/ directory, date=<date>/manifest.json or date=<date>/shard-NNNN.jsonl.gz,
checks that every shard member starts with the gzip magic, and fully decodes the
first shard with the build's token rules (JSON integers, no bools, no prompt
null with cached present, < 2^32). Writes a member listing (name, size) next to the archive.
"""
from __future__ import annotations

import gzip
import json
import sys
import tarfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from ghcp_build import decode_shard  # noqa: E402
from ghcp_common import DIR_RE, MANIFEST_RE, SHARD_RE  # noqa: E402


def check_docs(schema_path: str, doc_path: str) -> None:
    schema = json.loads(Path(schema_path).read_text(encoding="utf-8"))
    tokens = schema["record"]["turns"][0]["llm_calls"][0]["tokens"]
    for key in ("prompt", "cached"):
        if not str(tokens.get(key, "")).startswith("integer"):
            raise SystemExit(f"schema.json: tokens.{key} is no longer declared integer: {tokens.get(key)!r}")
    if schema.get("window_start") != "2026-06-01" or schema.get("window_end") != "2026-06-07":
        raise SystemExit("schema.json window changed")
    doc = Path(doc_path).read_text(encoding="utf-8")
    if "CC-BY Attribution License" not in doc or "GitHub Copilot Coding Agent Traces 2026" not in doc:
        raise SystemExit("dataset description no longer carries the expected title/license statement")
    print("docs_validation=ok schema tokens.prompt/cached integer; CC-BY statement present")


def check_archive(date: str, archive: str, listing: str) -> None:
    members = []
    first_checked = None
    manifest_seen = False
    with open(archive, "rb") as handle, tarfile.open(fileobj=handle, mode="r|gz") as tar:
        for member in tar:
            name = member.name
            if member.isdir():
                m = DIR_RE.match(name)
                if not m or m.group(1) != date:
                    raise SystemExit(f"unexpected directory member {name!r}")
                continue
            if not member.isfile():
                raise SystemExit(f"unexpected non-file member {name!r}")
            m_manifest = MANIFEST_RE.match(name)
            m_shard = SHARD_RE.match(name)
            if m_manifest and m_manifest.group(1) == date:
                json.loads(tar.extractfile(member).read())
                manifest_seen = True
            elif m_shard and m_shard.group(1) == date:
                payload = tar.extractfile(member).read()
                if payload[:2] != b"\x1f\x8b":
                    raise SystemExit(f"{name}: not a gzip member")
                if first_checked is None:
                    result = decode_shard(gzip.decompress(payload), date, name)
                    if result["sessions"] < 1 or len(result["prompts"]) < 1000:
                        raise SystemExit(f"{name}: too few sessions/token-bearing calls ({result['sessions']}, {len(result['prompts'])})")
                    first_checked = (name, result["sessions"], len(result["prompts"]), result["calls_null_tokens"])
            else:
                raise SystemExit(f"unexpected member {name!r} in {archive}")
            members.append((name, member.size))
    shards = [m for m in members if SHARD_RE.match(m[0])]
    if not shards or first_checked is None:
        raise SystemExit(f"{archive}: no shard members")
    Path(listing).write_text("".join(f"{n}\t{s}\n" for n, s in members), encoding="utf-8")
    print(
        f"archive_validation=ok date={date} shards={len(shards)} manifest_json={manifest_seen} "
        f"first_shard={first_checked[0]} sessions={first_checked[1]} token_calls={first_checked[2]} null_calls={first_checked[3]}"
    )


def main() -> int:
    if len(sys.argv) == 4 and sys.argv[1] == "docs":
        check_docs(sys.argv[2], sys.argv[3])
    elif len(sys.argv) == 5 and sys.argv[1] == "archive":
        check_archive(sys.argv[2], sys.argv[3], sys.argv[4])
    else:
        raise SystemExit(__doc__)
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:  # TraceError from decode_shard and parse errors
        if isinstance(exc, SystemExit):
            raise
        raise SystemExit(f"FATAL: {type(exc).__name__}: {exc}")
