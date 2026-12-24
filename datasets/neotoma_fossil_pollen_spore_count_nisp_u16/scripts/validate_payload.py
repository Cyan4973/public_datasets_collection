#!/usr/bin/env python3
"""Semantic validation of one Neotoma /v2.0/data/downloads/<id> payload.

Usage: validate_payload.py <payload_file> <expected_datasetid>

The payload is stored gzip-encoded as served (Content-Encoding: gzip). If the
server answered with an identity body, the file is rewritten in place as a
deterministic gzip (mtime=0) so every stored payload has the same encoding.

Exit 0 and print the sha256 of the decompressed JSON when the payload is a
usable pollen dataset. Exit 3 and print a short reason when the payload must be
rejected (not stored): status not 'success', empty data, datasetid mismatch,
datasettype not 'pollen', no samples, or undecodable JSON.
"""
import gzip
import hashlib
import json
import sys


def reject(reason: str) -> None:
    print(reason)
    sys.exit(3)


def main() -> None:
    if len(sys.argv) != 3:
        print("usage: validate_payload.py <payload_file> <expected_datasetid>", file=sys.stderr)
        sys.exit(2)
    path, expected = sys.argv[1], int(sys.argv[2])
    with open(path, "rb") as handle:
        raw = handle.read()
    if raw[:2] == b"\x1f\x8b":
        try:
            body = gzip.decompress(raw)
        except (OSError, EOFError) as exc:
            reject(f"bad_gzip:{type(exc).__name__}")
    else:
        body = raw
        with open(path, "wb") as handle:
            handle.write(gzip.compress(body, compresslevel=9, mtime=0))
    try:
        doc = json.loads(body)
    except (ValueError, UnicodeDecodeError):
        reject("bad_json")
    if not isinstance(doc, dict) or doc.get("status") != "success":
        reject(f"status_not_success:{str(doc.get('status') if isinstance(doc, dict) else type(doc).__name__)[:40]}")
    data = doc.get("data")
    if not isinstance(data, list) or not data:
        reject("empty_data")
    try:
        dataset = data[0]["site"]["collectionunit"]["dataset"]
    except (KeyError, TypeError, IndexError):
        reject("missing_dataset_path")
    if not isinstance(dataset, dict):
        reject("missing_dataset_path")
    if dataset.get("datasetid") != expected:
        reject(f"datasetid_mismatch:{dataset.get('datasetid')}")
    if dataset.get("datasettype") != "pollen":
        reject(f"datasettype:{str(dataset.get('datasettype'))[:40].replace(' ', '_')}")
    samples = dataset.get("samples")
    if not isinstance(samples, list) or not samples:
        reject("empty_samples")
    print(hashlib.sha256(body).hexdigest())


if __name__ == "__main__":
    main()
