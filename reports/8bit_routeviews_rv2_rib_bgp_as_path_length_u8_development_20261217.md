# RouteViews route-views2 BGP RIB AS-path length uint8 development

## Outcome

`routeviews_rv2_rib_bgp_as_path_length_u8` is accepted. It gives one uint8 BGP AS-path length per IPv4-unicast RIB entry, one sample per monthly route-views2 routing-table snapshot.

This is the first Internet control-plane (BGP) routing material in the local and downstream corpora. The networking families already present are OONI measurements, CESNET traffic counts, packet-capture fields and Starlink RTT. None of them carry routing-table path metrics. The novelty kind is new_source.

## Source and rights

- Source: University of Oregon RouteViews archive, collector `route-views2`. Files are `https://archive.routeviews.org/bgpdata/YYYY.MM/RIBS/rib.YYYYMM01.0000.bz2`, 2025-01 through 2026-12.
- Files: 24 bzip2 MRT TABLE_DUMP_V2 (RFC 6396) RIB dumps, 68-95 MB each, 1,950,859,597 bytes in total.
- Pinning: sizes are taken from Content-Length. SHA-256 comes from the first download, because RouteViews publishes no checksums.
- License: CC BY 4.0. https://www.routeviews.org/routeviews/ says: "Use of the data created and owned by RouteViews ("RouteViews Data") is licensed under a Creative Commons Attribution 4.0 International License (CC BY 4.0)." Cite DOI 10.7264/1y7v-2d90.
- Commercial terms: https://www.routeviews.org/routeviews/licenses/ restates the grant. Anyone selling derivative works to third parties must use a specific attribution line, the RouteViews logo and a boilerplate description. The permission is revocable only on missing attribution or abuse. These requirements are recorded in `[safety].usage_notes`, and `download.sh` re-checks both pages.
- Personal data: none. Only hop counts are emitted, with no prefixes and no ASNs.

## Shape and conversion

- Natural record: one complete RIB snapshot file gives one sample.
- Contents: every RIB_IPV4_UNICAST (type 13, subtype 2) entry, in native dump order. Prefixes are in address order, followed by each prefix's peer entries in the order the collector lists them.
- Path length: AS_SEQUENCE counts plus 1 per AS_SET; confederation segments count 0; ASNs are 4 bytes.
- Missing AS_PATH: none occurred. The policy tolerates up to 0.1%, then fails.
- Empty AS_PATH: none occurred.
- Over 255 hops: 59 entries of 257-260 hops, from extreme prepending, in 2026-04..12 (1, 6, 8, 8, 8, 10, 8, 6, 7 per file). They cannot be stored in uint8, so they are skipped and counted, never clamped. The cap is 100 per file.
- Implementation: two independently written pure-stdlib decoders, `bz2.open`+`struct` for build and chunked `BZ2Decompressor`+`int.from_bytes` for verify, must agree byte for byte.
- Regime: route-views2 dumps from 2025 on list peer entries per prefix in FRR best-path order, which is ascending path length. The 2024 dumps were unsorted, so the builder excluded them and the family holds one dump-order regime. verify.sh requires at least 99.9% of multi-valued prefixes to be non-decreasing.

## Accepted output

| Item | Value |
|---|---|
| Primary samples | 24 (rib_20250101 … rib_20261201) |
| Primary values and bytes | 471,817,363 |
| Values per sample | 16,921,071 to 22,504,121 (median 18,816,222) |
| Size by year | 254,759,745 B for 2025, 217,057,618 B for 2026 |
| Prefixes per snapshot | 1,028,505 to 1,174,109 |
| Entries per prefix | 15.49 to 21.47 |
| Configured peers | 27 to 29 |
| Value range | 1 to 237 overall; per-sample max 69 to 237 |
| Mode | 4 in every sample |
| Share of 3 and 4 | 58.4 to 63.5% |
| Share at most 12 | 99.29 to 99.49% |
| H0 | 2.49 to 2.60 bits |
| Non-decreasing multi-valued prefixes | 99.963 to 99.996% |
| Entries skipped over 255 | 59 in total |
| Strict v2 | OK. Nearest `tr_ood:dmsp_f18_2013_ols_vis_dn_u8`: fdist 0.272, d_bf 0.666, c_top3 1.04. best_bf 11.0, top op `zl.range_pack`, transformer gap −0.23%. No redundant series, sibling clones, fill warnings or interleave warnings. |

## Judge checks

- **Gate:** `gate.py` passes with no warnings.
- **verify.sh:** I ran it myself and it exited 0 in 60 s. All 24 samples were re-derived byte-identically, skip counts matched between both decoders and the index, and the regime, timestamp and uniqueness checks passed.
- **Third parse:** I wrote my own MRT parser and ran it on the first 30 MB of decompressed rib.20261201. It reproduced the first 673,936 sample values exactly.
  - The AS paths are plausible: 1.0.0.0/24 → AS13335 at 2 hops, and Akamai AS20940 prefixes at 2-6 hops.
  - Entries are ordered by path length, not by peer index.
- **Byte statistics:** I computed them for all 24 samples, and every number in the manifest and README matches them and the per-sample stats JSON.
- **Near-duplicates:**
  - Adjacent samples share only 11-178 leading bytes.
  - Under zstd -12 --long=27, an adjacent month's conditional size is 0.58-0.62 of its standalone size, and at two years apart it is 1.00. That is moderate overlap, not duplication.
  - 2026-03 and 2026-04 have the same run count in their first 2M values. That is a coincidence: 74% of positions differ.
- **Rights:** I read both fetched license pages. The grant covers the RouteViews data objects, and the extra terms are attribution only.
- **Build is local only:** build.sh and rv_mrt.py contain no curl, urllib or socket.
- **Novelty:**
  - `novelty.py` term, type, instrument and archive queries found no BGP or MRT material anywhere. The term hits are false positives such as MRtrix, and an OONI probe ASN, which is an ID.
  - The full-URL form of `novelty.py` crashes on an existing recipe's URL (IPv6 parse error). That is a tooling issue. The host-only `--url routeviews.org` query found no match.
- **Accepted deviation:** the skip of entries over 255 means the 2026-04..12 samples are "every representable entry", not "every entry". The loss is 59 of 471.8M values. The alternatives are worse: clamping would be an arbitrary remap, and widening the whole family would be dishonest about width. The policy is documented in missing_value_policy, the conversion text, the README and the script docstring, and verify.sh enforces it.
