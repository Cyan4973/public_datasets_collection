#!/usr/bin/env python3
"""Round planner / response checker for download.sh (stdlib only, no network).

download.sh fetches the revision histories in rounds. Each round is ONE curl
process that performs up to MAX_ACTIVE requests strictly one after another
(no --parallel), so the TLS connection through the proxy is reused; each
request asks for the next 500 revisions of a different pinned page. Python
never touches the network: it only plans the next round's URLs and checks
what curl fetched.

Usage:
  fetch_round.py plan   <download_dir> <pages.tsv> <max_active>
      Repair/resume every histories/<pageid>.jsonl.part (drop a trailing
      partial line), finalize parts whose chain is already complete, then
      write round/round.cfg (curl -K config: url/output pairs) and
      round/plan.json for the first <max_active> incomplete pages in rank
      order. Prints "PLANNED <n> COMPLETE <k> TOTAL <t>".
  fetch_round.py ingest <download_dir> <pages.tsv>
      Read round/codes.tsv (curl -w per transfer) and every planned
      response. A valid response is appended to its page's .part (one raw
      response per line); a finished chain is validated end to end with
      validate_page.py logic and renamed to <pageid>.jsonl. Transient
      conditions (HTTP != 200, empty or unparseable body, maxlag,
      ratelimited, readonly, internal DB errors) leave the page's position
      unchanged so the next round retries it. Prints
      "INGESTED ok=<a> done=<b> transient=<c> throttle=<d>". Exits 2 on any
      semantically invalid payload (other API errors, warnings, missing /
      invalid / wrong-id / non-ns-0 page, absent revisions, broken chain).
"""
import json
import os
import re
import sys
import urllib.parse

sys.dont_write_bytecode = True
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import common  # noqa: E402
import validate_page  # noqa: E402

TRANSIENT = {"maxlag", "ratelimited", "readonly"}
THROTTLE = {"maxlag", "ratelimited"}
RVCONT_RE = re.compile(r"^\d{14}\|\d+$")
TS_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$")


def fatal(msg):
    print(f"FATAL {msg}", file=sys.stderr)
    sys.exit(2)


def request_url(pageid, cont):
    params = [
        ("action", "query"), ("prop", "revisions"), ("pageids", str(pageid)),
        ("rvprop", "size|timestamp"), ("rvlimit", str(common.RVLIMIT)), ("rvdir", "newer"),
        ("rvend", common.CUTOFF_ISO), ("format", "json"), ("formatversion", "2"),
        ("maxlag", "5"),
    ]
    if cont:
        params.append(("rvcontinue", cont))
    return common.API + "?" + urllib.parse.urlencode(params)


def read_part(path):
    """Return the list of complete JSON lines of a .part file, repairing a
    trailing partial line (interrupted append) in place."""
    if not os.path.exists(path):
        return []
    with open(path, "rb") as f:
        raw = f.read()
    good = []
    for chunk in raw.split(b"\n")[:-1]:  # last element: after final newline
        try:
            json.loads(chunk)
        except ValueError:
            break
        good.append(chunk)
    fixed = b"".join(c + b"\n" for c in good)
    if fixed != raw:
        print(f"repairing {path}: kept {len(good)} complete lines", file=sys.stderr)
        with open(path, "wb") as f:
            f.write(fixed)
    return [json.loads(c) for c in good]


def finalize(hist_dir, pageid):
    part = os.path.join(hist_dir, f"{pageid}.jsonl.part")
    target = os.path.join(hist_dir, f"{pageid}.jsonl")
    validate_page.check_file(part, pageid)  # raises SystemExit on violations
    os.replace(part, target)


def plan(download_dir, pages_tsv, max_active):
    hist_dir = os.path.join(download_dir, "histories")
    round_dir = os.path.join(download_dir, "round")
    os.makedirs(hist_dir, exist_ok=True)
    os.makedirs(round_dir, exist_ok=True)
    for name in os.listdir(round_dir):
        os.remove(os.path.join(round_dir, name))
    pages = sorted(common.read_pages(pages_tsv))
    complete = 0
    entries = []
    for rank, pageid, _value, _title in pages:
        if os.path.exists(os.path.join(hist_dir, f"{pageid}.jsonl")):
            complete += 1
            continue
        if len(entries) >= max_active:
            continue
        lines = read_part(os.path.join(hist_dir, f"{pageid}.jsonl.part"))
        cont = ""
        if lines:
            c = lines[-1].get("continue")
            if c is None:
                finalize(hist_dir, pageid)
                complete += 1
                continue
            cont = c["rvcontinue"]
        entries.append({"rank": rank, "pageid": pageid, "cont": cont,
                        "output": os.path.join(round_dir, f"resp_{pageid}.json")})
    with open(os.path.join(round_dir, "round.cfg"), "w", encoding="utf-8") as f:
        for e in entries:
            f.write(f'url = "{request_url(e["pageid"], e["cont"])}"\n')
            f.write(f'output = "{e["output"]}"\n')
    with open(os.path.join(round_dir, "plan.json"), "w", encoding="utf-8") as f:
        json.dump(entries, f)
    print(f"PLANNED {len(entries)} COMPLETE {complete} TOTAL {len(pages)}")


