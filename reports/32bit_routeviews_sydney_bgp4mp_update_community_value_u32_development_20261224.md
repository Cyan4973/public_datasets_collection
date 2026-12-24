# RouteViews route-views.sydney BGP UPDATE community-value uint32 development

## Outcome

Accepted `routeviews_sydney_bgp4mp_update_community_value_u32`.

The recipe collects every RFC 1997 standard BGP community word carried in the COMMUNITIES path attribute (type 8) of the BGP UPDATE messages logged by the University of Oregon RouteViews **route-views.sydney** collector. Values keep MRT record order, then attribute order, then stored word order. There is one sample per 15-minute MRT UPDATES file.

How it differs from neighbouring families:
- **The four accepted `routeviews_*` recipes** use other collectors (route-views2, route-views6, route-views.linx, route-views.amsix) and other quantities:
  - AS-path length, u8;
  - IPv6 prefix length, u8;
  - RIB originated time, u32;
  - message receive time, u64.
  No source file is shared with them.
- **The corpus has no BGP community family** at any width, locally or downstream.
- **Strict v2 measures it as STRONG.** The nearest family is `local:gdelt_events_goldstein_daily:goldstein_scale_f32` at fdist 0.813.

## Source and rights

- **Source:** archive.routeviews.org, `route-views.sydney/bgpdata/YYYY.MM/UPDATES/updates.YYYYMM01.0000.bz2`.
- **Files:** 106 files, 171,064,101 compressed bytes. Each file is pinned by URL, Content-Length, ETag and SHA-256.
  - 3 SHA-256 values come from probe downloads.
  - The other 103 come from the first full download's SHA256SUMS.
  - `download.sh` fails on any drift.
- **Schedule:** the 00:00 UTC file on the 1st of every month, 2018-01 to 2026-12, which is 108 slots.
  - `updates.20220601.0000.bz2` and `updates.20220701.0000.bz2` are absent upstream: the listings for those days start at `.0137` and `.1958`.
  - Both are declared in `[schedule].skipped_slots` and are never substituted.
- **License:** CC BY 4.0. routeviews.org/routeviews says: "Use of the data created and owned by RouteViews ("RouteViews Data") is licensed under a Creative Commons Attribution 4.0 International License (CC BY 4.0)." The same page names archive.routeviews.org as where the data are published. Cite DOI 10.7264/1y7v-2d90.
- **Commercial terms:** the commercial-terms page restates the grant and requires an attribution line for commercial derivative works. This is recorded in `usage_notes` and is the same basis as the other four RouteViews recipes.
- **Re-checks:** `download.sh` re-fetches both pages and asserts the grant and attribution text on every run.

## Shape and conversion

Each natural record is one published 15-minute MRT UPDATES file, the same record kind as the accepted amsix recipe.

Decoding in pure stdlib, step by step:
1. bz2 stream decode (multi-stream aware).
2. MRT `>IHHI` headers. Types 16 (BGP4MP) and 17 (BGP4MP_ET, whose 4-byte µs field is skipped) are decoded.
3. MESSAGE subtypes 1/4/6/7 and ADDPATH subtypes 8–11, with 2- or 4-byte AS fields. AFI 1 or 2 selects 4- or 16-byte peer and local IPs.
4. The BGP marker is required, and the BGP length must equal the MRT length.
5. Withdrawn routes are skipped, then the path attributes are walked; the length is 2 bytes when flag 0x10 is set, else 1 byte.
6. For type 8 only, each big-endian 4-octet word is written as little-endian uint32. Nothing is split, sorted, deduplicated or remapped.

The following are fatal:
- a type-8 length that is not a multiple of 4;
- any length overrun;
- a BGP/MRT length mismatch;
- a missing marker;
- a bad AFI;
- a truncated record or bz2 stream;
- non-BGP4MP records making up more than 1% of a file.

