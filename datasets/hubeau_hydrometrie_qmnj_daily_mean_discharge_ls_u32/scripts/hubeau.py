#!/usr/bin/env python3
"""Download-side helpers for the Hub'Eau QmnJ recipe (no network I/O here).

  hubeau.py batches <stations.tsv>                      -> number of 100-code batches
  hubeau.py codes <stations.tsv> <batch>                -> comma-joined station codes of a batch
  hubeau.py license <conditions-generales.html>         -> checks the Etalab reuse sentence
  hubeau.py referentiel <stations.json> <stations.tsv>  -> semantic check, logs drift vs the pin
  hubeau.py page <stations.tsv> <batch> <hdr> <body> <prev_last_key>
      validates one obs_elab.csv page and prints a JSON summary line
      (exit 1 = invalid payload)
  hubeau.py batch-check <batch_dir>                     -> DONE manifest matches page files

Every page must be the semicolon-separated, double-quoted CSV with exactly the
projected header, rows for station codes of the requested batch only, ISO dates
not after the pinned end date, a result that is empty or plain decimal text,
and strictly increasing (code_station, date_obs_elab) keys across the pages of
a batch (the server's cursor order).
"""
import gzip
import hashlib
import html
import json
import re
import sys
from pathlib import Path

BATCH_SIZE = 100
END_DATE = "2026-12-01"
HEADER = '"code_station";"date_obs_elab";"resultat_obs_elab";"code_statut";"code_qualification"'
ROW_RE = re.compile(r'^"([0-9A-Z]{10})";"(\d{4}-\d{2}-\d{2})";"([^"]*)";"(\d*)";"(\d*)"$')
NUM_RE = re.compile(r"^-?\d+(?:\.\d+)?(?:[eE][-+]?\d+)?$")
NEXT_PREFIX = "https://hubeau.eaufrance.fr/api/v2/hydrometrie/obs_elab.csv?"
LICENSE_NEEDLE = "la réutilisation des jeux de données est régie par la licence ouverte etalab"


def station_codes(tsv: str) -> list[str]:
    lines = Path(tsv).read_text(encoding="utf-8").splitlines()
    if not lines or not lines[0].startswith("code_station\t"):
        raise SystemExit("stations.tsv: bad header")
    return [line.split("\t")[0] for line in lines[1:] if line.strip()]


def batch_codes(tsv: str, batch: int) -> list[str]:
    codes = station_codes(tsv)
    chunk = codes[batch * BATCH_SIZE:(batch + 1) * BATCH_SIZE]
    if not chunk:
        raise SystemExit(f"batch {batch} out of range")
    return chunk


def read_body(path: str) -> bytes:
    raw = Path(path).read_bytes()
    if raw[:2] == b"\x1f\x8b":
        return gzip.decompress(raw)
    return raw


def parse_headers(path: str) -> tuple[int, dict]:
    """Return status and headers of the LAST response block (proxy CONNECT blocks first)."""
    blocks = []
    current = None
    for line in Path(path).read_text(encoding="iso-8859-1").splitlines():
        line = line.rstrip("\r")
        if line.startswith("HTTP/"):
            current = {"status": int(line.split()[1]), "headers": {}}
            blocks.append(current)
        elif current is not None and ":" in line:
            key, value = line.split(":", 1)
            current["headers"][key.strip().lower()] = value.strip()
    if not blocks:
        raise ValueError("no HTTP status line in header dump")
    last = blocks[-1]
    return last["status"], last["headers"]


def next_link(headers: dict) -> str | None:
    link = headers.get("link", "")
    match = re.search(r'<([^>]*)>;\s*rel="next"', link)
    if not match or match.group(1) in ("", "null"):
        return None
    url = match.group(1)
    if url.startswith("http://"):
        url = "https://" + url[len("http://"):]
    return url


