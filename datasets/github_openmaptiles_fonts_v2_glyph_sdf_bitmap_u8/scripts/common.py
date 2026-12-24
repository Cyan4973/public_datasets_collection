"""Shared constants for the OpenMapTiles fonts v2.0 glyph SDF recipe.

Only pins and the fontstack table live here; build (omt_build.py) and verify
(omt_verify.py) carry their own, independently written ZIP and protobuf
decoders.
"""
from __future__ import annotations

import csv
import hashlib
from pathlib import Path

DATASET_ID = "github_openmaptiles_fonts_v2_glyph_sdf_bitmap_u8"
SERIES_ID = "glyph_sdf_u8"
TAG_COMMIT = "a4f9e7cf18aa382945c0a912f3022ba94a0b1d52"

ZIP_NAME = "v2.0.zip"
ZIP_BYTES = 73756700
# SHA-256 of the ZIP central directory + end-of-central-directory record
# (bytes 72102843..73756699), which holds the CRC-32 and sizes of every member.
ZIP_CD_OFFSET = 72102843
ZIP_CD_SHA256 = "6787e2d1bc605b121245c4e32ec7f7a007e67b95dcca6241605280ac2ef7bc44"
# Full-file SHA-256, pinned from the 2026-12-23 driver download (also in
# manifest.toml).
ZIP_SHA256 = "3a7a6c2dcd940a840aa6ffac8f39758252a667a0b329945b071fb44bf00e7f47"
ZIP_ENTRIES = 14649  # 57 directory entries + 57 x 256 range files

# fontnik writes the source font's internal "family style" name(s) into each
# PBF header (comma-joined for merged stacks: the three Noto Sans stacks list
# Noto Sans first, then their 22 script fallbacks), while generate.js names the
# directory after the font file. The primary header name must equal the
# directory name except for these three spellings, observed in every one of
# their 256 range files in the pinned ZIP (2026-12-23 survey).
HEADER_NAME_ALIASES = {
    "Open Sans Extra Bold": "Open Sans Extrabold",
    "Open Sans Extra Bold Italic": "Open Sans Extrabold Italic",
    "PT Sans Caption Web Bold": "PT Sans Caption Bold",
}

RANGE_STARTS = tuple(range(0, 65536, 256))
RANGE_FILES = tuple(f"{s}-{s + 255}.pbf" for s in RANGE_STARTS)

# Repository documents fetched at the v2.0 tag commit, pinned by git blob SHA-1.
DOCS = {
    "README.md": "7dde9c4d1b1d40d6927d4330f0b5102c79464895",
    "generate.js": "ca865f9503c88d16f55d5be90079e25588a5ca3f",
    "package.json": "17b4cbf887052dad11232b96a7e64306d6879d4d",
    "noto-sans/fonts.json": "315b0fad6fc2989e07f257154bc5ffaaac3ce31b",
    "noto-sans/LICENSE": "d952d62c065f3f35fb83a173496e90b21525aef3",
    "metropolis/SIL Open Font License.txt": "2608640acaf6cf07b1983d0bc3429581279fc149",
    "open-sans/LICENSE.txt": "75b52484ea471f882c29e02693b4f02dba175b5e",
    "open-sans/Apache License.txt": "989e2c59e973a05cfbfe9de678b7f2af777b0713",
    "pt-sans/OFL.txt": "7b7cfbee39c52f036f5d8655431c6e4928c2df5c",
    "roboto/LICENSE.txt": "d645695673349e3947e8e5ae42332d0ac3164cd7",
    "roboto/COPYRIGHT.txt": "a7ef69930cbf0443dadde55288eff550c7929925",
}

# Sentences that must appear in the pinned documents (whitespace-normalized).
DOC_SENTENCES = {
    "README.md": ["All fonts are either licensed under OFL or Apache.", "fontnik"],
    "generate.js": ["fontnik.range(", "glyphCompose.combine("],
    "package.json": ['"fontnik": "0.5.0"'],
    "noto-sans/LICENSE": ["This Font Software is licensed under the SIL Open Font License, Version 1.1."],
    "metropolis/SIL Open Font License.txt": ["This Font Software is licensed under the SIL Open Font License, Version 1.1."],
    "pt-sans/OFL.txt": ["This Font Software is licensed under the SIL Open Font License, Version 1.1"],
    "open-sans/LICENSE.txt": ["Apache License", "Version 2.0, January 2004"],
    "roboto/LICENSE.txt": ["Apache License", "Version 2.0, January 2004"],
}

# Duplicate policy:
# 1. A fontstack whose decoded SDF payload is byte-identical to an earlier
#    fontstack (name order) is an alias and is dropped (none in v2.0).
# 2. Near-duplicates: a fontstack is dropped whole when at least
#    NEAR_DUPLICATE_SHARE of its payload bytes are glyph rasters identical
#    (same code point, metrics and bitmap) to those of a kept fontstack. The
#    measured overlap is bimodal (97.4 %, 78.8 %, then <= 2.3 %), so the two
#    drops are pinned with the fontstack that keeps the shared glyphs, and
#    build/verify assert both the share of each pinned drop and that no other
#    kept pair reaches the threshold afterwards:
#    - Noto Sans Italic: generate.js/fonts.json reuse the *Regular* fallbacks
#      for every non-Latin script incl. CJK, so 97.4 % of its bytes equal
#      Noto Sans Regular (the upright stack, which owns those fallbacks).
#    - Open Sans Bold: 78.8 % of its bytes equal Noto Sans Bold glyphs (the
#      Noto Sans design derives from Open Sans; Noto Sans Bold is the larger
#      merged stack that keeps them).
#    Fonts are never trimmed or tiled; a fontstack is either kept whole or
#    dropped whole. Residual partial overlap is reported in ingest_stats.json.
NEAR_DUPLICATE_SHARE = 0.5
NEAR_DUPLICATE_DROPS = {
    "Noto Sans Italic": "Noto Sans Regular",
    "Open Sans Bold": "Noto Sans Bold",
}

# Degeneracy thresholds applied to every kept sample.
MIN_DISTINCT_VALUES = 32
MAX_MODAL_SHARE = 0.8


def git_blob_sha1(data: bytes) -> str:
    return hashlib.sha1(b"blob %d\0" % len(data) + data).hexdigest()


def load_fontstacks(path: Path) -> list[dict]:
    with open(path, newline="", encoding="utf-8") as fh:
        rows = list(csv.DictReader(fh, delimiter="\t"))
    names = [r["fontstack"] for r in rows]
    if len(rows) != 57 or len(set(names)) != 57 or names != sorted(names):
        raise SystemExit("fontstacks.tsv must list 57 unique fontstacks in name order")
    for r in rows:
        if r["license_spdx"] not in ("OFL-1.1", "Apache-2.0") or r["license_file"] not in DOCS:
            raise SystemExit(f"fontstack without attributable licence: {r}")
    return rows


def sample_filename(fontstack: str) -> str:
    return fontstack.replace(" ", "_") + ".bin"


def check_docs(docs_dir: Path) -> None:
    for rel, blob in DOCS.items():
        data = (docs_dir / rel).read_bytes()
        if git_blob_sha1(data) != blob:
            raise SystemExit(f"document blob mismatch: {rel}")
        text = " ".join(data.decode("utf-8-sig").split())
        for sentence in DOC_SENTENCES.get(rel, []):
            if " ".join(sentence.split()) not in text:
                raise SystemExit(f"expected sentence missing from {rel}: {sentence!r}")
