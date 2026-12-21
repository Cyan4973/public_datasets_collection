"""Semantic validation of the downloaded resources (called by download.sh and build.sh).

Usage:
  check_download.py card    <dataset_card.md> <compression_config.yaml>
  check_download.py footer  <resources.json> <name> <tail_file>
  check_download.py range   <resources.json> <name> <tail_file> <range_file>

`footer` checks the pinned footer bytes and every pinned column-chunk fact.
`range` checks the byte range [0, logprobs chunk end): PAR1 magic, exact size,
and walks every page header of the input_ids and compressed_logprobs column
chunks (header-only Thrift parse) so that page sizes tile each chunk exactly
and page num_values sum to the pinned totals. It records the range SHA-256 in
<range_file>.sha256 and enforces it when resources.json pins one.
"""

from __future__ import annotations

import hashlib
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import glmpq  # noqa: E402

LOGPROB_PATH = "compressed_logprobs.list.element.list.element"
IDS_PATH = "input_ids.list.element"
EXPECTED_LEAVES = [
    {"path": IDS_PATH, "type": 2, "max_def": 3, "max_rep": 1},
    {"path": LOGPROB_PATH, "type": 1, "max_def": 5, "max_rep": 2},
    {"path": "bytepacked_indices.list.element.list.element", "type": 1, "max_def": 5, "max_rep": 2},
]


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        while block := fh.read(8 << 20):
            h.update(block)
    return h.hexdigest()


def pinned(resources_path, name):
    res = json.loads(Path(resources_path).read_text())
    for f in res["parquet_files"]:
        if f["name"] == name:
            return f
    raise SystemExit(f"{name} is not a pinned parquet file")


def parse_footer(pin, tail_path):
    tail = Path(tail_path).read_bytes()
    if len(tail) != pin["footer_len"] + 8:
        raise SystemExit(f"{pin['name']}: footer tail has {len(tail)} bytes, expected {pin['footer_len'] + 8}")
    digest = hashlib.sha256(tail).hexdigest()
    if digest != pin["footer_tail_sha256"]:
        raise SystemExit(f"{pin['name']}: footer SHA-256 mismatch {digest}")
    meta, footer_start = glmpq.read_footer(tail, pin["size"])
    if footer_start != pin["size"] - 8 - pin["footer_len"]:
        raise SystemExit("footer offset mismatch")
    if meta[3] != pin["num_rows"]:
        raise SystemExit(f"{pin['name']}: num_rows {meta[3]} != {pin['num_rows']}")
    if glmpq.schema_leaf_levels(meta) != EXPECTED_LEAVES:
        raise SystemExit(f"{pin['name']}: schema leaves changed: {glmpq.schema_leaf_levels(meta)}")
    groups = glmpq.row_group_columns(meta)
    if len(groups) != 1 or groups[0][0] != pin["num_rows"]:
        raise SystemExit(f"{pin['name']}: expected one row group of {pin['num_rows']} rows")
    cols = groups[0][1]
    for key, path in (("input_ids", IDS_PATH), ("logprobs", LOGPROB_PATH)):
        col = cols[path]
        want = pin[key]
        if (glmpq.chunk_start(col), col["compressed"], col["num_values"], col["codec"]) != (
            want["start"], want["compressed"], want["num_values"], 1
        ):
            raise SystemExit(f"{pin['name']}: column {path} facts changed: {col}")
    lp = pin["logprobs"]
    if lp["start"] + lp["compressed"] != pin["range_end_exclusive"]:
        raise SystemExit("pinned range end does not match the logprobs chunk end")
    if pin["input_ids"]["start"] + pin["input_ids"]["compressed"] != lp["start"]:
        raise SystemExit("input_ids chunk is not contiguous with the logprobs chunk")
    if lp["num_values"] % 256:
        raise SystemExit("logprobs num_values is not a multiple of 256 bytes per position")
    return meta, cols


