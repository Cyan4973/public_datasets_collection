#!/usr/bin/env python3
"""Resolve sources.tsv (metadata probes only; run by discover.sh, never by download/build).

  discover.py run <discover_dir> <sources.tsv>

Network I/O goes through the curl binary (subprocess) so the user's curl configuration and
proxy apply; Python only parses what curl returned. Steps:

 1. <discover_dir>/caom.json (fetched by discover.sh): MAST Mast.Caom.Filtered list of PUBLIC
    level-3 JWST NIRCAM/IMAGE observations.
 2. Keep observations whose obs_id is jwPPPPP-oOOO_..._nircam_<a>-<b> with a short-wave filter
    in <a> or <b>; per program keep the observation with the largest SW t_exptime (deepest).
 3. Order programs by sha256("jwst-nircam-sw-rate-dq:" + program) (fixed pseudo-random spread
    over the archive) and walk them until TARGET exposures are accepted:
      - S3 ListObjectsV2 jwst/public/jwPPPPP/jwPPPPPOOO (delimiter /) -> first visit directory
      - list that visit directory (<= 3 pages) -> *_nrc[ab][1-4]_rate.fits grouped by exposure
      - try at most MAX_EXPOSURES exposures; per exposure the detector is the next one in the
        A1..A4,B1..B4 cycle (sample k wants SW_DETECTORS[k % 8], falling forward if absent)
      - range GET bytes 0-57599 (records x-amz-version-id and ETag), then by versionId the ERR
        and DQ headers at the offsets computed from the cards; regime check (jwst_dq.walk)
      - programs whose deepest SW observation totals < MIN_EFFEXPTM are skipped up front
      - EFFEXPTM >= MIN_EFFEXPTM, then a 16-row DQ stripe (rows 1016-1031, 128 KiB) must have
        zero fraction <= MAX_STRIPE_ZERO (full-frame limit enforced later is 0.92)
 4. Write sources.tsv with the version-pinned URL and the byte layout of every selected file.
"""
from __future__ import annotations

import array
import hashlib
import html
import json
import re
import subprocess
import sys
import urllib.parse
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import jwst_dq as jd  # noqa: E402

BUCKET = "https://stpubdata.s3.amazonaws.com"
UA = "openzl-public-datasets-jwst-nircam-rate-dq/1.0"
TARGET = 48
MIN_ACCEPT = 32
MAX_EXPOSURES = 3
MIN_EFFEXPTM = 300.0
MAX_STRIPE_ZERO = 0.915
STRIPE_ROW0, STRIPE_ROWS = 1016, 16
SALT = "jwst-nircam-sw-rate-dq:"
SW_FILTER_RE = re.compile(r"^f(070|090|115|140|150|162|164|182|187|200|210|212)[a-z0-9]*$")
OBS_RE = re.compile(r"^jw(\d{5})-o(\d{3})_t\d+_nircam_([a-z0-9]+)-([a-z0-9]+)")
RATE_RE = re.compile(r"/(jw(\d{5})(\d{3})(\d{3})_(\d{5})_(\d{5})_(nrc[ab][1-4])_rate\.fits)$")

COLUMNS = ["filename", "url", "key", "version_id", "etag", "size_bytes", "last_modified",
           "program", "observation", "visit", "exposure_id", "detector", "filter", "pupil",
           "readpatt", "ngroups", "nints", "effexptm", "date_obs", "time_obs", "cal_ver", "crds_ctx",
           "sdp_ver", "sci_header_offset", "sci_data_offset", "err_header_offset", "err_header_len",
           "dq_header_offset", "dq_data_offset", "piece_a_sha256", "piece_b_sha256",
           "dq_header_sha256", "stripe_zero_fraction", "dq_sha256"]


def curl(url: str, rng: str | None = None) -> tuple[dict, bytes]:
    args = ["curl", "--fail", "--silent", "--show-error", "--location", "--max-time", "180",
            "--retry", "5", "--retry-delay", "5", "--user-agent", UA, "--dump-header", "-", "--output", "-"]
    if rng:
        args += ["--range", rng]
    raw = subprocess.run(args + [url], capture_output=True, check=True).stdout
    # Header block(s) then body; with --dump-header - and --output - both go to stdout in order.
    headers: dict[str, str] = {}
    pos = 0
    while raw.startswith(b"HTTP/", pos):
        end = raw.index(b"\r\n\r\n", pos)
        block = raw[pos:end].decode("latin-1").split("\r\n")
        headers = {"status": block[0]}
        for line in block[1:]:
            if ":" in line:
                k, v = line.split(":", 1)
                headers[k.strip().lower()] = v.strip()
        pos = end + 4
    return headers, raw[pos:]