def cmd_page(tsv: str, batch: int, hdr: str, body_path: str, prev_last: str) -> int:
    codes = set(batch_codes(tsv, batch))
    errors = []
    status, headers = parse_headers(hdr)
    if status not in (200, 206):
        errors.append(f"HTTP status {status}")
    nxt = next_link(headers)
    if nxt is not None:
        if not nxt.startswith(NEXT_PREFIX) or "cursor=" not in nxt or "grandeur_hydro_elab=QmnJ" not in nxt \
                or f"date_fin_obs_elab={END_DATE}" not in nxt:
            errors.append(f"unexpected next link {nxt[:200]}")
    text = read_body(body_path).decode("utf-8")
    lines = text.splitlines()
    rows = 0
    per_station: dict[str, int] = {}
    last = prev_last
    if lines:
        if lines[0] != HEADER:
            errors.append(f"unexpected CSV header {lines[0][:200]!r}")
        for number, line in enumerate(lines[1:], start=2):
            match = ROW_RE.match(line)
            if not match:
                errors.append(f"line {number}: malformed row {line[:120]!r}")
                break
            code, date, value, statut, qual = match.groups()
            if code not in codes:
                errors.append(f"line {number}: station {code} not in batch {batch}")
                break
            if date > END_DATE:
                errors.append(f"line {number}: date {date} after pinned end {END_DATE}")
                break
            if value and not NUM_RE.match(value):
                errors.append(f"line {number}: non-decimal result {value!r}")
                break
            if value and not statut:
                errors.append(f"line {number}: result without code_statut")
                break
            key = f"{code}|{date}"
            if last and key <= last:
                errors.append(f"line {number}: key {key} not after {last}")
                break
            last = key
            rows += 1
            per_station[code] = per_station.get(code, 0) + 1
    if rows == 0 and nxt is not None:
        errors.append("empty page with a next link")
    if status == 206 and nxt is None and rows > 0:
        errors.append("partial-content page without a next link")
    summary = {
        "batch": batch, "file": Path(body_path).name, "status": status, "rows": rows, "next": nxt, "last": last,
        "content_encoding": headers.get("content-encoding", ""),
        "sha256": hashlib.sha256(Path(body_path).read_bytes()).hexdigest(),
        "stations": per_station,
    }
    if errors:
        summary["errors"] = errors[:5]
        print(json.dumps(summary))
        return 1
    print(json.dumps(summary))
    return 0


def cmd_license(path: str) -> int:
    text = Path(path).read_text(encoding="utf-8", errors="replace")
    text = re.sub(r"\s+", " ", html.unescape(re.sub(r"(?s)<[^>]+>", " ", text))).lower()
    for needle in (LICENSE_NEEDLE, "y compris dans un but commercial", "etalab.gouv.fr/licence-ouverte-open-licence"):
        if needle not in text:
            print(f"license sentence missing: {needle!r}")
            return 1
    print("license_validation=ok (Licence Ouverte Etalab, commercial reuse allowed, attribution)")
    return 0


def cmd_referentiel(path: str, tsv: str) -> int:
    doc = json.loads(Path(path).read_text(encoding="utf-8"))
    rows = doc.get("data")
    if not isinstance(rows, list) or doc.get("count") != len(rows) or len(rows) < 5000:
        print(f"referentiel invalid or incomplete: count={doc.get('count')} rows={len(rows) if isinstance(rows, list) else None}")
        return 1
    live = {row.get("code_station") for row in rows}
    pinned = set(station_codes(tsv))
    print(json.dumps({
        "referentiel_stations": len(live), "pinned_stations": len(pinned),
        "pinned_missing_from_live": sorted(pinned - live)[:50], "n_pinned_missing_from_live": len(pinned - live),
        "n_live_not_pinned": len(live - pinned),
    }))
    return 0


def cmd_batch_check(batch_dir: str) -> int:
    path = Path(batch_dir)
    done = path / "DONE"
    if not done.is_file():
        return 1
    try:
        meta = json.loads(done.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return 1
    for page in meta.get("pages", []):
        file = path / page["file"]
        if not file.is_file() or hashlib.sha256(file.read_bytes()).hexdigest() != page["sha256"]:
            return 1
    return 0


def cmd_finish_batch(batch_dir: str, batch: int, summaries: str) -> int:
    """Write DONE from the per-page summary lines collected by download.sh."""
    pages = []
    stations: dict[str, int] = {}
    for line in Path(summaries).read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        item = json.loads(line)
        pages.append({"file": item["file"], "rows": item["rows"], "sha256": item["sha256"]})
        for code, count in item["stations"].items():
            stations[code] = stations.get(code, 0) + count
    meta = {"batch": batch, "end_date": END_DATE, "pages": pages,
            "rows": sum(p["rows"] for p in pages), "stations": dict(sorted(stations.items()))}
    Path(batch_dir, "DONE").write_text(json.dumps(meta, indent=1), encoding="utf-8")
    print(json.dumps({"batch": batch, "pages": len(pages), "rows": meta["rows"], "stations_with_rows": len(stations)}))
    return 0


def main() -> int:
    cmd, args = sys.argv[1], sys.argv[2:]
    if cmd == "batches":
        codes = station_codes(args[0])
        print((len(codes) + BATCH_SIZE - 1) // BATCH_SIZE)
        return 0
    if cmd == "codes":
        print(",".join(batch_codes(args[0], int(args[1]))))
        return 0
    if cmd == "license":
        return cmd_license(args[0])
    if cmd == "referentiel":
        return cmd_referentiel(args[0], args[1])
    if cmd == "page":
        return cmd_page(args[0], int(args[1]), args[2], args[3], args[4] if len(args) > 4 else "")
    if cmd == "batch-check":
        return cmd_batch_check(args[0])
    if cmd == "finish-batch":
        return cmd_finish_batch(args[0], int(args[1]), args[2])
    raise SystemExit(f"unknown command {cmd}")


if __name__ == "__main__":
    raise SystemExit(main())