def walk_headers(buf, col):
    """Header-only page walk; returns (pages, values)."""
    pos = glmpq.chunk_start(col)
    end = pos + col["compressed"]
    pages = values = 0
    while pos < end:
        reader = glmpq.CompactReader(buf, pos)
        ph = reader.struct()
        pt, comp = ph[1], ph[3]
        if pt == 0:
            values += ph[5][1]
        elif pt == 3:
            values += ph[8][1]
        elif pt != 2:
            raise SystemExit(f"unexpected page type {pt} in {col['path']}")
        pos = reader.pos + comp
        pages += 1
    if pos != end:
        raise SystemExit(f"pages of {col['path']} do not tile the chunk exactly")
    if values != col["num_values"]:
        raise SystemExit(f"{col['path']}: page num_values sum {values} != {col['num_values']}")
    return pages, values


def cmd_card(card_path, config_path):
    card = Path(card_path).read_text(encoding="utf-8")
    m = re.match(r"^---\n(.*?)\n---\n", card, re.S)
    if not m or not re.search(r"^license:\s*mit\s*$", m.group(1), re.M):
        raise SystemExit("dataset card front matter no longer declares license: mit")
    for needle in ("zai-org/GLM-4.7-FP8", "DistillKit"):
        if needle not in card:
            raise SystemExit(f"dataset card does not mention {needle}")
    cfg = {}
    for line in Path(config_path).read_text(encoding="utf-8").splitlines():
        if ":" in line:
            k, v = line.split(":", 1)
            cfg[k.strip()] = v.strip()
    want = {
        "exact_dtype": "bfloat16",
        "exact_k": "128",
        "k": "128",
        "delta_encoding": "false",
        "polynomial_terms": "[]",
        "residual_bins": "[]",
    }
    for k, v in want.items():
        if cfg.get(k) != v:
            raise SystemExit(f"compression_config.yaml {k}={cfg.get(k)!r}, expected {v!r}")
    print("card_validation=ok license=mit teacher=zai-org/GLM-4.7-FP8 exact_dtype=bfloat16 exact_k=k=128 delta_encoding=false")


def cmd_footer(resources_path, name, tail_path):
    pin = pinned(resources_path, name)
    parse_footer(pin, tail_path)
    print(f"footer_validation=ok file={name} num_rows={pin['num_rows']} logprob_values={pin['logprobs']['num_values']}")


def cmd_range(resources_path, name, tail_path, range_path):
    pin = pinned(resources_path, name)
    _, cols = parse_footer(pin, tail_path)
    size = Path(range_path).stat().st_size
    if size != pin["range_end_exclusive"]:
        raise SystemExit(f"{name}: range file has {size} bytes, expected {pin['range_end_exclusive']}")
    buf = Path(range_path).read_bytes()
    if buf[:4] != glmpq.MAGIC:
        raise SystemExit(f"{name}: range does not start with PAR1")
    p_ids, _ = walk_headers(buf, cols[IDS_PATH])
    p_lp, v_lp = walk_headers(buf, cols[LOGPROB_PATH])
    digest = hashlib.sha256(buf).hexdigest()
    Path(str(range_path) + ".sha256").write_text(f"{digest}  {Path(range_path).name}\n")
    if pin["range_sha256"] and digest != pin["range_sha256"]:
        raise SystemExit(f"{name}: range SHA-256 {digest} != pinned {pin['range_sha256']}")
    print(
        f"range_validation=ok file={name} bytes={size} input_ids_pages={p_ids} "
        f"logprob_pages={p_lp} logprob_values={v_lp} sha256={digest} "
        f"pinned={'yes' if pin['range_sha256'] else 'no (recorded)'}"
    )


def main(argv):
    if len(argv) >= 2 and argv[1] == "card" and len(argv) == 4:
        cmd_card(argv[2], argv[3])
    elif len(argv) == 5 and argv[1] == "footer":
        cmd_footer(argv[2], argv[3], argv[4])
    elif len(argv) == 6 and argv[1] == "range":
        cmd_range(argv[2], argv[3], argv[4], argv[5])
    else:
        raise SystemExit(__doc__)


if __name__ == "__main__":
    main(sys.argv)
