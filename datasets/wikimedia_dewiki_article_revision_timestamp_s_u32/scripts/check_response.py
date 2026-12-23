#!/usr/bin/env python3
"""Validate one MediaWiki prop=revisions response and append it to a page file.

Usage: check_response.py <response.json> <page.jsonl.part> <pageid>

Prints exactly one action line on stdout:
  RETRY <reason>          transient API condition (maxlag, ratelimited, ...)
  CONT <rvcontinue>       response appended; fetch the next batch
  DONE                    response appended; continuation chain complete
Exits non-zero (fatal) on any semantically invalid payload: other API
errors, warnings, missing/invalid pages, wrong page id or namespace, absent
revisions, or an inconsistent continuation block.
"""
import json
import re
import sys

TRANSIENT = {"maxlag", "ratelimited", "readonly", "internal_api_error_DBQueryError",
             "internal_api_error_DBConnectionError", "internal_api_error_DBQueryTimeoutError"}
RVCONT_RE = re.compile(r"^\d{14}\|\d+$")
TS_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$")


def fatal(msg):
    print(f"FATAL {msg}", file=sys.stderr)
    sys.exit(2)


def main():
    resp_path, part_path, pageid = sys.argv[1], sys.argv[2], int(sys.argv[3])
    with open(resp_path, "rb") as f:
        raw = f.read()
    try:
        d = json.loads(raw)
    except ValueError as exc:
        print(f"RETRY unparseable_json:{exc}")
        return
    if not isinstance(d, dict):
        fatal("response is not a JSON object")
    if "error" in d:
        code = str(d["error"].get("code", ""))
        if code in TRANSIENT or code.startswith("internal_api_error"):
            print(f"RETRY api_error:{code}")
            return
        fatal(f"API error {d['error']}")
    if "warnings" in d:
        fatal(f"API warnings {d['warnings']}")
    pages = d.get("query", {}).get("pages")
    if not isinstance(pages, list) or len(pages) != 1:
        fatal(f"expected exactly one page, got {pages!r:.200}")
    p = pages[0]
    if p.get("missing") or p.get("invalid"):
        fatal(f"page {pageid} missing/invalid: {p}")
    if p.get("pageid") != pageid:
        fatal(f"page id mismatch: {p.get('pageid')} != {pageid}")
    if p.get("ns") != 0:
        fatal(f"page {pageid} not in ns 0: {p.get('ns')}")
    revs = p.get("revisions")
    if not isinstance(revs, list) or not revs:
        fatal(f"page {pageid}: no revisions in response")
    if len(revs) > 500:
        fatal(f"page {pageid}: {len(revs)} revisions > rvlimit 500")
    for r in revs:
        ts = r.get("timestamp")
        if ts is not None and not TS_RE.match(ts):
            fatal(f"page {pageid}: malformed timestamp {ts!r}")
    cont = d.get("continue")
    if cont is not None:
        rvc = cont.get("rvcontinue")
        if not isinstance(rvc, str) or not RVCONT_RE.match(rvc):
            fatal(f"page {pageid}: unexpected continue block {cont}")
        action = f"CONT {rvc}"
    else:
        if d.get("batchcomplete") is not True:
            fatal(f"page {pageid}: no continue and no batchcomplete")
        action = "DONE"
    line = json.dumps(d, ensure_ascii=False, separators=(",", ":"))
    with open(part_path, "a", encoding="utf-8") as f:
        f.write(line + "\n")
    print(action)


if __name__ == "__main__":
    main()
