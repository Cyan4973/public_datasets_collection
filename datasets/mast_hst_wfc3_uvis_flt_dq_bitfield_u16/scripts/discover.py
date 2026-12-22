#!/usr/bin/env python3
"""Resolve sources.tsv (metadata probes only; run by discover.sh, never by download/build).

  discover.py run <discover_dir> <sources.tsv>

Network I/O goes through the curl binary (subprocess) so the user's curl configuration and
proxy apply; Python only parses what curl returned. Steps:

 1. <discover_dir>/caom.json (fetched by discover.sh): MAST Mast.Caom.Filtered list of PUBLIC
    science HST WFC3/UVIS observations with filter F606W or F814W, t_min 2009-01-01..2025-12-31
    (years 2021-2025 are queried but not used: their FLTs on the bucket are still CAL_VER 3.7.3).
 2. Keep association rows (obs_id i?????##0, i.e. ipppssoo with a trailing 0: dither/CR
    associations, processed by the pipeline AstroDrizzle step); calendar year from t_min.
 3. For each year 2009..2020, walk that year's associations in sha256(SALT + obs_id) order,
    skipping proposals already used (by this or an earlier year), until PER_YEAR = 2
    associations yield an accepted exposure (one exposure per association and per proposal):
      - range-free GET of the tiny <asn>_asn.fits table from the anonymous MAST bucket;
        the first member (table order) with MEMTYPE EXP-DTH and MEMPRSNT T is the candidate
      - range GET bytes 0-57599 of hst/public/<ipppss[:4]>/<member>/<member>_flt.fits
        (records x-amz-version-id, ETag and total size), then by versionId the headers of
        ERR1, DQ1, SCI2, ERR2, DQ2 at the offsets computed from the cards (hst_dq.walk:
        primary and extension regime checks, EXPTIME window, ASN_MTYP EXP-DTH, CRCORR OMIT)
      - CAL_VER must equal CAL_VER_PIN
      - a 64-row stripe of each DQ chip (rows 992-1055, 512 KiB) must contain AstroDrizzle CR
        flags (bit 4096), no wf3rej CR flags (bit 8192) and no negative word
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
import hst_dq as hd  # noqa: E402

BUCKET = "https://stpubdata.s3.amazonaws.com"
UA = "openzl-public-datasets-hst-wfc3-uvis-flt-dq/1.0"
YEARS = range(2009, 2021)
PER_YEAR = 2
MAX_TRIES_PER_YEAR = 80
SALT = "hst-wfc3-uvis-flt-dq:"
CAL_VER_PIN = "3.8.0 (Aug-24-2026)"
STRIPE_ROW0, STRIPE_ROWS = 992, 64
ASN_RE = re.compile(r"^i[a-z0-9]{5}[a-z0-9]{2}0$")
MEMBER_RE = re.compile(r"^i[a-z0-9]{8}$")

COLUMNS = ["filename", "url", "key", "version_id", "etag", "size_bytes", "year", "association",
           "proposal", "targname", "filter", "aperture", "exptime", "date_obs", "expstart",
           "flashlvl", "cal_ver", "opus_ver", "crds_ctx", "bpixtab",
           *hd.LAYOUT_KEYS, "headers_sha256", "stripe_zero_fraction", "dq1_sha256", "dq2_sha256"]


def curl(url: str, rng: str | None = None) -> tuple[dict, bytes]:
    args = ["curl", "--fail", "--silent", "--show-error", "--location", "--max-time", "180",
            "--retry", "5", "--retry-delay", "5", "--user-agent", UA, "--dump-header", "-", "--output", "-"]
    if rng:
        args += ["--range", rng]
    raw = subprocess.run(args + [url], capture_output=True, check=True).stdout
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


def mjd_year(mjd: float) -> int:
    # MJD 54832 = 2009-01-01; exact calendar year via ordinal arithmetic.
    import datetime
    return (datetime.date(1858, 11, 17) + datetime.timedelta(days=int(mjd))).year


def candidates(caom_path: Path) -> dict[int, list[dict]]:
    data = json.loads(caom_path.read_text(encoding="utf-8"))["data"]
    by_year: dict[int, list[dict]] = {}
    for row in data:
        oid = row.get("obs_id") or ""
        if not ASN_RE.match(oid) or row.get("dataRights") != "PUBLIC":
            continue
        if float(row.get("t_exptime") or 0) < hd.EXPTIME_MIN:
            continue
        by_year.setdefault(mjd_year(float(row["t_min"])), []).append(row)
    for year in by_year:
        by_year[year].sort(key=lambda r: hashlib.sha256((SALT + r["obs_id"]).encode()).hexdigest())
    return by_year


def asn_members(asn_id: str) -> list[tuple[str, str, bool]]:
    url = f"{BUCKET}/hst/public/{asn_id[:4]}/{asn_id}/{asn_id}_asn.fits"
    _, body = curl(url)
    buf = memoryview(body)
    _, plen = hd.parse_header(buf, 0)
    cards, hlen = hd.parse_header(buf, plen)
    if cards.get("XTENSION") != "BINTABLE":
        raise hd.DQError("asn table is not a BINTABLE")
    width, rows = int(cards["NAXIS1"]), int(cards["NAXIS2"])
    fields, pos = {}, 0
    for i in range(1, int(cards["TFIELDS"]) + 1):
        form = cards[f"TFORM{i}"].strip()
        m = re.fullmatch(r"(\d*)([AL])", form)
        if not m:
            raise hd.DQError(f"unexpected asn TFORM {form}")
        n = int(m.group(1) or 1)
        fields[cards[f"TTYPE{i}"].strip()] = (pos, n, m.group(2))
        pos += n
    if pos != width:
        raise hd.DQError("asn row width mismatch")
    start = plen + hlen
    out = []
    for r in range(rows):
        row = bytes(buf[start + r * width:start + (r + 1) * width])

        def get(name: str):
            p, n, kind = fields[name]
            return row[p:p + n].decode("ascii").strip() if kind == "A" else row[p:p + 1] == b"T"
        out.append((get("MEMNAME").lower(), get("MEMTYPE"), get("MEMPRSNT")))
    return out


def stripe_check(url: str, etag: str, data_offset: int) -> tuple[int, int]:
    start = data_offset + STRIPE_ROW0 * hd.NAXIS1 * 2
    n = STRIPE_ROWS * hd.NAXIS1 * 2
    h, raw = curl(url, f"{start}-{start + n - 1}")
    if len(raw) != n or h.get("etag", "").strip('"') != etag:
        raise hd.DQError("stripe fetch mismatch")
    words = array.array("H")
    words.frombytes(hd.decode_dq_le(raw))
    if sys.byteorder == "big":
        words.byteswap()
    if not any(w & hd.CR_DRIZZLE_BIT for w in words):
        raise hd.DQError("stripe has no AstroDrizzle CR flag (bit 4096)")
    if any(w & hd.CR_WF3REJ_BIT for w in words):
        raise hd.DQError("stripe has wf3rej CR flags (bit 8192)")
    return words.count(0), len(words)


def probe_file(member: str, year: int, asn: dict) -> dict:
    filename = f"{member}_flt.fits"
    key = f"hst/public/{member[:4]}/{member}/{filename}"
    url0 = f"{BUCKET}/{key}"
    h, head = curl(url0, "0-57599")
    if " 206" not in h["status"]:
        raise hd.DQError(f"range GET status {h['status']}")
    version = h.get("x-amz-version-id", "")
    etag = h.get("etag", "").strip('"')
    total = int(h["content-range"].rsplit("/", 1)[1])
    if not version or not etag:
        raise hd.DQError("missing version id or ETag")
    url = f"{url0}?versionId={urllib.parse.quote(version, safe='')}"
    primary, _ = hd.parse_header(memoryview(head), 0)
    hd.check_primary(primary, filename)
    if primary.get("CAL_VER") != CAL_VER_PIN:
        raise hd.DQError(f"CAL_VER {primary.get('CAL_VER')!r} != {CAL_VER_PIN!r}")
    if primary.get("ASN_ID", "").lower() != asn["obs_id"]:
        raise hd.DQError(f"ASN_ID {primary.get('ASN_ID')!r} != {asn['obs_id']}")
    pieces = {0: head}
    layout = None
    for _ in range(8):
        try:
            layout = hd.walk(hd.Pieces(pieces), filename)
            break
        except hd.DQError as exc:
            if "no fetched piece" not in str(exc):
                raise  # a header longer than 57,600 bytes would also land here: fail loudly
            off = int(str(exc).rsplit(" ", 1)[1])
            h2, body = curl(url, f"{off}-{off + 57599}")
            if h2.get("etag", "").strip('"') != etag:
                raise hd.DQError("ETag changed during probe")
            pieces[off] = body
    if layout is None:
        raise hd.DQError("header walk did not converge")
    if layout["image_end"] > total:
        raise hd.DQError("image HDUs run past the object size")
    cols = hd.layout_columns(layout)
    src = {**cols}
    P = hd.Pieces(pieces)
    hdr_digest = hashlib.sha256()
    for name, start, length in hd.piece_plan(src):
        if name in ("dq1", "dq2"):
            length = int(src[f"{name}_data_offset"]) - start
        chunk = P.view(start)[:length].tobytes()
        if len(chunk) != length:
            raise hd.DQError(f"header piece {name} truncated")
        hdr_digest.update(chunk)
    zeros = total_words = 0
    for name in ("dq1", "dq2"):
        z, n = stripe_check(url, etag, int(src[f"{name}_data_offset"]))
        zeros += z
        total_words += n
    return {
        "filename": filename, "url": url, "key": key, "version_id": version, "etag": etag,
        "size_bytes": str(total), "year": str(year), "association": asn["obs_id"],
        "proposal": primary.get("PROPOSID", ""), "targname": primary.get("TARGNAME", ""),
        "filter": primary["FILTER"], "aperture": primary["APERTURE"], "exptime": primary["EXPTIME"],
        "date_obs": primary.get("DATE-OBS", ""), "expstart": primary.get("EXPSTART", ""),
        "flashlvl": primary.get("FLASHLVL", ""), "cal_ver": primary["CAL_VER"],
        "opus_ver": primary.get("OPUS_VER", ""), "crds_ctx": primary.get("CRDS_CTX", ""),
        "bpixtab": primary.get("BPIXTAB", ""), **cols,
        "headers_sha256": hdr_digest.hexdigest(),
        "stripe_zero_fraction": f"{zeros / total_words:.6f}", "dq1_sha256": "", "dq2_sha256": "",
    }


def run(discover_dir: Path, sources_path: Path) -> None:
    by_year = candidates(discover_dir / "caom.json")
    print("associations_per_year", {y: len(by_year.get(y, [])) for y in YEARS}, flush=True)
    cache_dir = discover_dir / "probe_cache"
    cache_dir.mkdir(exist_ok=True)
    log = (discover_dir / "discover_log.tsv").open("w", encoding="utf-8")
    log.write("year\tassociation\tproposal\tmember\tverdict\n")
    selected: list[dict] = []
    used_proposals: set[str] = set()
    for year in YEARS:
        got = 0
        tries = 0
        for asn in by_year.get(year, []):
            if got >= PER_YEAR or tries >= MAX_TRIES_PER_YEAR:
                break
            prop = str(asn.get("proposal_id") or "")
            if prop in used_proposals:
                continue
            tries += 1
            cache_file = cache_dir / f"{asn['obs_id']}.json"
            if cache_file.exists():
                cached = json.loads(cache_file.read_text(encoding="utf-8"))
            else:
                member = "-"
                try:
                    members = [m for m, t, p in asn_members(asn["obs_id"]) if t == "EXP-DTH" and p]
                    if not members or not MEMBER_RE.match(members[0]):
                        raise hd.DQError("no present EXP-DTH member")
                    member = members[0]
                    cached = {"member": member, "accept": probe_file(member, year, asn)}
                except (hd.DQError, subprocess.CalledProcessError, KeyError, ValueError) as exc:
                    cached = {"member": member, "reject": str(exc)[:300]}
                cache_file.write_text(json.dumps(cached), encoding="utf-8")
            if "reject" in cached:
                log.write(f"{year}\t{asn['obs_id']}\t{prop}\t{cached['member']}\treject: {cached['reject']}\n")
                continue
            accepted = cached["accept"]
            if accepted["proposal"] != prop:
                log.write(f"{year}\t{asn['obs_id']}\t{prop}\t{cached['member']}\treject: PROPOSID mismatch\n")
                continue
            log.write(f"{year}\t{accepted['association']}\t{accepted['proposal']}\t{accepted['filename']}\t"
                      f"accept zero={accepted['stripe_zero_fraction']}\n")
            log.flush()
            used_proposals.add(prop)
            selected.append(accepted)
            got += 1
            print(f"accept {year} {accepted['filename']} asn={accepted['association']} prop={prop} "
                  f"{accepted['filter']} exp={accepted['exptime']} ap={accepted['aperture']} "
                  f"zero={accepted['stripe_zero_fraction']} tries={tries}", flush=True)
        if got < PER_YEAR:
            print(f"year {year}: only {got} accepted after {tries} associations", flush=True)
    log.close()
    if len(selected) != PER_YEAR * len(YEARS):
        raise SystemExit(f"only {len(selected)} of {PER_YEAR * len(YEARS)} exposures accepted")
    previous = {}
    if sources_path.exists():
        previous = {r["filename"]: r for r in hd.read_sources(sources_path)}
    with sources_path.open("w", encoding="utf-8") as handle:
        handle.write("\t".join(COLUMNS) + "\n")
        for row in selected:
            old = previous.get(row["filename"])
            if old and old.get("version_id") == row["version_id"]:
                row["dq1_sha256"] = old.get("dq1_sha256", "")  # keep frozen content pins
                row["dq2_sha256"] = old.get("dq2_sha256", "")
            handle.write("\t".join(row[c].replace("\t", " ") for c in COLUMNS) + "\n")
    print(f"selected={len(selected)} sources={sources_path}")


def main() -> int:
    if sys.argv[1] == "run":
        run(Path(sys.argv[2]), Path(sys.argv[3]))
    else:
        raise SystemExit(f"unknown mode {sys.argv[1]}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
