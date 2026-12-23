#!/usr/bin/env python3
"""Resolve sources.tsv (metadata probes only; run by discover.sh, never by download/build).

  discover.py run <discover_dir> <sources.tsv>

Network I/O goes through the curl binary (subprocess) so the user's curl configuration and
proxy apply; Python only parses what curl returned. Steps:

 1. <discover_dir>/caom.json (fetched by discover.sh): MAST Mast.Caom.Filtered list of PUBLIC
    level-3 JWST NIRCAM/IMAGE observations.
 2. Keep observation-level (jwPPPPP-oOOO_tTTT_nircam_<a>-<b>) products whose <b> is a NIRCam
    long-wave filter and <a> is CLEAR or a LW narrow-band pupil filter, with no subarray,
    grism or detector suffix (full-frame LW imaging mosaics only). Per program, candidates are
    ordered by t_exptime descending (then obs_id) and at most MAX_TRIES are probed. Only
    MODULE = MULTIPLE mosaics (both LW detectors) are kept.
 3. Programs are walked in sha256(SALT + program) order (fixed pseudo-random spread over the
    archive). Per candidate:
      - range GET bytes 0-57599 of jwst/public/jwPPPPP/L3/t/oOOO/<obs_id>_i2d.fits, recording
        x-amz-version-id, ETag and the total size from Content-Range
      - by versionId, range GETs of each next header (offset = header offset + header length +
        data length padded to 2,880) until EXTNAME CON and EXTNAME HDRTAB have been seen;
        regime checks in i2d_fits.walk (primary cards, CON BITPIX 32, NAXIS3 1, no BZERO,
        BSCALE or BLANK)
      - selection (i2d_fits.check_selection): HDRTAB NAXIS2 (= number of input exposures =
        number of context bits) in [17, 32]; CON plane <= MAX_CON_BYTES
      - a 16-row CON stripe through the mosaic centre must reach a word > 0xFFFF and have a
        zero fraction <= MAX_STRIPE_ZERO
      - dither-template de-duplication: the template key (n_inputs, PATTTYPE, PRIDTPTS,
        NUMDTHPT, SUBPXPAT, SUBPXPTS, SMGRDPAT, EXPRIPAR; card value, "" when absent) must
        differ from that of every already accepted mosaic ("reject: template duplicate"):
        mosaics of one NIRCam dither template have near-identical CON planes
      - band near-duplicate pre-check (the template cards do not capture every case, e.g. a
        FULLBOX 4x3 mosaic labelled SMALL-GRID-DITHER vs STANDARD): three BAND_ROWS-row CON
        bands at the mosaic centre and +-BAND_SPACING rows are range-read (cached under
        <discover_dir>/bands/) and compared with the bands of every accepted mosaic with the
        same input count, centre-aligned, dy/dx searched within +-16 px (2-px steps, every 7th
        column, refined +-2 px), equal-word fraction over positions where either word is
        nonzero on every 2nd inner band row. >= BAND_MAX rejects ("reject: band near-duplicate").
        Calibrated on the 20 planes of the first download: same-template pairs 0.977-0.995,
        distinct-template pairs <= 0.967 on this band metric (it runs 0.01-0.035 above the
        whole-plane metric that verify.py enforces at 0.95).
    The first passing candidate of a program is accepted; the walk stops at TARGET accepts or
    when the next accept would push the CON total past BYTE_BUDGET.
    HTTP 4xx replies (e.g. an object absent from the bucket) are deterministic rejections and
    are cached; transient curl failures (5xx, timeouts, connection errors, after curl's own
    retries) are retried TRANSIENT_TRIES times and then abort the run; they are never cached.
 4. Write sources.tsv with the version-pinned URL and the byte layout of every selected file.
"""
from __future__ import annotations

import array
import hashlib
import json
import re
import subprocess
import sys
import time
import urllib.parse
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import i2d_fits as fx  # noqa: E402