def s3_list(prefix: str, delimiter: str | None = None, max_pages: int = 3) -> tuple[list, list]:
    keys, prefixes, token = [], [], ""
    for _ in range(max_pages):
        q = {"list-type": "2", "prefix": prefix}
        if delimiter:
            q["delimiter"] = delimiter
        if token:
            q["continuation-token"] = token
        _, body = curl(f"{BUCKET}/?{urllib.parse.urlencode(q)}")
        text = body.decode("utf-8")
        for block in re.findall(r"<Contents>(.*?)</Contents>", text, flags=re.S):
            def field(tag: str) -> str:
                m = re.search(rf"<{tag}>(.*?)</{tag}>", block, flags=re.S)
                return html.unescape(m.group(1)) if m else ""
            keys.append({"key": field("Key"), "size": int(field("Size")),
                         "last_modified": field("LastModified"), "etag": field("ETag").strip('"')})
        prefixes += [html.unescape(p) for p in re.findall(r"<CommonPrefixes><Prefix>(.*?)</Prefix>", text)]
        m = re.search(r"<NextContinuationToken>(.*?)</NextContinuationToken>", text)
        if not m:
            break
        token = html.unescape(m.group(1))
    return keys, prefixes


def candidates(caom_path: Path) -> list[tuple[str, str, float]]:
    data = json.loads(caom_path.read_text(encoding="utf-8"))["data"]
    best: dict[str, tuple[float, str]] = {}
    for row in data:
        m = OBS_RE.match(row.get("obs_id") or "")
        if not m:
            continue
        program, obs, a, b = m.groups()
        if not (SW_FILTER_RE.match(a) or SW_FILTER_RE.match(b)):
            continue
        texp = float(row.get("t_exptime") or 0.0)
        cur = best.get(program)
        if cur is None or (texp, -int(obs)) > (cur[0], -int(cur[1])):
            best[program] = (texp, obs)
    # An observation shallower in total than MIN_EFFEXPTM cannot hold a qualifying exposure.
    best = {p: v for p, v in best.items() if v[0] >= MIN_EFFEXPTM}
    order = sorted(best, key=lambda p: hashlib.sha256((SALT + p).encode()).hexdigest())
    return [(p, best[p][1], best[p][0]) for p in order]


def probe_file(item: dict) -> dict:
    url0 = f"{BUCKET}/{item['key']}"
    h, head = curl(url0, "0-57599")
    if " 206" not in h["status"]:
        raise jd.DQError(f"range GET status {h['status']}")
    version = h.get("x-amz-version-id", "")
    etag = h.get("etag", "").strip('"')
    total = int(h["content-range"].rsplit("/", 1)[1])
    if not version or etag != item["etag"] or total != item["size"]:
        raise jd.DQError("version/etag/size disagree with the listing")
    url = f"{url0}?versionId={urllib.parse.quote(version, safe='')}"
    primary, plen = jd.parse_header(memoryview(head), 0)
    jd.check_primary(primary, item["filename"])
    eff = float(primary.get("EFFEXPTM", "0"))
    if eff < MIN_EFFEXPTM:
        raise jd.DQError(f"EFFEXPTM {eff} < {MIN_EFFEXPTM}")
    pieces = {0: head}
    sci_cards, sci_hlen = jd.parse_header(memoryview(head), plen)
    err_off = plen + sci_hlen + jd.padded(jd.data_length(sci_cards))
    for _ in range(2):
        try:
            layout = jd.walk(jd.Pieces(pieces), item["filename"])
            break
        except jd.DQError as exc:
            if "no fetched piece" not in str(exc):
                raise
            off = int(str(exc).rsplit(" ", 1)[1])
            h2, body = curl(url, f"{off}-{off + 28799}")
            if h2.get("etag", "").strip('"') != etag:
                raise jd.DQError("ETag changed during probe")
            pieces[off] = body
    else:
        layout = jd.walk(jd.Pieces(pieces), item["filename"])
    if layout["err"]["header_offset"] != err_off:
        raise jd.DQError("ERR offset mismatch")
    dq0 = layout["dq"]["data_offset"]
    start = dq0 + STRIPE_ROW0 * jd.NPIX * 4
    h3, stripe = curl(url, f"{start}-{start + STRIPE_ROWS * jd.NPIX * 4 - 1}")
    if len(stripe) != STRIPE_ROWS * jd.NPIX * 4 or h3.get("etag", "").strip('"') != etag:
        raise jd.DQError("stripe fetch mismatch")
    words = array.array("I")
    words.frombytes(jd.decode_dq_le(stripe))
    zero = words.count(0) / len(words)
    if zero > MAX_STRIPE_ZERO:
        raise jd.DQError(f"stripe zero fraction {zero:.4f} > {MAX_STRIPE_ZERO}")
    a_end = layout["sci"]["data_offset"]
    b_off, b_len = layout["err"]["header_offset"], layout["err"]["header_len"]
    dq_h = layout["dq"]["header_offset"]
    piece_a = jd.Pieces(pieces).view(0)[:a_end].tobytes()
    piece_b = jd.Pieces(pieces).view(b_off)[:b_len].tobytes()
    dq_hdr = jd.Pieces(pieces).view(dq_h)[:layout["dq"]["header_len"]].tobytes()
    if len(piece_a) != a_end or len(piece_b) != b_len:
        raise jd.DQError("header pieces truncated")
    return {
        "filename": item["filename"], "url": url, "key": item["key"], "version_id": version,
        "etag": etag, "size_bytes": str(total), "last_modified": item["last_modified"],
        "program": primary["PROGRAM"], "observation": primary["OBSERVTN"], "visit": primary["VISIT"],
        "exposure_id": item["exposure_id"], "detector": primary["DETECTOR"], "filter": primary["FILTER"],
        "pupil": primary["PUPIL"], "readpatt": primary.get("READPATT", ""), "ngroups": primary.get("NGROUPS", ""),
        "nints": primary.get("NINTS", ""), "effexptm": primary.get("EFFEXPTM", ""),
        "date_obs": primary.get("DATE-OBS", ""), "time_obs": primary.get("TIME-OBS", ""),
        "cal_ver": primary.get("CAL_VER", ""), "crds_ctx": primary.get("CRDS_CTX", ""),
        "sdp_ver": primary.get("SDP_VER", ""),
        "sci_header_offset": str(plen), "sci_data_offset": str(a_end),
        "err_header_offset": str(b_off), "err_header_len": str(b_len),
        "dq_header_offset": str(dq_h), "dq_data_offset": str(dq0),
        "piece_a_sha256": hashlib.sha256(piece_a).hexdigest(),
        "piece_b_sha256": hashlib.sha256(piece_b).hexdigest(),
        "dq_header_sha256": hashlib.sha256(dq_hdr).hexdigest(),
        "stripe_zero_fraction": f"{zero:.6f}", "dq_sha256": "",
    }


