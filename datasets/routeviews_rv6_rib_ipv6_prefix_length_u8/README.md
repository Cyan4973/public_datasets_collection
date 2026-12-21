# RouteViews route-views6 BGP RIB IPv6 Prefix Length (uint8)

This recipe collects the announced **IPv6 prefix length** (mask bits, 0..128)
of every prefix in the BGP routing table of the University of Oregon
**RouteViews** IPv6 collector `route-views6`. It takes one value per prefix
record, in native dump order. The source is one routing-table snapshot per
month: the first RIB dump dated the 1st of each month, 2009-01 through 2026-12,
which gives 214 snapshots.

Data: University of Oregon RouteViews Project, <https://www.routeviews.org/>,
DOI 10.7264/1y7v-2d90, licensed **CC BY 4.0**. The project page states: "Use
of the data created and owned by RouteViews ("RouteViews Data") is licensed
under a Creative Commons Attribution 4.0 International License (CC BY 4.0)."
The "Commercial Terms of Use for RouteViews BGP Data Services"
(<https://www.routeviews.org/routeviews/licenses/>) restate that grant. For
anyone who sells derivative products, they add an attribution line, the
RouteViews logo and a boilerplate text, all copied into `manifest.toml`
`[safety].usage_notes`. `download.sh` re-fetches both pages and fails if the
grant sentence or the attribution line disappears. Both checks passed on
2026-12-21.

## Material

- Source:
  `https://archive.routeviews.org/route-views6/bgpdata/YYYY.MM/RIBS/rib.YYYYMM01.HHMM.bz2`,
  bzip2-compressed MRT `TABLE_DUMP_V2` files (RFC 6396). There are 214 files,
  0.13-28 MB each, 2,395,858,026 bytes in total.
- Resolution: `discover.sh` resolved the file list on 2026-12-21. For each
  month it takes the lexicographically first `rib.YYYYMM01.*.bz2` in the
  month's `RIBS/` listing, and pins the size from HTTP Content-Length. That
  file is normally the 00:00 UTC dump. The exceptions are 2010-01, where the
  first dump is at 08:00, and 2021-08..2022-07, where the 00:00 dump does not
  exist and the first dump is at 02:00.
- Declared gaps, skipped and never substituted:
  - 2009-02: the first dump dated the 1st, `rib.20090201.0132.bz2`, is a
    14-byte empty bzip2 stream.
  - 2009-03: no dump is dated the 1st.
- Excluded era: route-views6 files from 2003-05 to 2008-12 use the legacy MRT
  `TABLE_DUMP` format (type 12), which stores one record per (prefix, peer)
  pair. That is a different record granularity, so the family starts at the
  first all-TD2 month, 2009-01.
- Checksums: RouteViews publishes none. `download.sh` wrote SHA-256 values to
  `SHA256SUMS` on the first download (2026-12-21). All 214 are pinned in
  `manifest.toml` and enforced on re-download.
- Natural record: one complete RIB snapshot file gives one sample. Each sample
  holds the prefix length of every `RIB_IPV6_UNICAST` (TD2 subtype 4) record,
  in file order. TD2 lists each prefix once, with all its peer entries inside
  the record, so this is one value per prefix, not one per peer route. Sample
  size grows with the IPv6 table: 1,586 prefixes in 2009-01 (18 peers) and
  271,393 in 2026-12 (26 peers, 4.59 M RIB entries).
- Quantity: the routing-specificity attribute of each announced route. Values
  sit on a sparse lattice: /29 and /32 for RIR allocations, /36, /40 and /44
  for sub-allocations, /48 for end-site blocks (the minimum globally routable
  size), and /64 and /128 for leaked more-specifics. A /0 is a default route
  announced by a peer and is kept. Distributions from the probes:
  - 2009-01: 28 distinct values, range 16..64, mode 32 (65%), then 48 (25%).
  - 2026-12: 52 distinct values, range 0..128, mode 48 (47%), then 32, 44, 40,
    36 and 47.
- Order: the dump is address-sorted. Both probe files had 0 inversions of the
  (address, length) key, so a covering prefix is followed by runs of its
  more-specifics, e.g. one ISP's /32 followed by its /48s. The 2026-12 dump
  holds 4 adjacent records that repeat the same (prefix bytes, length) key.
  They are native records, so they are kept and counted in
  `adjacent_duplicate_prefix_records`. Across the full build there are 32,356
  such records out of 18,811,293 values (0.17%), in 104 of the 214 samples,
  and at most 1.16% of one sample (2021-08). In the 2025-07 dump, every one
  of its 446 duplicate records carries a peer set disjoint from the record
  before it: the collector split one prefix's peer entries across two
  records.
- Homogeneity: one collector, one address family, one quantity, one MRT
  format (TD2), and one dump-order regime. `verify.sh` asserts the order
  (at most 0.1% inversions per sample). The value mix drifts over 18 years
  (the /48 share rises), but the unit, lattice and generation process stay
  the same. route-views2 and IPv4 files are not used: those are the source of
  the accepted `routeviews_rv2_rib_bgp_as_path_length_u8` recipe, and no
  source file is shared with it.

## Conversion

`scripts/rv6_mrt.py` uses only the standard library:

1. Stream-decompress the `.bz2` in memory.
2. Walk the 12-byte MRT headers (`>IHHI`). Only type 13 is allowed. Exactly
   one PEER_INDEX_TABLE (subtype 1) must come first, and it is walked
   completely.
3. For each subtype 4 record:
   - read the sequence number, the prefix length (checked to be 128 or less),
     the `ceil(len/8)` prefix bytes and the entry count
   - walk every RIB entry (peer index checked against the peer table,
     originated time, attribute length and attributes)
   - require that the walk consumes the record exactly, which cross-checks
     the entry count against the record length
   - append the prefix-length octet as one `uint8`
4. Skip known other subtypes and count them per sample in `skipped_subtypes`:
   2, 3, 5, 6, and the ADD-PATH subtypes 8-12 (including 10,
   `RIB_IPV6_UNICAST_ADDPATH`). ADD-PATH records are never mixed in. None
   occurred in the probes.
5. Write `samples/<id>/<id>/rib_YYYYMMDD_HHMM.u8`.

Missing-value policy, identical in build and verify: there are no missing
values. Any of the following is fatal, and nothing is clamped or silently
skipped:

- an unknown type or subtype
- a prefix length above 128
- a peer index out of range
- an entry-walk or length mismatch
- truncation
- a missing or repeated peer table

## Scripts

- `discover.sh`: documents the resolution only. It is not run by the
  pipeline.
- `download.sh`:
  - fetches with curl, resumable (`-C -`) and bounded by stall limits
    (`--speed-limit`/`--speed-time`), never `--max-time`
  - checks the exact size, the bzip2 magic and `bzip2 -t`
  - checks that the first MRT record is a TD2 PEER_INDEX_TABLE stamped within
    1 h of the time in the file name
  - writes SHA-256 and enforces it once pinned
- `build.sh`:
  - runs the parser self-test first
  - then uses decoder A (`bz2.open` + `struct`): parallel (`BUILD_JOBS`),
    resumable per sample through stats JSON + SHA-256 under
    `filtered/<id>/stats/`
  - writes `index/<id>/samples.jsonl`
- `verify.sh`:
  - runs the self-test
  - re-derives every sample with decoder B, which is written separately
    (chunked multi-stream `BZ2Decompressor`, `int.from_bytes`), and requires
    byte identity
  - checks every index field against decoder B, with min/max taken from the
    stored bytes
  - checks that values are 128 or less, at least 10 distinct values, a mode
    of 32 or 48 with a fraction of 0.80 or less, and at least 1,000 values per
    sample
  - checks the address order, the timestamps, that payloads and timestamps are
    unique, the manifest totals and the 1 GB cap

The self-test builds synthetic MRT input that covers:

- a multi-stream bzip2 file
- IPv4 and IPv6 peers with 2-byte and 4-byte AS numbers
- /0 and /128 prefixes
- a skipped ADD-PATH record and a skipped IPv4 record
- an adjacent duplicate and a sequence mismatch
- an inversion counter

It also covers these negative cases: prefix length 129, an out-of-range peer,
an unknown subtype, a non-TD2 type, a missing peer table, a mismatch between
entry count and record length, a truncated record, a truncated bz2 file, and
a repeated peer table. Both decoders gave identical bytes and statistics on
the real 2009-01 and 2026-12 dumps: about 8 s for the 24 MB 2026 file.

## Scope

The download is 214 files, 2,395,858,026 bytes. The realized primary output
is 214 samples and 18,811,293 bytes (one byte per value). Samples range from
1,586 values (2009-01) to 271,393 (2026-12), with a median of 52,526.

Build results:

- no skipped subtypes in any dump: only subtypes 1 and 4 occur, so there is
  no ADD-PATH
- 0 address-order inversions and 0 sequence-number mismatches in every
  sample
- the mode is 32 (about 65%) in 2009 and 48 (43-47%) from 2017 on
- 28 to 63 distinct values per sample
- the full range 0..128 is present in recent dumps

On this machine, `build.sh` takes about 1.5 min and `verify.sh` about 1.7 min
(parallel).

Similarity (Strict v2, `tools/autocollect/strict_v2.py gate`, 2026-12-21):
the verdict is OK and no series is redundant. The nearest 8-bit family is
`modis_mod21a2_8day_emis32_u8` (fdist 0.357, d_bf 0.385). The accepted
`routeviews_rv2_rib_bgp_as_path_length_u8` is at fdist 0.871 (rank 204 of 683
8-bit families), with best_bf 11.0 against 5.52 here.
