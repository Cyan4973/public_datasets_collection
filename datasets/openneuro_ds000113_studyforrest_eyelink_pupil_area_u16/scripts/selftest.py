#!/usr/bin/env python3
"""Synthetic self-test of the listing parser, the pupil-field parser and the
build/verify row decoders (no network, no data files)."""
from __future__ import annotations

import gzip
import io
import sys
import tempfile
from contextlib import redirect_stdout
from pathlib import Path

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import build_pupil  # noqa: E402
import verify_pupil  # noqa: E402
from eyegaze_common import movie_runs_from_objects, parse_listing, parse_pupil_field  # noqa: E402


def expect_fail(fn, *a) -> None:
    try:
        fn(*a)
    except SystemExit:
        return
    raise AssertionError(f"expected failure for {a!r}")


def main() -> int:
    # Pupil field: exact integers only, never rounded.
    assert parse_pupil_field(b"1246.0", "t") == 1246
    assert parse_pupil_field(b"0.0", "t") == 0
    assert parse_pupil_field(b"65535.0", "t") == 65535
    assert parse_pupil_field(b"1246", "t") == 1246
    assert parse_pupil_field(b"1.246e3", "t") == 1246
    for bad in (b"12.5", b"nan", b"", b"-1.0", b"65536.0", b"inf", b"abc"):
        expect_fail(parse_pupil_field, bad, "t")

    # Listing parser: token, &quot;-quoted ETag, beh exclusion, run range.
    xml = (
        '<?xml version="1.0"?><ListBucketResult><NextContinuationToken>a+b/c=</NextContinuationToken>'
        "<IsTruncated>true</IsTruncated>"
        "<Contents><Key>ds000113/sub-01/ses-movie/func/sub-01_ses-movie_task-movie_run-3_recording-eyegaze_physio.tsv.gz</Key>"
        "<LastModified>2018-09-10T16:44:53.000Z</LastModified><ETag>&quot;0123456789abcdef0123456789abcdef&quot;</ETag>"
        "<Size>42</Size></Contents>"
        "<Contents><Key>ds000113/sub-01/beh/sub-01_task-movie_run-3_recording-eyegaze_physio.tsv.gz</Key>"
        "<LastModified>x</LastModified><ETag>&quot;ff&quot;</ETag><Size>1</Size></Contents>"
        "<Contents><Key>ds000113/sub-02/ses-movie/func/sub-01_ses-movie_task-movie_run-3_recording-eyegaze_physio.tsv.gz</Key>"
        "<LastModified>x</LastModified><ETag>&quot;ff&quot;</ETag><Size>1</Size></Contents>"
        "</ListBucketResult>"
    )
    objs, token = parse_listing(xml)
    assert token == "a+b/c=" and len(objs) == 3
    runs = movie_runs_from_objects(objs)
    assert len(runs) == 1 and runs[0]["subject"] == "sub-01" and runs[0]["run"] == "3"
    assert runs[0]["etag"] == "0123456789abcdef0123456789abcdef" and runs[0]["size"] == "42"
    _, token = parse_listing(xml.replace("<IsTruncated>true", "<IsTruncated>false"))
    assert token == ""

    # Row decoders: build and verify must agree, keep zeros in place.
    rows = ["907.7\t846.0\t499.0\t1", "\t\t0.0\t1", "910.6\t838.0\t65535.0\t2", "1.0\t2.0\t0.0\t2", "\t\t7.0\t3"]
    text = "\n".join(rows) + "\n"
    values, counts = build_pupil.decode_run(text.encode(), "syn")
    assert list(values) == [499, 0, 65535, 0, 7], list(values)
    assert counts == {"rows": 5, "blank_xy_rows": 2, "blank_xy_nonzero_pupil_rows": 1, "present_xy_zero_pupil_rows": 1}
    assert verify_pupil.pupil_values(text, "syn") == [499, 0, 65535, 0, 7]
    for bad in ("1\t2\t3.5\t1\n", "1\t2\t3.0\n", "1\t2\tnan\t1\n", "1\t2\t70000.0\t1\n", "1\t2\t\t1\n"):
        expect_fail(build_pupil.decode_run, bad.encode(), "syn")
        expect_fail(verify_pupil.pupil_values, bad, "syn")

    # Streaming gunzip in verify vs gzip.decompress in build.
    with tempfile.TemporaryDirectory() as tmp:
        p = Path(tmp) / "x.tsv.gz"
        p.write_bytes(gzip.compress(text.encode()))
        assert verify_pupil.gunzip_stream(p) == text
        p.write_bytes(gzip.compress(text.encode())[:-3])
        with redirect_stdout(io.StringIO()):
            expect_fail(verify_pupil.gunzip_stream, p)
    print("selftest ok")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
