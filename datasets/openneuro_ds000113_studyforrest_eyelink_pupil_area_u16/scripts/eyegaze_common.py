"""Shared constants and helpers for the studyforrest in-scanner pupil-area recipe.

Pure standard library. Network I/O is never done here (download.sh uses curl);
these helpers only parse what curl fetched.
"""
from __future__ import annotations

import hashlib
import html
import re
from pathlib import Path

DATASET_ID = "openneuro_ds000113_studyforrest_eyelink_pupil_area_u16"
SERIES_ID = "eyelink_pupil_area_u16"
BUCKET = "https://s3.amazonaws.com/openneuro.org"
LISTING_PREFIX = "ds000113/sub-"
NATURAL_RECORD_KIND = "one_ses_movie_fmri_run_eyelink_1khz_eyegaze_recording"

# Scope: the in-scanner (ses-movie/func) eyegaze recordings only. The
# sub-*/beh/ in-lab recordings (desktop EyeLink, different optics, lighting
# and pupil-area scale) are excluded on purpose.
MOVIE_KEY_RE = re.compile(
    r"^ds000113/(sub-\d\d)/ses-movie/func/\1_ses-movie_task-movie_run-([1-8])_recording-eyegaze_physio\.tsv\.gz$"
)
EXPECTED_RUNS = 120
EXPECTED_SUBJECTS = 15
EXPECTED_DOWNLOAD_BYTES = 543_933_794

# Runs in which the tracker's loss code (pupil area 0, blank x/y) makes up
# this fraction of samples or more are tracking failures and are excluded.
ZERO_FRACTION_LIMIT = 0.80
U16_MAX = 65535
MIN_ROWS = 60_000  # one minute at 1 kHz; every real run is ~15 min
MIN_DISTINCT = 50
MIN_TRANSITION_FRACTION = 0.01

RUNS_COLUMNS = ["subject", "run", "key", "size", "etag", "last_modified"]


def load_runs(recipe_dir: Path) -> list[dict[str, str]]:
    lines = (recipe_dir / "runs.tsv").read_text(encoding="utf-8").splitlines()
    header = lines[0].split("\t")
    if header != RUNS_COLUMNS:
        raise SystemExit(f"runs.tsv header {header} != {RUNS_COLUMNS}")
    rows = [dict(zip(header, line.split("\t"))) for line in lines[1:] if line]
    if len(rows) != EXPECTED_RUNS:
        raise SystemExit(f"runs.tsv has {len(rows)} rows, expected {EXPECTED_RUNS}")
    if sum(int(r["size"]) for r in rows) != EXPECTED_DOWNLOAD_BYTES:
        raise SystemExit("runs.tsv sizes do not add up to the pinned download size")
    return rows


def local_name(row: dict[str, str]) -> str:
    return row["key"].rsplit("/", 1)[1]


def sample_stem(row: dict[str, str]) -> str:
    return f"{row['subject']}_ses-movie_task-movie_run-{row['run']}_pupil_area"


_CONTENTS_RE = re.compile(r"<Contents>(.*?)</Contents>", re.S)


def _tag(block: str, name: str) -> str:
    m = re.search(rf"<{name}>(.*?)</{name}>", block, re.S)
    if not m:
        raise ValueError(f"listing entry lacks <{name}>")
    return html.unescape(m.group(1))


def parse_listing(xml_text: str) -> tuple[list[dict[str, str]], str]:
    """Return (objects, next_continuation_token) of one ListObjectsV2 page."""
    if "<ListBucketResult" not in xml_text:
        raise ValueError("not an S3 ListBucketResult document")
    objects = []
    for block in _CONTENTS_RE.findall(xml_text):
        objects.append(
            {
                "key": _tag(block, "Key"),
                "etag": _tag(block, "ETag").strip('"'),
                "size": _tag(block, "Size"),
                "last_modified": _tag(block, "LastModified"),
            }
        )
    truncated = re.search(r"<IsTruncated>(true|false)</IsTruncated>", xml_text)
    token = re.search(r"<NextContinuationToken>(.*?)</NextContinuationToken>", xml_text, re.S)
    if truncated and truncated.group(1) == "true":
        if not token:
            raise ValueError("truncated listing without NextContinuationToken")
        return objects, html.unescape(token.group(1))
    return objects, ""


def movie_runs_from_objects(objects: list[dict[str, str]]) -> list[dict[str, str]]:
    rows = []
    for obj in objects:
        m = MOVIE_KEY_RE.match(obj["key"])
        if not m:
            continue
        rows.append(
            {
                "subject": m.group(1),
                "run": m.group(2),
                "key": obj["key"],
                "size": obj["size"],
                "etag": obj["etag"],
                "last_modified": obj["last_modified"],
            }
        )
    rows.sort(key=lambda r: (r["subject"], int(r["run"])))
    return rows


def file_digest(path: Path, algo: str) -> str:
    h = hashlib.new(algo)
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def parse_pupil_field(field: bytes, where: str) -> int:
    """Pupil area is printed as an integer-valued float ('1246.0').

    Fatal on anything that is not an exact integer in 0..65535 (blank, nan,
    inf, fractions, negatives): never round.
    """
    if field.endswith(b".0") and field[:-2].isdigit():
        value = int(field[:-2])
    else:
        try:
            as_float = float(field)
        except ValueError:
            raise SystemExit(f"{where}: pupil field {field!r} is not numeric") from None
        if as_float != as_float or as_float in (float("inf"), float("-inf")):
            raise SystemExit(f"{where}: pupil field {field!r} is not finite")
        if as_float != int(as_float):
            raise SystemExit(f"{where}: pupil field {field!r} is not integer-valued")
        value = int(as_float)
    if not 0 <= value <= U16_MAX:
        raise SystemExit(f"{where}: pupil value {value} outside 0..{U16_MAX}")
    return value