BUCKET = "https://stpubdata.s3.amazonaws.com"
UA = "openzl-public-datasets-jwst-nircam-i2d-con/1.0"
TARGET = 20
MIN_ACCEPT = 14
BYTE_BUDGET = 900_000_000
MAX_TRIES = 3
MAX_STRIPE_ZERO = 0.80
STRIPE_ROWS = 16
SALT = "jwst-nircam-lw-i2d-con:"
TRANSIENT_TRIES = 4
BAND_ROWS = 64
BAND_MARGIN = 20
BAND_SPACING = 600
BAND_MAX = 0.97
TEMPLATE_CARDS = ("PATTTYPE", "PRIDTPTS", "NUMDTHPT", "SUBPXPAT", "SUBPXPTS", "SMGRDPAT", "EXPRIPAR")
LW_RE = r"f(?:2[5-9]\d|[34]\d\d)[wmn]2?"
OBS_RE = re.compile(rf"^jw(\d{{5}})-o(\d{{3}})_t(\d{{3}})_nircam_(clear|{LW_RE})-({LW_RE})$")

COLUMNS = ["filename", "url", "key", "version_id", "etag", "size_bytes", "last_modified",
           "program", "observation", "target_id", "filter", "pupil", "module", "n_inputs", "ndriz",
           "date_obs", "cal_ver", "crds_ctx", "sdp_ver", "con_header_offset", "con_header_len",
           "con_data_offset", "naxis1", "naxis2", "con_bytes", "con_sha256", "hdu_layout",
           "headers_sha256", "stripe_max", "stripe_zero_fraction"] + [c.lower() for c in TEMPLATE_CARDS] + [
           "band_dup_max", "band_dup_peer"]


class Transient(Exception):
    """A curl failure that is not an HTTP 4xx reply (never cached as a rejection)."""


def template_key(row: dict) -> tuple:
    return (row["n_inputs"],) + tuple(row[c.lower()] for c in TEMPLATE_CARDS)


def curl(url: str, rng: str | None = None) -> tuple[dict, bytes]:
    args = ["curl", "--fail", "--silent", "--show-error", "--location", "--max-time", "180",
            "--retry", "5", "--retry-delay", "5", "--user-agent", UA, "--dump-header", "-", "--output", "-"]
    if rng:
        args += ["--range", rng]
    proc = subprocess.run(args + [url], capture_output=True)
    if proc.returncode != 0:
        err = proc.stderr.decode("utf-8", "replace").strip()
        m = re.search(r"returned error: (\d{3})", err)
        if proc.returncode == 22 and m and m.group(1).startswith("4"):
            raise fx.I2DError(f"HTTP {m.group(1)} for {url}")
        raise Transient(f"curl exit {proc.returncode}: {err[-200:]}")
    raw = proc.stdout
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


def candidates(caom_path: Path) -> list[tuple[str, list[tuple[str, str, float]]]]:
    data = json.loads(caom_path.read_text(encoding="utf-8"))["data"]
    per: dict[str, dict[str, tuple[str, float]]] = {}
    for row in data:
        oid = row.get("obs_id") or ""
        m = OBS_RE.match(oid)
        if not m:
            continue
        program, obs = m.group(1), m.group(2)
        texp = float(row.get("t_exptime") or 0.0)
        per.setdefault(program, {})[oid] = (obs, texp)
    order = sorted(per, key=lambda p: hashlib.sha256((SALT + p).encode()).hexdigest())
    out = []
    for p in order:
        items = sorted(per[p].items(), key=lambda kv: (-kv[1][1], kv[0]))
        out.append((p, [(oid, obs, texp) for oid, (obs, texp) in items]))
    return out


