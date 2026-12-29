# RouteViews route-views4 BGP UPDATE AS_PATH autonomous-system numbers (uint32)

This dataset holds every **4-octet autonomous-system number (ASN)** in the
AS_PATH path attribute (type 2) of the BGP UPDATE messages that the University
of Oregon RouteViews **route-views4** collector (multi-hop eBGP peering)
logged as MRT `MESSAGE_AS4` / `MESSAGE_AS4_LOCAL` records. Each value is one
hop of one announced route's AS path, a native 32-bit protocol value
(RFC 4271, 4-octet form RFC 6793).

Values are stored as little-endian `uint32` in this order: MRT record, then
path attribute, then AS_PATH segment, then the stored hop order. So each path
runs from the collector's peer to the origin AS, which comes last, and
prepending runs are kept. There is one sample per 15-minute MRT UPDATES file.

- **Collector:** route-views4 only. Other RouteViews collectors have
  different peer sets and are not mixed in.
- **Slots:** the fixed 00:00 UTC file (`updates.YYYYMM01.0000.bz2`, covering
  00:00:00–00:14:59) on the 1st of every month, 2018-01 to 2026-12.
  - All 108 slots returned HTTP 200 on 2026-12-29 (`discover.sh`), so
    `[schedule].skipped_slots` is empty.
  - A missing slot would be skipped and declared, never replaced by another
    hour, day or collector. `verify.sh` checks the schedule.
- **Download:** 323,361,067 bytes of bz2 (108 files, 0.5–18 MB each), every
  file pinned by size, ETag and sha256 (sha256 recorded from the first full
  download on 2026-12-29; the two probe hashes pinned earlier matched).
- **Realized output:** 108 samples, 95,881,487 uint32 values,
  383,525,948 bytes. Per sample: 239,121 to 4,272,198 values (median
  810,308), 0.96 MB to 17.1 MB. The largest is 2021-08-01, a burst of
  906,732 MRT records in one 15-minute file.
- **License:** CC BY 4.0. The RouteViews page says: "Use of the data created
  and owned by RouteViews ("RouteViews Data") is licensed under a Creative
  Commons Attribution 4.0 International License (CC BY 4.0)." This was
  re-fetched on 2026-12-29.
  - Cite DOI 10.7264/1y7v-2d90.
  - Commercial derivative works must carry the attribution line given at
    https://www.routeviews.org/routeviews/licenses/.
  - `download.sh` re-checks both pages on every run.

## Quantity and conversion

Decoding uses MRT (RFC 6396), BGP-4 (RFC 4271) and 4-octet AS numbers
(RFC 6793):

1. Stream-decompress the `.bz2` file. Multi-stream input is handled.
2. Read each 12-byte MRT header `>IHHI`: timestamp_s, type, subtype, length.
3. Frame only types 16 (BGP4MP) and 17 (BGP4MP_ET). A type-17 body opens with
   a 4-byte microsecond field, which is skipped.
4. **Single encoding regime.** Emit only subtypes 4 (MESSAGE_AS4) and 7
   (MESSAGE_AS4_LOCAL). Their peer and local AS fields are 4 bytes each.
   Skip the ifindex and read the AFI: AFI 1 means 4-byte peer and local IPs,
   AFI 2 means 16-byte IPs.
   - The legacy 2-octet subtypes 1 and 6 and the ADDPATH subtypes 8–11 are
     framed and their UPDATEs counted per subtype (`skipped_message_updates`),
     but never emitted. Subtype 1/6 sessions carry a 2-octet AS_PATH, often
     with AS4_PATH.
5. Check the BGP marker and that the BGP length equals the bytes left in the
   MRT record. Only UPDATE messages (BGP type 2) are walked.
6. In each UPDATE, skip the withdrawn routes, then walk the path attributes:
   flags, type, and a length of 2 bytes if flag 0x10 is set, else 1 byte.
7. For **type 2 (AS_PATH) only**, walk the segments (type u8, count u8,
   count × 4-byte ASN) and append the ASNs as little-endian `uint32`.
   - The segments must tile the attribute exactly at 4 bytes per ASN.
     Anything else would be a 2-octet path hidden in an AS4 record, and is
     fatal.

Segment policy:

- AS_SEQUENCE (2) and AS_SET (1) are both emitted. AS_SETs are rare (16 and
  42 single-ASN sets in the two probe files) and are counted
  (`set_segments`, `set_asns`).
- AS_CONFED_SEQUENCE/SET (3/4) segments are skipped and counted
  (`confed_segments`, `confed_asns`; none in the probes).
- Any other segment type is fatal.

The following are **not** emitted: AS4_PATH (17), AS4_AGGREGATOR, COMMUNITIES,
NLRI, MP_REACH/MP_UNREACH and every other attribute. AS4_PATH occurrences
inside AS4 records are counted (`as4_path_attrs`: 0 in both probes; in the
2018 probe AS4_PATH appears only on the skipped subtype-1 sessions).
No path length, de-prepended path or other derived proxy is emitted. The
recipe has a single primary series.

Withdraw-only and MP_UNREACH-only UPDATEs carry no AS_PATH and are counted
(`updates_without_as_path`). The following are also counted in the index and
kept as-is:

- zero-length AS_PATHs (`empty_as_paths`);
- UPDATEs with two AS_PATH attributes (`multi_as_path_updates`);
- AS_TRANS 23456 values (`as_trans_values`).

The following are **fatal** in `download.sh`, `build.sh` and `verify.sh`:

- non-tiling segments or an invalid segment type;
- any attribute or withdrawn-routes length that overruns its block;
- a BGP/MRT length mismatch, a missing marker, or an AFI other than 1 or 2;
- a truncated MRT record or bz2 stream;
- non-BGP4MP records making up more than 1 % of a file.