def run(discover_dir: Path, sources_path: Path) -> None:
    cands = candidates(discover_dir / "caom.json")
    print(f"programs_with_sw_imaging={len(cands)}", flush=True)
    cache_dir = discover_dir / "probe_cache"
    cache_dir.mkdir(exist_ok=True)
    log = (discover_dir / "discover_log.tsv").open("w", encoding="utf-8")
    log.write("program\tobservation\tfilename\tverdict\n")
    selected: list[dict] = []
    for program, obs, texp in cands:
        if len(selected) >= TARGET:
            break
        try:
            _, visits = s3_list(f"jwst/public/jw{program}/jw{program}{obs}", "/", 2)
        except subprocess.CalledProcessError:
            visits = []
        if not visits:
            log.write(f"{program}\t{obs}\t-\tno_public_visit\n")
            continue
        keys, _ = s3_list(sorted(visits)[0], None, 3)
        exposures: dict[str, dict[str, dict]] = {}
        for k in keys:
            m = RATE_RE.search(k["key"])
            if not m:
                continue
            exp_id = f"jw{m.group(2)}{m.group(3)}{m.group(4)}_{m.group(5)}_{m.group(6)}"
            k.update(filename=m.group(1), exposure_id=exp_id)
            exposures.setdefault(exp_id, {})[m.group(7).upper()] = k
        want = len(selected) % 8
        accepted = None
        for exp_id in sorted(exposures)[:MAX_EXPOSURES]:
            dets = exposures[exp_id]
            det = next((jd.SW_DETECTORS[(want + j) % 8] for j in range(8)
                        if jd.SW_DETECTORS[(want + j) % 8] in dets), None)
            item = dets[det]
            cache_file = cache_dir / f"{item['filename']}.json"
            if cache_file.exists():
                cached = json.loads(cache_file.read_text(encoding="utf-8"))
            else:
                try:
                    cached = {"accept": probe_file(item)}
                except (jd.DQError, subprocess.CalledProcessError, KeyError, ValueError) as exc:
                    cached = {"reject": str(exc)}
                cache_file.write_text(json.dumps(cached), encoding="utf-8")
            if "reject" in cached:
                log.write(f"{program}\t{obs}\t{item['filename']}\treject: {cached['reject']}\n")
                continue
            accepted = cached["accept"]
            break
        if accepted is None:
            if not exposures:
                log.write(f"{program}\t{obs}\t-\tno_sw_rate_in_first_visit\n")
            continue
        log.write(f"{program}\t{obs}\t{accepted['filename']}\taccept zero={accepted['stripe_zero_fraction']}\n")
        log.flush()
        selected.append(accepted)
        print(f"accept {len(selected):2d} {accepted['filename']} eff={accepted['effexptm']} "
              f"zero={accepted['stripe_zero_fraction']} {accepted['filter']} {accepted['readpatt']}", flush=True)
    log.close()
    if len(selected) < MIN_ACCEPT:
        raise SystemExit(f"only {len(selected)} exposures accepted")
    previous = {}
    if sources_path.exists():
        previous = {r["filename"]: r for r in jd.read_sources(sources_path)}
    with sources_path.open("w", encoding="utf-8") as handle:
        handle.write("\t".join(COLUMNS) + "\n")
        for row in selected:
            old = previous.get(row["filename"])
            if old and old.get("version_id") == row["version_id"] and old.get("dq_sha256"):
                row["dq_sha256"] = old["dq_sha256"]  # keep the frozen content pin
            handle.write("\t".join(row[c] for c in COLUMNS) + "\n")
    print(f"selected={len(selected)} sources={sources_path}")


def main() -> int:
    if sys.argv[1] == "run":
        run(Path(sys.argv[2]), Path(sys.argv[3]))
    else:
        raise SystemExit(f"unknown mode {sys.argv[1]}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
