"""Pinned constants shared by download validation, build and verify.

Only constants and tiny helpers live here; the build decoder
(ghcp_build.py) and the verify decoder (ghcp_verify.py) are written
separately so verify is an independent re-derivation.
"""
from __future__ import annotations

import re

DATASET_ID = "azure_ghcp_agent_llm_prompt_tokens_u32"
RELEASE_TAG = "ghcp-coding-agent-2026"
RELEASE_BASE = f"https://github.com/Azure/AzurePublicDataset/releases/download/{RELEASE_TAG}"

# (partition date, asset size in bytes, sha256 from the GitHub release asset digest)
ARCHIVES = [
    ("2026-06-01", 594479134, "cacad69f23d3c87ac54d788fec3f8e9c84df82c0cc9638d693340423c14e68e9"),
    ("2026-06-02", 621345734, "95b0450041095dbe88181b88841c64b1e42f55a0127aa7abe91c1c9d3b424240"),
    ("2026-06-03", 618403924, "622a5b0742eeb196d69d9a5ee5f6457cf82d432ddc435b9eb76eb5bb4363f1d0"),
    ("2026-06-04", 572771629, "fd81d45e0149cae10aa193f2c2536ae709a5eba61b5aa886e534587e80473028"),
    ("2026-06-05", 548375182, "ababba256966dc8bb005c98fbb4b72faea5301e17dcd949fd5b69e71b8239c50"),
    ("2026-06-06", 124247983, "9546e3fd156d379e2420b8a0ada496ff507cf74aab32b9fc97bd1b6b353fa182"),
    ("2026-06-07", 139262550, "8b6da125b486aea3eb37c752adf6be14d61dd1e6a584f5967bca7077fafe8c3c"),
]

SERIES_PROMPT = "prompt_tokens_u32"
SERIES_CACHED = "cached_prompt_tokens_u32"
SERIES = (SERIES_PROMPT, SERIES_CACHED)
U32_LIMIT = 1 << 32


class TraceError(Exception):
    """Semantic problem in the upstream trace payload (fatal)."""


SHARD_RE = re.compile(r"^date=(\d{4}-\d{2}-\d{2})/shard-(\d{4})\.jsonl\.gz$")
MANIFEST_RE = re.compile(r"^date=(\d{4}-\d{2}-\d{2})/manifest\.json$")
DIR_RE = re.compile(r"^date=(\d{4}-\d{2}-\d{2})/?$")


def archive_name(date: str) -> str:
    return f"date.{date}.tar.gz"


def sample_name(date: str, shard: str) -> str:
    return f"{date}_shard-{shard}.bin"