def walk_remote(url: str, etag: str, total: int, filename: str, head: bytes) -> tuple[dict, dict]:
    """Range-fetch header pieces of one pinned object until the EXTNAME walk reaches HDRTAB."""
    pieces = {0: head}
    for _ in range(16):
        try:
            layout = fx.walk(fx.Pieces(pieces), filename)
            break
        except fx.I2DError as exc:
            msg = str(exc)
            m = re.search(r"(no fetched piece covers offset|header incomplete at offset) (\d+)", msg)
            if not m:
                raise
            off = int(m.group(2))
            have = int(msg.rsplit(" ", 1)[1]) if "incomplete" in msg else 0
            size = max(11520, have * 4)
            if off >= total:
                raise fx.I2DError(f"walk ran past end of file ({off} >= {total})")
            h2, body = curl(url, f"{off}-{min(total, off + size) - 1}")
            if h2.get("etag", "").strip('"') != etag:
                raise fx.I2DError("ETag changed during probe")
            pieces[off] = body
    else:
        raise fx.I2DError("header walk did not converge")
    return layout, pieces


def header_pieces(layout: dict, pieces: dict) -> list[tuple[str, int, bytes]]:
    view = fx.Pieces(pieces)
    out = [("PRIMARY", 0, view.view(0)[:layout["primary_len"]].tobytes())]
    for hdu in layout["hdus"]:
        out.append((hdu["extname"], hdu["header_offset"],
                    view.view(hdu["header_offset"])[:hdu["header_len"]].tobytes()))
    return out


def finalize(row: dict) -> dict:
    """Re-walk a selected object by versionId and pin every header piece (layout + SHA-256)."""
    total = int(row["size_bytes"])
    h, head = curl(row["url"], "0-57599")
    if h.get("etag", "").strip('"') != row["etag"] or h.get("x-amz-version-id") != row["version_id"]:
        raise fx.I2DError(f"{row['filename']}: ETag/version changed since probe")
    layout, pieces = walk_remote(row["url"], row["etag"], total, row["filename"], head)
    hp = header_pieces(layout, pieces)
    if any(len(b) == 0 or len(b) % fx.BLOCK for _, _, b in hp):
        raise fx.I2DError("truncated header piece")
    if str(layout["con"]["data_offset"]) != row["con_data_offset"] or str(layout["inputs"]) != row["n_inputs"]:
        raise fx.I2DError(f"{row['filename']}: layout changed since probe")
    row = dict(row)
    row["hdu_layout"] = ";".join(f"{n}:{o}:{len(b)}" for n, o, b in hp)
    row["headers_sha256"] = hashlib.sha256(b"".join(b for _, _, b in hp)).hexdigest()
    return row


def probe_headers(obs_id: str, program: str, obs: str) -> dict:
    filename = f"{obs_id}_i2d.fits"
    key = f"jwst/public/jw{program}/L3/t/o{obs}/{filename}"
    url0 = f"{BUCKET}/{key}"
    h, head = curl(url0, "0-57599")
    if " 206" not in h["status"]:
        raise fx.I2DError(f"range GET status {h['status']}")
    version = h.get("x-amz-version-id", "")
    etag = h.get("etag", "").strip('"')
    total = int(h["content-range"].rsplit("/", 1)[1])
    if not version or not etag:
        raise fx.I2DError("missing version id or ETag")
    url = f"{url0}?versionId={urllib.parse.quote(version, safe='')}"
    layout, pieces = walk_remote(url, etag, total, filename, head)
    p = layout["primary"]
    con = layout["con"]
    return {
        "filename": filename, "url": url, "key": key, "version_id": version, "etag": etag,
        "size_bytes": str(total), "last_modified": h.get("last-modified", ""),
        "program": p.get("PROGRAM", ""), "observation": p.get("OBSERVTN", ""),
        "target_id": obs_id.split("_")[1], "filter": p.get("FILTER", ""), "pupil": p.get("PUPIL", ""),
        "module": p.get("MODULE", ""), "n_inputs": str(layout["inputs"]), "ndriz": p.get("NDRIZ", ""),
        "date_obs": p.get("DATE-OBS", ""), "cal_ver": p.get("CAL_VER", ""),
        "crds_ctx": p.get("CRDS_CTX", ""), "sdp_ver": p.get("SDP_VER", ""),
        "con_header_offset": str(con["header_offset"]), "con_header_len": str(con["header_len"]),
        "con_data_offset": str(con["data_offset"]), "naxis1": str(layout["naxis1"]),
        "naxis2": str(layout["naxis2"]), "con_bytes": str(con["data_len"]),
        **{c.lower(): p.get(c, "") for c in TEMPLATE_CARDS},
        "_hdus": [(x["extname"], x["header_offset"]) for x in layout["hdus"]],
    }


