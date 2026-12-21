# RouteViews route-views6 IPv6 RIB prefix-length uint8 development

## Outcome

Accepted `routeviews_rv6_rib_ipv6_prefix_length_u8`. It holds the native announced IPv6 prefix length (mask bits, 0..128) of every prefix record in 214 monthly BGP routing-table snapshots from the University of Oregon RouteViews IPv6 collector `route-views6`, in native address-sorted dump order. Each snapshot is one sample.

This family is distinct from the accepted `routeviews_rv2_rib_bgp_as_path_length_u8`:

| | rv2 (accepted) | rv6 (this recipe) |
|---|---|---|
| Collector | route-views2 | route-views6 |
| Address family | IPv4 (TD2 subtype 2) | IPv6 (TD2 subtype 4) |
| Quantity | per-entry AS-path hop count | per-prefix mask length |
| Strict v2 fdist to the other | | 0.871 |
| best_bf | 11.0 | 5.52 |

No source file is shared between the two recipes. It is also distinct from `routeviews_amsix_bgp_update_arrival_time_us_u64`, which holds 64-bit update-message timestamps.

## Source and rights

- Source: `https://archive.routeviews.org/route-views6/bgpdata/YYYY.MM/RIBS/rib.YYYYMM01.HHMM.bz2`, bzip2 MRT TABLE_DUMP_V2 (RFC 6396).
- Selection: for each month 2009-01..2026-12, the lexicographically first dump dated the 1st. This is usually 00:00 UTC; it is 08:00 in 2010-01 and 02:00 in 2021-08..2022-07.
- Declared gaps, never substituted:
  - 2009-02: the first dump of the 1st, `rib.20090201.0132.bz2`, is a 14-byte empty bzip2 stream.
  - 2009-03: the listing starts on 2009-03-02.
  - The judge re-probed both listings.
- Excluded era: 2003-2008 uses legacy MRT TABLE_DUMP (type 12), which has a different record granularity.
- Download: 214 files, 2,395,858,026 bytes. All SHA-256 values are pinned in the manifest and enforced by `download.sh`.
- License: CC BY 4.0. routeviews.org/routeviews says: "Use of the data created and owned by RouteViews ("RouteViews Data") is licensed under a Creative Commons Attribution 4.0 International License (CC BY 4.0)". It also says the data "are archived and made publicly available for download at archive.routeviews.org".
- Commercial terms: the commercial-terms page adds an attribution line, the logo and a boilerplate text for sold derivative works, and calls the permission revocable for non-attribution. These are recorded in `usage_notes`.
- Re-checks: `download.sh` re-checks both pages on every run.
- Precedent: the same rights basis as the two accepted RouteViews recipes.

## Shape and conversion

Each natural record is one complete RIB snapshot file. TD2 lists each prefix once, with all its peer entries inside one record. The sample holds the prefix-length octet of every `RIB_IPV6_UNICAST` record, in file order:

- no sorting, deduplication or remapping
- the PEER_INDEX_TABLE must come first and is walked completely
- every RIB entry is walked, with peer indexes checked against the peer table and the entry count checked against the record length
- unknown subtypes are fatal
- IPv4 and ADD-PATH subtypes would be skipped and counted, but none occur

There are 32,356 adjacent records (0.17%, in 104 samples) that repeat the previous (prefix, length) key. These are native records in which the collector split one prefix's peer list across two records; all such records in 2021-08 and 2025-07 carry disjoint peer sets. They are kept and counted per sample.

## Accepted output

- Primary samples: 214
- Primary values / bytes: 18,811,293 (uint8)
- Minimum sample: 1,586 values (2009-01)
- Median sample: 52,526 values (upper median; the gate's two-middle average is 51,263)
- Maximum sample: 271,393 values (2026-12)
- RIB entries walked: 436,869,968
- Address-order inversions: 0 in every sample
- Sequence mismatches: 0 in every sample
- Skipped subtypes: none
- Value domain: 0..128, 28-65 distinct values per sample
- Mode: 32 (65%) in 2009, 48 (43-49%) from 2013-07 on
- Aggregate decoded SHA-256 (samples concatenated in index order): `3eb3d584eff58be5ac718456b888927902faa8ac3eb45f3f19d59818a576c5ab`
- Strict v2: OK, best_bf 5.52 (top operation `zl.sparse_num`), gap +0.28%. The nearest family is `modis_mod21a2_8day_emis32_u8` (fdist 0.357, d_bf 0.385). There are no redundant, sibling-clone, fill or interleave flags.

## Judge checks

- **Gate:** `gate.py` passed with no warnings.
- **Verify:** I re-ran `verify.sh`. The self-test passed, then `verify_ok samples=214 total_bytes=18811293` in 1:45, with decoder B byte-identical on every sample.
- **Build is offline:** `build.sh`, `verify.sh` and `rv6_mrt.py` contain no network calls. Build reads only local downloads, after checking their sizes.
- **Checksums:** all 214 manifest SHA-256 pins equal `SHA256SUMS`.
- **Independent decode:** a separately written minimal parser of mine reproduced the 2015-06 and 2021-08 samples byte for byte. Both files contain only TD2 subtypes 1 and 4.
- **Bytes:** I inspected 10 samples spread across 2009-2026:
  - the values follow the expected allocation lattice (/32, /48, /44, /40, /36, /29), a /0 default route sits at the start of the address order, and /128 leaks appear
  - mean run length is 4.3 in 2026-12
  - consecutive deltas are dominated by 0 and ±1/4/8/16
  - H0 ranges 1.60-3.08 bits
  - there is no fill
- **Timeline:** I tabulated statistics for every sample in 2020-2022 and every January and July otherwise. Entries per prefix stay 19-31 while the peer-table size grows to 570 in 2021, so there is no regime break.
- **Cross-sample redundancy:** xz size given the previous month is 0.26-0.30 of the standalone size; at a 12-month lag it is 0.74-0.85. That is expected for snapshots of an evolving table, not near-duplication. The monthly spacing matches the accepted rv2 precedent and exhausts the monthly population.
- **License:** I opened the saved license and commercial-terms pages and confirmed that the CC BY 4.0 grant covers the archive.
- **Novelty:** `novelty.py` terms, type, instrument and archive checks show no prefix-length or route-views6 material locally or downstream. `--url` crashes on an unrelated malformed IPv6 URL in the repo, so I grepped for route-views6 URLs instead and found none outside this recipe and the ledger.

Caveats recorded:
- For 2009-02 the selection rule skips the month because its first dump is empty. Later dumps the same day (0133, 0134) exist, but the strict "first dump of the 1st" rule declares a gap rather than substituting one of them.
- Consecutive monthly snapshots share about 70% of their compressible content. Downstream sample-level selection may prefer wider spacing.