def check_response(d, pageid, cont):
    """Return ('ok', next_cont_or_None) or ('transient', reason); fatal otherwise."""
    if not isinstance(d, dict):
        fatal(f"page {pageid}: response is not a JSON object")
    if "error" in d:
        code = str(d["error"].get("code", ""))
        if code in TRANSIENT or code.startswith("internal_api_error"):
            return "transient", code
        fatal(f"page {pageid}: API error {d['error']}")
    if "warnings" in d:
        fatal(f"page {pageid}: API warnings {d['warnings']}")
    pages = d.get("query", {}).get("pages")
    if not isinstance(pages, list) or len(pages) != 1:
        fatal(f"page {pageid}: expected exactly one page, got {pages!r:.200}")
    p = pages[0]
    if p.get("missing") or p.get("invalid"):
        fatal(f"page {pageid} missing/invalid: {p}")
    if p.get("pageid") != pageid:
        fatal(f"page id mismatch: {p.get('pageid')} != {pageid}")
    if p.get("ns") != 0:
        fatal(f"page {pageid} not in ns 0: {p.get('ns')}")
    revs = p.get("revisions")
    if not isinstance(revs, list) or not revs:
        fatal(f"page {pageid}: no revisions in response (cont={cont!r})")
    if len(revs) > common.RVLIMIT:
        fatal(f"page {pageid}: {len(revs)} revisions > rvlimit")
    for r in revs:
        ts = r.get("timestamp")
        if ts is not None and not TS_RE.match(ts):
            fatal(f"page {pageid}: malformed timestamp {ts!r}")
        sz = r.get("size")
        if sz is not None and (type(sz) is not int or sz < 0 or sz > common.MAX_SIZE_BYTES):
            fatal(f"page {pageid}: implausible size {sz!r}")
    if cont and "timestamp" in revs[0] and common.ts_key(revs[0]["timestamp"]) != cont.split("|")[0]:
        fatal(f"page {pageid}: first timestamp {revs[0]['timestamp']} != rvcontinue {cont}")
    c = d.get("continue")
    if c is not None:
        rvc = c.get("rvcontinue")
        if not isinstance(rvc, str) or not RVCONT_RE.match(rvc):
            fatal(f"page {pageid}: unexpected continue block {c}")
        if len(revs) != common.RVLIMIT:
            fatal(f"page {pageid}: non-final batch has {len(revs)} revisions")
        return "ok", rvc
    if d.get("batchcomplete") is not True:
        fatal(f"page {pageid}: no continue and no batchcomplete")
    return "ok", None


def ingest(download_dir, pages_tsv):
    hist_dir = os.path.join(download_dir, "histories")
    round_dir = os.path.join(download_dir, "round")
    with open(os.path.join(round_dir, "plan.json"), encoding="utf-8") as f:
        entries = json.load(f)
    codes = {}
    codes_path = os.path.join(round_dir, "codes.tsv")
    if os.path.exists(codes_path):
        with open(codes_path, encoding="utf-8") as f:
            for line in f:
                parts = line.rstrip("\n").split("\t")
                if len(parts) == 2:
                    codes[parts[1]] = parts[0]
    ok = done = transient = throttle = 0
    reasons = {}
    for e in entries:
        pageid, cont, out = e["pageid"], e["cont"], e["output"]
        code = codes.get(out, "000")
        reason = None
        d = None
        if code != "200":
            reason = f"http_{code}"
            if code in ("429", "503"):
                throttle += 1
        elif not os.path.exists(out) or os.path.getsize(out) == 0:
            reason = "empty_body"
        else:
            with open(out, "rb") as f:
                raw = f.read()
            try:
                d = json.loads(raw)
            except ValueError:
                reason = "unparseable_json"
        if reason is None:
            status, val = check_response(d, pageid, cont)
            if status == "transient":
                reason = f"api_{val}"
                if val in THROTTLE:
                    throttle += 1
        if reason is not None:
            transient += 1
            reasons[reason] = reasons.get(reason, 0) + 1
            continue
        part = os.path.join(hist_dir, f"{pageid}.jsonl.part")
        if not cont and os.path.exists(part):
            os.remove(part)  # a fresh chain always starts from an empty part
        with open(part, "a", encoding="utf-8") as f:
            f.write(json.dumps(d, ensure_ascii=False, separators=(",", ":")) + "\n")
        ok += 1
        if val is None:
            finalize(hist_dir, pageid)
            done += 1
    extra = " ".join(f"{k}={v}" for k, v in sorted(reasons.items()))
    print(f"INGESTED ok={ok} done={done} transient={transient} throttle={throttle} {extra}".rstrip())


if __name__ == "__main__":
    cmd = sys.argv[1]
    if cmd == "plan":
        plan(sys.argv[2], sys.argv[3], int(sys.argv[4]))
    elif cmd == "ingest":
        ingest(sys.argv[2], sys.argv[3])
    else:
        sys.exit(f"unknown command {cmd}")