def probe_stripe(row: dict) -> tuple[int, float]:
    n1, n2 = int(row["naxis1"]), int(row["naxis2"])
    r0 = max(0, n2 // 2 - STRIPE_ROWS // 2)
    start = int(row["con_data_offset"]) + r0 * n1 * 4
    want = STRIPE_ROWS * n1 * 4
    h, body = curl(row["url"], f"{start}-{start + want - 1}")
    if len(body) != want or h.get("etag", "").strip('"') != row["etag"]:
        raise fx.I2DError("stripe fetch mismatch")
    words = array.array("I")
    words.frombytes(body)
    if sys.byteorder == "little":
        words.byteswap()
    return max(words), words.count(0) / len(words)


def band_starts(n2: int) -> list[int]:
    return [n2 // 2 + k - BAND_ROWS // 2 for k in (-BAND_SPACING, 0, BAND_SPACING)]


def fetch_bands(row: dict, band_dir: Path) -> dict[int, array.array]:
    """{row index: native int32 row} for the rows of three CON bands (cached raw big-endian bytes)."""
    n1, n2 = int(row["naxis1"]), int(row["naxis2"])
    out: dict[int, array.array] = {}
    for y0 in band_starts(n2):
        path = band_dir / f"{row['filename'][:-5]}_{row['version_id'][:12]}_{y0}.be"
        want = BAND_ROWS * n1 * 4
        if not path.exists() or path.stat().st_size != want:
            start = int(row["con_data_offset"]) + y0 * n1 * 4
            h, body = curl(row["url"], f"{start}-{start + want - 1}")
            if len(body) != want or h.get("etag", "").strip('"') != row["etag"]:
                raise fx.I2DError("band fetch mismatch")
            path.write_bytes(body)
        words = array.array("i")
        words.frombytes(path.read_bytes())
        if sys.byteorder == "little":
            words.byteswap()
        for i in range(BAND_ROWS):
            out[y0 + i] = words[i * n1:(i + 1) * n1]
    return out


def _band_score(ra_rows: dict, wa: int, rb_rows: dict, wb: int, dy: int, dx: int, xstep: int) -> float:
    eq = n = 0
    x0, x1 = max(0, -dx), min(wa, wb - dx)
    if x1 - x0 < 100:
        return 0.0
    for y, ra in ra_rows.items():
        rb = rb_rows.get(y + dy)
        if rb is None:
            continue
        a = ra[x0:x1:xstep]
        b = rb[x0 + dx:x1 + dx:xstep]
        n += sum(1 for u, v in zip(a, b) if u or v)
        eq += sum(1 for u, v in zip(a, b) if u == v and u)
    return eq / n if n else 0.0


def band_similarity(row_a: dict, bands_a: dict, row_b: dict, bands_b: dict) -> float:
    ha, wa = int(row_a["naxis2"]), int(row_a["naxis1"])
    hb, wb = int(row_b["naxis2"]), int(row_b["naxis1"])
    inner = {}
    for y0 in band_starts(ha):
        for y in range(y0 + BAND_MARGIN, y0 + BAND_ROWS - BAND_MARGIN, 2):
            inner[y] = bands_a[y]
    cy, cx = (hb - ha) // 2, (wb - wa) // 2
    best = (-1.0, cy, cx)
    for dy in range(cy - 16, cy + 17, 2):
        for dx in range(cx - 16, cx + 17, 2):
            sc = _band_score(inner, wa, bands_b, wb, dy, dx, 7)
            if sc > best[0]:
                best = (sc, dy, dx)
    _, by, bx = best
    for dy in range(by - 2, by + 3):
        for dx in range(bx - 2, bx + 3):
            sc = _band_score(inner, wa, bands_b, wb, dy, dx, 7)
            if sc > best[0]:
                best = (sc, dy, dx)
    return _band_score(inner, wa, bands_b, wb, best[1], best[2], 1)


def probe_template(row: dict) -> None:
    """Add the dither-template cards to a probe cached before they were recorded."""
    h, head = curl(row["url"], "0-57599")
    if h.get("etag", "").strip('"') != row["etag"] or h.get("x-amz-version-id") != row["version_id"]:
        raise fx.I2DError("ETag/version changed since probe")
    primary, _ = fx.parse_header(head, 0)
    fx.check_primary(primary, row["filename"])
    for c in TEMPLATE_CARDS:
        row[c.lower()] = primary.get(c, "")


def retrying(fn, *args):
    for attempt in range(1, TRANSIENT_TRIES + 1):
        try:
            return fn(*args)
        except Transient as exc:
            print(f"transient failure (attempt {attempt}/{TRANSIENT_TRIES}): {exc}", flush=True)
            if attempt == TRANSIENT_TRIES:
                raise SystemExit(f"aborting: transient failure persists: {exc}")
            time.sleep(30 * attempt)


def run(discover_dir: Path, sources_path: Path) -> None:
    cands = candidates(discover_dir / "caom.json")
    print(f"programs_with_lw_full_imaging={len(cands)} observations={sum(len(c) for _, c in cands)}", flush=True)
    cache_dir = discover_dir / "probe_cache"
    cache_dir.mkdir(exist_ok=True)
    band_dir = discover_dir / "bands"
    band_dir.mkdir(exist_ok=True)
    band_cache: dict[str, dict] = {}
    log = (discover_dir / "discover_log.tsv").open("w", encoding="utf-8")
    log.write("program\tobs_id\tn_inputs\tmodule\tcon_bytes\tverdict\n")
    selected: list[dict] = []
    keys: dict[tuple, str] = {}
    total = 0
    stop = False
    for program, items in cands:
        if stop or len(selected) >= TARGET:
            break
        for obs_id, obs, texp in items[:MAX_TRIES]:
            cache_file = cache_dir / f"{obs_id}.json"
            cached = None
            if cache_file.exists():
                cached = json.loads(cache_file.read_text(encoding="utf-8"))
                if cached.get("reject", "").startswith("CalledProcessError"):
                    cached = None  # unclassified curl failure from an older run: re-probe
            if cached is None:
                try:
                    cached = {"probe": retrying(probe_headers, obs_id, program, obs)}
                except (fx.I2DError, KeyError, ValueError) as exc:
                    cached = {"reject": f"{type(exc).__name__}: {exc}"}
                cache_file.write_text(json.dumps(cached), encoding="utf-8")
            if "reject" in cached:
                log.write(f"{program}\t{obs_id}\t-\t-\t-\treject: {cached['reject'][:160]}\n")
                continue
            row = cached["probe"]
            info = f"{program}\t{obs_id}\t{row['n_inputs']}\t{row['module']}\t{row['con_bytes']}"
            n = int(row["n_inputs"])
            if row["module"] not in fx.MODULES:
                log.write(f"{info}\treject: MODULE {row['module']}\n")
                continue
            if not fx.MIN_INPUTS <= n <= fx.MAX_INPUTS:
                log.write(f"{info}\treject: inputs {n}\n")
                continue
            if int(row["con_bytes"]) > fx.MAX_CON_BYTES:
                log.write(f"{info}\treject: con_bytes > {fx.MAX_CON_BYTES}\n")
                continue
            if any(c.lower() not in row for c in TEMPLATE_CARDS):
                try:
                    retrying(probe_template, row)
                except fx.I2DError as exc:
                    log.write(f"{info}\treject: template probe {exc}\n")
                    continue
                cache_file.write_text(json.dumps({"probe": row}), encoding="utf-8")
            key = template_key(row)
            if key in keys:
                log.write(f"{info}\treject: template duplicate of {keys[key]} {key}\n")
                continue
            if "stripe_max" not in row:
                try:
                    smax, szero = retrying(probe_stripe, row)
                except fx.I2DError as exc:
                    log.write(f"{info}\treject: stripe {exc}\n")
                    continue
                row["stripe_max"], row["stripe_zero_fraction"] = str(smax), f"{szero:.6f}"
                cache_file.write_text(json.dumps({"probe": row}), encoding="utf-8")
            if int(row["stripe_max"]) <= 0xFFFF or float(row["stripe_zero_fraction"]) > MAX_STRIPE_ZERO:
                log.write(f"{info}\treject: stripe max={int(row['stripe_max']):#x} zero={row['stripe_zero_fraction']}\n")
                continue
            peers = [r for r in selected if r["n_inputs"] == row["n_inputs"]]
            dup = (0.0, "none")  # never an empty last column: sources.tsv must not end rows in a tab
            try:
                for r in [row] + peers:
                    if r["filename"] not in band_cache:
                        band_cache[r["filename"]] = retrying(fetch_bands, r, band_dir)
                for r in peers:
                    sc = band_similarity(row, band_cache[row["filename"]], r, band_cache[r["filename"]])
                    if sc > dup[0]:
                        dup = (sc, r["filename"][:-9])
            except fx.I2DError as exc:
                log.write(f"{info}\treject: band probe {exc}\n")
                continue
            if dup[0] >= BAND_MAX:
                log.write(f"{info}\treject: band near-duplicate of {dup[1]} ({dup[0]:.4f} >= {BAND_MAX})\n")
                print(f"band near-duplicate {obs_id} ~ {dup[1]} {dup[0]:.4f}", flush=True)
                continue
            row["band_dup_max"], row["band_dup_peer"] = f"{dup[0]:.4f}", dup[1]
            if total + int(row["con_bytes"]) > BYTE_BUDGET:
                log.write(f"{info}\tbudget_stop\n")
                stop = True
                break
            log.write(f"{info}\taccept\n")
            log.flush()
            row["con_sha256"] = ""
            selected.append(row)
            keys[key] = obs_id
            total += int(row["con_bytes"])
            print(f"accept {len(selected):2d} {row['filename']} inputs={n} module={row['module']} "
                  f"shape={row['naxis1']}x{row['naxis2']} max={int(row['stripe_max']):#x} "
                  f"zero={row['stripe_zero_fraction']} band_dup={row['band_dup_max']}:{row['band_dup_peer']} "
                  f"cal={row['cal_ver']} total={total}", flush=True)
            break
    log.close()
    if len(selected) < MIN_ACCEPT:
        raise SystemExit(f"only {len(selected)} mosaics accepted")
    previous = {}
    if sources_path.exists():
        previous = {r["filename"]: r for r in fx.read_sources(sources_path)}
    with sources_path.open("w", encoding="utf-8") as handle:
        handle.write("\t".join(COLUMNS) + "\n")
        for row in selected:
            row.update(retrying(finalize, row))
            old = previous.get(row["filename"])
            if old and old.get("version_id") == row["version_id"] and old.get("con_sha256"):
                row["con_sha256"] = old["con_sha256"]  # keep the frozen content pin
            handle.write("\t".join(row[c] for c in COLUMNS) + "\n")
    print(f"selected={len(selected)} con_bytes_total={total} sources={sources_path}")


def main() -> int:
    if sys.argv[1] == "run":
        run(Path(sys.argv[2]), Path(sys.argv[3]))
    else:
        raise SystemExit(f"unknown mode {sys.argv[1]}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