Realized formats:
- 64 files (2018-01..2023-06) are type 16, subtypes 4 and 1.
- 42 files (2023-07..2026-12) are type 17, subtype 4.
- Every MRT record in every file is a BGP UPDATE.
- No file has an empty or duplicate COMMUNITIES attribute.

## Accepted output

| Measure | Value |
|---|---|
| Primary samples | 106 |
| Primary values | 54,679,067 |
| Primary bytes | 218,716,268 |
| Minimum sample | 48,426 values (2018-01) |
| Median sample | 303,866.5 values |
| Maximum sample | 2,452,723 values (2024-03) |
| MRT records / UPDATEs | 10,960,112 |
| UPDATEs carrying COMMUNITIES | 8,124,270 |
| Distinct values per file | 594–7,573 |
| Modal share per file | 0.016–0.237 |
| Share of values ≥ 2^31 per file | 0.078–0.265 |
| Aggregate SHA-256 of samples (concatenated in sorted path order) | `19fc0bd3ef9ea5cac4cb09af3d7fb12857f9c0aa999db427cd634578b7c6fab1` |

Strict v2 results:

| Measure | Value |
|---|---|
| Verdict | STRONG |
| best_bf | 19.89 |
| top_op | `zl.range_pack` |
| gap_pct | -0.09 |
| nearest fdist | 0.813 |
| mode_share | 0.109 |

There were no redundant series, sibling clones, fill warnings or interleave warnings.

## Judge checks

- **Gate:** `python3 tools/autocollect/gate.py staging/<id>` passes with no warnings.
- **verify.sh:** I ran it myself and it ended with `verify_ok samples=106 values=54679067 total_bytes=218716268`.
- **Local-only build:** build.sh, verify.sh and `scripts/rv_communities.py` contain no network calls and no credential patterns.
- **Third decoder:** I wrote my own decoder (`bz2.decompress` + `struct`, in /tmp) and compared it with the stored samples on 20180101, 20180301, 20210101, 20230601, 20230701, 20250101 and 20261201. Bytes matched exactly, and the UPDATE and with-COMMUNITIES counts match the index.
- **List structure:** every community list is stored in ascending order. Median list length is 2–8 words, maximum 476.
- **Values:** they decode to real operator communities: 7575:6003/1002 (AARNet), 4826:x (Vocus), 3356:22/86/666 (Lumen), 3257:5xxxx (NTT), 6939:1000/9003 (Hurricane Electric), 0:ASN route-server action blocks, and a few 65535:x well-known values.
- **Width honesty:** byte-plane entropies are about [5.7–7.0, 4.2–5.5, 2.8–4.5, 2.5–3.7] bits from low to high byte, so all four bytes carry information and the u32 is not hollow.
- **Rights:** I opened the fetched license and commercial-terms pages and re-fetched routeviews.org/routeviews live. The CC BY 4.0 grant for RouteViews Data is present.
- **Novelty:**
  - `novelty.py --url` crashes on an unparseable URL in another recipe's scripts, which is a tooling bug unrelated to this candidate. I ran it through a scratch wrapper that skips unparseable URLs, without modifying the tool.
  - route-views.sydney appears only in this staging recipe.
  - `--type bgp_community_attribute_value` returns 0 and `--instrument` returns 0. `--archive` returns only the amsix timestamp family.
- **Genuineness:** a community word is a structured protocol tag (an ASN namespace plus an operator code), not a magnitude. It is still a native typed source field with ordering structure, and the corpus already accepts 32-bit code and identifier words: the TROPOMI quality flag word, the ATLAS channel index, TCP sequence numbers, 4DN pixel bin IDs and OSM node references. I treated it as in scope.
- **Homogeneity:**
  - The 50× volume growth from 2018 to 2026 and the table-transfer months (2018-03, 2020-12, 2021-01, 2023-10, where consecutive-list repeat rates are about 0.83–0.85) are natural states of one UPDATE-stream process from one collector and one attribute, not different regimes.
  - The type 16 → 17 change alters only the MRT timestamp header.