## Realized build (2026-12-29)

- MRT records framed: 19,455,714. AS4 UPDATEs walked: 19,203,827, of which
  18,602,243 carry an AS_PATH and 601,584 are withdraw-only or
  MP_UNREACH-only.
- Skipped legacy 2-octet UPDATEs (never emitted): 251,887, i.e. 1.3 % of
  all records (218,026 type 16.1 and 33,861 type 17.1). They occur in 45 of
  108 files: every month 2018-01..2021-08 except 2020-06..09, and
  2022-12..2023-05 except 2023-03. The largest
  share is 27.9 % in 2018-02; most months are 1–8 %. From 2023-06 on, all
  files are pure subtype 4. No ADDPATH (8–11) or subtype-7 records appear.
- Segments: 18,607,421 AS_SEQUENCE; 12,948 AS_SET segments holding 21,374
  ASNs (0.02 % of values). There are zero AS_CONFED segments, zero AS4_PATH
  attributes in AS4 records, zero empty AS_PATHs, zero UPDATEs with
  duplicate AS_PATHs and zero AS_TRANS (23456) values.
- Per sample: 1,209 to 67,459 distinct values; modal share 0.038 to 0.163.
  25 of 108 samples contain at least one private-range ASN (≥ 4200000000).
  The overall maximum is 4294901927 (private range).
- `verify.sh` re-derived all 108 samples with the second decoder:
  byte-identical, with equal counters.

## Character of the data (probe files, from the author phase)

| File | bz2 size | MRT records | AS4 UPDATEs / with AS_PATH | skipped legacy UPDATEs | values | distinct | modal share | > 65535 | max | zlib-9 | xz |
|---|---|---|---|---|---|---|---|---|---|---|---|
| 2018-01-01 | 709 KB | 64,900 (type 16) | 60,310 / 56,567 | 4,590 (subtype 1, 7.1 %) | 290,641 | 3,436 | 0.046 (6939) | 10.2 % | 396388 | 6.09× | 9.35× |
| 2022-06-01 | 2.12 MB | 114,256 (type 17) | 114,256 / 108,932 | 0 | 570,219 | 5,548 | 0.040 (3356) | 17.3 % | 4200134176 | 5.87× | 8.78× |

The most frequent ASNs are transit networks (3356, 1299, 174, 6939, 2914) and
large peers of the collector (63956, 38726, 11432). About 11–15 % of values
repeat their predecessor, mostly through prepending runs.

## Why this is genuine numeric material, and how it differs from nearby families

- **Native protocol words.** ASNs are typed 32-bit protocol fields. Their
  magnitude encodes the allocation era: the 16-bit pool (1–64495), the
  32-bit pool (131072–~402000, growing over time) and the private range
  4200000000+. Compressible structure comes from path motifs: shared transit
  prefixes, repeated paths across consecutive UPDATEs from one peer,
  prepending runs, and the origin AS at the end of each path.
- **Precedents.** Native BGP protocol words were accepted for
  `routeviews_sydney_bgp4mp_update_community_value_u32`, and ASNs as a
  value domain for `ooni_measurements` (`ooni_probe_asn_u32`).
- **Nearest families:**
  - `routeviews_sydney_bgp4mp_update_community_value_u32`: community words,
    with an ASN in the high 16 bits and an operator code in the low 16 bits.
    That is a different field with a different bit layout.
  - `ooni_probe_asn_u32`: one probe ASN per measurement, a categorical
    stream without path structure.
  - `routeviews_eqix_bgp4mp_update_announced_ipv4_prefix_addr_u32`: IPv4
    prefix addresses.
  - `routeviews_rv2_rib_bgp_as_path_length_u8`: AS-path hop counts (u8),
    not ASN values.
- **Strict v2 measurement** (`tools/autocollect/strict_v2.py gate`,
  2026-12-29): verdict OK, no redundant series. Best depth-3 bruteforce ratio
  8.91× (top op `zl.tokenize_numeric_sorted`); production geomean 9.31×,
  gap +0.2 %.
  - Nearest library family overall: `usgs_event_magnitude_f32`
    (fdist 0.34). The next is `bam_cigar_op_word_u32` (fdist 0.39,
    d_bf 0.49).
  - Explicit fdist to the BGP/ASN siblings (clone threshold < 0.15):

    | Sibling | fdist | Other measures |
    |---|---|---|
    | `ooni_probe_asn_u32` | 0.63 | d_bf 0.52, c_top3 0.63 |
    | `routeviews_linx_rib_route_originated_time_u32` | 0.77 | |
    | `routeviews_sydney_bgp4mp_update_community_value_u32` | 1.25 | |
    | `routeviews_eqix_bgp4mp_update_announced_ipv4_prefix_addr_u32` | 1.30 | |

## Files

- `discover.sh`: HEAD of every slot (documentation of how the resource list
  was resolved).
- `download.sh`: license checks, then ETag/size-pinned resumable downloads,
  `bzip2 -t` and a full decode of each file, and `SHA256SUMS`.
- `build.sh`: synthetic MRT self-test, then the build decoder (parallel,
  resumable per sample). It writes `samples/<id>/<id>/updates_YYYYMM01_0000.u32`,
  `index/<id>/samples.jsonl` and per-sample stats under
  `filtered/<id>/stats/`.
- `verify.sh`: re-derives every sample with an independently written second
  decoder and requires byte identity. It also checks index fields, decoder
  counters, non-degeneracy, the schedule and manifest totals.
- `scripts/rv_aspath.py`: both decoders, the self-test, and the build,
  verify and check commands.
