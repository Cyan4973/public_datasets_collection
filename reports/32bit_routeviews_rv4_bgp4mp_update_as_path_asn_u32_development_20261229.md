# RouteViews route-views4 BGP UPDATE AS_PATH ASN uint32 development

## Outcome

Accepted `routeviews_rv4_bgp4mp_update_as_path_asn_u32`. Each sample holds the 4-octet autonomous-system numbers of the AS_PATH attribute of every BGP UPDATE that the University of Oregon RouteViews **route-views4** collector logged as MRT `MESSAGE_AS4`. There is one sample per 15-minute UPDATES file.

This is a new quantity within the RouteViews/BGP modality, and the first recipe from the route-views4 collector. The accepted RouteViews families carry other fields:

| Recipe | Field |
|---|---|
| rv2 | AS-path length (u8) |
| rv6 | IPv6 prefix length (u8) |
| linx | RIB originated time (u32) |
| sydney | COMMUNITIES words (u32) |
| eqix | announced IPv4 prefix address (u32) |
| chicago | IPv6 prefix /64 (u64) |
| amsix | update arrival time (u64) |

The nearest ASN-valued family, `ooni_probe_asn_u32`, is one probe ASN per measurement with no path structure (fdist 0.63).

## Source and rights

- Source: `https://archive.routeviews.org/route-views4/bgpdata/YYYY.MM/UPDATES/updates.YYYYMM01.0000.bz2`.
  - 108 files, the 00:00 UTC slot on the 1st of every month, 2018-01 to 2026-12.
  - All 108 slots returned HTTP 200, so none is skipped.
- Download size: 323,361,067 bytes of bzip2.
- Pinning: every file is pinned by Content-Length, ETag and sha256. RouteViews publishes no checksums, so the sha256 values come from the first full download. The two hashes pinned at probe time matched.
- License: CC BY 4.0 (cite DOI 10.7264/1y7v-2d90).
  - routeviews.org/routeviews: "Use of the data created and owned by RouteViews ("RouteViews Data") is licensed under a Creative Commons Attribution 4.0 International License (CC BY 4.0)."
  - The commercial-terms page restates the grant and requires a specific attribution line, logo and boilerplate on commercial derivative works.
  - `download.sh` re-checks both pages on every run.
  - This is the same rights basis as the 7 accepted RouteViews recipes.

## Shape and conversion

- **Natural record:** one 15-minute MRT UPDATES file, stream-decompressed in memory.
- **Framing:** MRT types 16 (BGP4MP) and 17 (BGP4MP_ET) are framed. For type 17 the 4-byte microsecond field is skipped.
- **Encoding regime:** only subtypes 4 and 7 (4-octet AS) are emitted.
  - Legacy 2-octet subtypes 1/6 and ADDPATH subtypes 8–11 are counted, never emitted.
  - In the data, only 16.4/17.4 (emitted) and 16.1/17.1 (skipped) occur.
- **Field:** only path attribute type 2 (AS_PATH) is read. The ASNs of AS_SEQUENCE and AS_SET segments are copied verbatim, big-endian to little-endian uint32, in record, attribute, segment and hop order. The origin AS comes last and prepending runs are kept.
- **Not emitted:** path length, de-prepended path, or any other attribute.
- **Fatal conditions:** segments that do not tile at 4 bytes per ASN, invalid segment types, length overruns, BGP/MRT length mismatches, and truncation.

## Accepted output

| Measure | Value |
|---|---|
| Primary samples | 108 |
| Primary values | 95,881,487 |
| Primary bytes | 383,525,948 |
| Values per sample (min / median / max) | 239,121 / 810,308 / 4,272,198 |
| Sample size | 0.96 MB to 17.1 MB |
| MRT records framed | 19,455,714 |
| AS4 UPDATEs | 19,203,827 |
| AS4 UPDATEs with AS_PATH | 18,602,243 |
| AS4 UPDATEs withdraw-only / MP_UNREACH-only | 601,584 |
| Legacy 2-octet records skipped | 251,887 (1.3%), in 45 files; none from 2023-06 on |
| AS_SET segments / ASNs | 12,948 / 21,374 |
| AS_CONFED segments, AS4_PATH in AS4 records, AS_TRANS values, empty paths | 0 each |
| Share of values > 65535, per sample | 5.6% to 36.7% |
| Modal share, per sample | 0.038 to 0.163 |
| Distinct values, per sample | 1,209 to 67,459 |
| Overall maximum | 4294901927 (private range) |

The largest sample is 2021-08-01, where one peer (AS209870) resent about 686k paths in one window.

Strict v2 verdict is OK:
- best depth-3 ratio 8.91×, top op `zl.tokenize_numeric_sorted`;
- gap to production +0.2%;
- nearest family `usgs_event_magnitude_f32` at fdist 0.34;
- no redundant, sibling-clone, fill or interleave flags.

## Judge checks

- **Gate:** `gate.py staging/routeviews_rv4_bgp4mp_update_as_path_asn_u32` PASS with no warnings.
- **Verify:** I ran `verify.sh` myself: `verify_ok samples=108 values=95881487 total_bytes=383525948`. The build and verify decoders are written separately and agree byte for byte.
- **Build path:** `build.sh` and `rv_aspath.py` make no network calls, and no script contains credentials.
- **Independent decode:** I wrote my own minimal MRT/BGP parser in `/tmp/autocollect/routeviews_rv4_bgp4mp_update_as_path_asn_u32/`. It reproduces 2018-02, 2021-08 and 2024-06 byte for byte.
  - In 100% of paths the first hop equals the MRT peer AS, so framing is aligned.
  - Path lengths peak at 4 hops, and unique paths are 15–23% of all paths.
- **Value bands:** I checked every 12th sample.
  - No zero ASNs.
  - 63–90% of values are 16-bit public ASNs and 10–37% are 32-bit-pool ASNs.
  - Rare private or bogon values appear near 2^32.
  - The width is the native RFC 6793 width, and the upper bytes are used, so it is not hollow.
- **Degeneracy:** the lowest-distinct samples (2018–2019, about 1.2–1.7k distinct ASNs) are quiet windows with tens of thousands of UPDATEs, not degenerate. All 108 sample hashes are unique.
- **Rights:** I read both saved license pages. The CC BY 4.0 grant covers "RouteViews Data", and the commercial page adds attribution requirements only.
- **Novelty:**
  - `novelty.py --type/--instrument/--archive`: 0 same-type and 0 same-instrument matches. The 2 same-archive matches are rv2 and rv6, which are different collectors and quantities.
  - `--terms` finds no route-views4 use elsewhere and no downstream match.
  - `--url` crashed on another recipe's malformed URL (a tool bug), so I grepped manifests for the host and path instead.
- **Genuineness:** ASNs are identifiers. Following the sydney precedent (native typed protocol words such as communities, TCP sequence numbers and OSM node refs are in scope), I treat the AS_PATH, which is the primary routing content of an UPDATE, as genuine native 32-bit material rather than proxy metadata.
- **Minor:** the builder's summary gave the share above 65535 as "10% to 32%". The measured range is 5.6–36.7%. The README and manifest do not state that range, so no repair is needed.
