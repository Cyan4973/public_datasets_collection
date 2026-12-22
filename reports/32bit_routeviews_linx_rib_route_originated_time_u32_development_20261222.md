# RouteViews route-views.linx RIB Route Originated Time uint32 development

## Outcome

Accepted `routeviews_linx_rib_route_originated_time_u32`. The primary series is the RFC 6396 TABLE_DUMP_V2 RIB-entry **Originated Time**: the time the route-views.linx collector received the route it currently holds from each peer. One value is emitted for every IPv4-unicast (prefix, peer) entry in a pinned leading byte range of each monthly RIB snapshot.

This family differs from the three accepted RouteViews recipes:
- `routeviews_rv2_rib_bgp_as_path_length_u8`: route-views2 files, AS-path hop count.
- `routeviews_rv6_rib_ipv6_prefix_length_u8`: IPv6 mask bits.
- `routeviews_amsix_bgp_update_arrival_time_us_u64`: per-UPDATE-message receive time, monotone, in µs.

No accepted or downstream recipe uses route-views.linx files or emits the RIB Originated Time. Novelty kind: `new_quantity`.

## Source and rights

- Source: University of Oregon RouteViews, collector `route-views.linx` (LINX London), `https://archive.routeviews.org/route-views.linx/bgpdata/YYYY.MM/RIBS/rib.YYYYMM01.0000.bz2`, 2025-01 to 2026-12.
- Pinned per resource:
  - byte range `0-5999999`;
  - upstream size (HTTP Content-Length, 2026-12-22), checked against the Content-Range total at download;
  - SHA-256 of the 6,000,000-byte prefix.
- License: CC BY 4.0. https://www.routeviews.org/routeviews/ states: "Use of the data created and owned by RouteViews ("RouteViews Data") is licensed under a Creative Commons Attribution 4.0 International License (CC BY 4.0)". The data is archived at archive.routeviews.org. The commercial-terms page restates the grant and adds an attribution line, logo and boilerplate for resellers. download.sh re-fetches both pages and asserts the grant sentence and the attribution line are present. This is the same rights basis as the accepted rv2, rv6 and amsix recipes.
- Safety: only per-route timestamps are emitted (no prefixes, ASNs or personal data). No credentials.

## Shape and conversion

- **Natural record:** one route-views.linx RIB snapshot. A full 2025–2026 dump is 154–203 MB bzip2, about 47M entries or about 190 MB as uint32. Each sample is therefore the same pinned leading 6,000,000-byte range, following the `bam_read_mapq_u8` bounded-byte-range precedent. Dumps list IPv4 prefixes in ascending order, so every sample covers roughly 0.0.0.0/0 to 24–31.x.
- **Decode:**
  1. Decompress only the complete bzip2 blocks.
  2. Walk the MRT headers (`>IHHI`). The single first record must be the PEER_INDEX_TABLE.
  3. For each RIB_IPV4_UNICAST record, read the sequence number, prefix length, prefix bytes and entry count, then `>HIH` per entry (peer index, originated time, attribute length).
  4. Walk the attributes for structural validation and for the order statistic only.
  5. Store each originated time as one little-endian uint32 in native dump order.
  6. Discard the trailing partial MRT record (292–2,562 B) and log its size.
- **Filtering and range checks:** nothing is filtered, clamped or remapped. A value outside [2000-01-01, dump time + 1 h] is fatal.
- **Regime:** from 2025-01, linx lists each prefix's peers in ascending AS-path length. Realized: 99.20% (2025-04) to 99.99% of multi-valued prefixes are sorted. 2024 dumps used another order (0.04–4.2%) and are excluded. verify.sh asserts ≥98%.

## Accepted output

- Samples: 24 (2025-01-01 to 2026-12-01, 00:00 UTC)
- Primary values: 42,427,301 uint32
- Primary bytes: 169,709,204
- Downloaded RIB bytes: 144,000,000 (24 × 6,000,000)
- Per-sample entries: 1,658,540 (2026-07) to 1,929,660 (2026-08); median 1,757,735.5
- Distinct values per sample: 30,563 to 124,199 (all within the low 3 bytes)
- Peers per sample: 109 to 126
- Max single-value share: 4.90% (2026-02)
- Oldest-route age per sample: 4.4 to 160.2 days, set by collector session resets (e.g. 2024-12-23, 2025-03-19, 2025-07-24, 2026-01-21)
- Non-IPv4 subtypes inside the prefixes: none

## Judge checks

- `gate.py` PASS with no warnings.
- I ran `verify.sh` myself: `verify_ok samples=24 total_bytes=169709204`. Each sample was re-derived byte-identically by the independent chunked decoder.
- I wrote a separate minimal struct-based MRT decoder and decoded the first 600 kB of the 2025-06 and 2026-10 prefixes. Its 198,009 and 164,831 values equal the head of the stored samples exactly. The PEER_INDEX_TABLE timestamps equal the file time.
- `sha256sum -c SHA256SUMS`: 24/24 OK. build.sh and linx_mrt.py contain no network calls.
- Byte inspection of 2025-01, 2025-06, 2026-01 and 2026-12:
  - byte3 takes 1–2 values; byte2 takes 12–211; bytes 0–1 take all 256.
  - Values move up and down in roughly equal shares (≈46/45%) and repeat the previous value 6–9% of the time.
  - Age histograms are multi-modal.
  - zlib-9 ratio is 4.9–7.4.
- Not near-duplicates: consecutive-month multiset overlap is 0.000–0.281. LZMA of 2025-05+2025-06 saves only 2.2% versus compressing them separately.
- Rights: I read both saved license pages; the CC BY 4.0 grant covers RouteViews archive data.
- Novelty:
  - `novelty.py --terms` and `--type/--instrument/--archive` give 0 same-type, same-instrument and same-archive families, and no downstream hits.
  - `--url` crashes on an unrelated malformed recipe URL, so I grepped all manifests manually: no linx usage.
  - Strict v2 OK: nearest `meta_cachelib_tectonic_block_io_size_u32` at fdist 0.2518, transformer gap −6.54%.
- Minor follow-up, not blocking: the README "Realized scope" section still carries the probe estimate and the sentence "exact counts are filled in after the build". The exact counts above, and the manifest `sample_count`/`total_size_bytes`, are authoritative. The builder summary's "most common value covers at most 4.3%" is actually 4.90% (2026-02), still far below the 80% fill threshold.
