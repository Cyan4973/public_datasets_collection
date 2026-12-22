# RouteViews route-views.linx BGP RIB Route Originated Time (uint32)

One homogeneous uint32 series: the **Originated Time** of every IPv4-unicast
BGP routing-table entry (RFC 6396 TABLE_DUMP_V2 RIB entry field, Unix seconds)
in a pinned leading 6,000,000-byte prefix of each monthly route-views.linx RIB
snapshot (00:00 UTC on the 1st of the month, 2025-01 .. 2026-12, 24 samples),
in native dump order.

- Source: University of Oregon RouteViews, collector `route-views.linx`
  (multi-peer eBGP at the London Internet Exchange),
  `https://archive.routeviews.org/route-views.linx/bgpdata/YYYY.MM/RIBS/rib.YYYYMM01.0000.bz2`
- License: CC BY 4.0 (RouteViews Data). Quote from
  https://www.routeviews.org/routeviews/ : "Use of the data created and owned
  by RouteViews ("RouteViews Data") is licensed under a Creative Commons
  Attribution 4.0 International License (CC BY 4.0)." The commercial terms page
  https://www.routeviews.org/routeviews/licenses/ restates the grant and adds
  an attribution line, logo and boilerplate for resellers of derivative
  products (see `manifest.toml` `[license]` / `[safety]`). `download.sh`
  re-fetches both pages and fails if the grant sentence or the attribution
  line disappear. Same rights basis as the accepted
  `routeviews_rv2_rib_bgp_as_path_length_u8`,
  `routeviews_rv6_rib_ipv6_prefix_length_u8` and
  `routeviews_amsix_bgp_update_arrival_time_us_u64`.
- Citation: University of Oregon RouteViews Project, DOI 10.7264/1y7v-2d90.

## Material

A RouteViews RIB dump lists, for every prefix, one entry per peer that
announces it. Each entry carries the peer index, the path attributes, and a
32-bit **Originated Time**: the moment the collector received the route it
currently holds from that peer. `dump time - originated time` is the route's
age.

### Why this is a genuine measured quantity, not a calendar helper

The value is not a timestamp attached to a record by the archiver, nor a
date decomposition. It is the per-route state that the collector measured,
and it differs per (prefix, peer). It encodes BGP dynamics directly:

- **Session (re)establishment clusters.** When a peer's BGP session resets,
  the collector re-learns that peer's whole table within a few seconds. Tens
  of thousands of entries then share a handful of adjacent second values
  (2025-06-01 prefix: top values 1748302983 x 13,491, 1748442449 x 12,611,
  1748302987 x 11,441 ...; the largest single value is < 1% of entries).
- **Route-churn tail.** Every individual later update (path change,
  withdrawal and re-announcement) moves that entry's value to the update
  time, giving a long tail of values spread over the weeks before the dump.
- The values of a sample span weeks to months (probes: 2025-06-01 min 1742382516,
  max 1748735999 = 1 s before the dump, 73.5 days; 2026-12-01 111.2 days) with
  ~96k-118k distinct values in ~1.75M entries (probe), i.e. the full low 3 bytes
  are used (`distinct_low3_bytes` in the index; it equals `distinct_values`
  because a sample spans < 2^24 s). The top byte takes one or two values per
  sample, as for any absolute-time 32-bit field.

The stream is non-monotone: within a prefix the peers are listed in ascending
AS-path length, so successive values jump between session-reset clusters and
individual update times. Probe zlib -9 ratio on the LE uint32 bytes: about 5.

## Scope and homogeneity

- **One collector** (`route-views.linx`), **one dump time** (00:00 UTC on the
  1st), **one field**, one unit (Unix seconds), IPv4 unicast only.
- **One dump-order regime, 2025-01 .. 2026-12.** Like route-views2 (see the
  rv2 recipe), linx dumps changed their per-prefix entry order at 2025-01.
  From 2025-01 on, each prefix's peer entries are listed in ascending AS-path
  length (probes: 2025-01-01 10,326/10,326, 2025-06-01 59,068/59,070,
  2026-12-01 60,547/60,558 multi-valued prefixes non-decreasing). Every
  probed 2024 dump (01, 06, 09, 11, 12-01, 12-15) used an unsorted order
  (0.04-4.2% non-decreasing). Entry order changes the local structure of this
  stream, so 2024 is excluded. `verify.sh` asserts >= 98% non-decreasing per
  sample. Realized: 99.20% (2025-04-01, 58,559/59,031, the lowest month) to
  99.99%; every other month is >= 99.88%. The threshold sits far above the
  unsorted 2024 regime and below the 2025-04 outlier. The screener card proposed 2024-2026 (36 months). This recipe keeps
  the 24 months of the regime and does not pad with other days or collectors.
- **Bounded prefix per snapshot.** A full 2025-2026 linx RIB is 154-203 MB
  bzip2 and about 47M entries (~190 MB as uint32) per month, so the whole
  material would be ~4.5 GB of uint32 for 24 months. Each sample is therefore
  the same pinned leading byte range (bytes 0-5999999) of one monthly dump.
  This follows the accepted bounded-prefix-per-file precedent
  (`bam_read_mapq_u8`). A dump lists IPv4 prefixes in ascending order, so every
  sample covers roughly the same address range, 0.0.0.0/0 .. ~27-31.x.x.x
  (`first_prefix`/`last_prefix` in the index). The prefix ends inside a bzip2
  block. The decompressor emits only complete blocks, so the decompressed
  bytes are a deterministic function of the pinned range. The trailing partial
  MRT record is then discarded and its byte count logged
  (`trailing_partial_bytes`).
- **Subtypes.** The PEER_INDEX_TABLE (subtype 1) is parsed first and used for
  validation. Only subtype 2 (RIB_IPV4_UNICAST) entries are emitted. IPv6 (4),
  multicast (3, 5), generic (6) and ADD-PATH (8-12) subtypes would be skipped
  and counted. They do not occur inside a 6 MB prefix (IPv4 comes first), and
  `verify.sh` fails if any appears.

## Conversion

1. `download.sh`: for each of the 24 manifest resources, `curl -fL --range
   0-5999999` (stall-bounded `--speed-limit 1024 --speed-time 120`, retries; a
   partial file is completed with a follow-up range). It requires HTTP 206, a
   `Content-Range: bytes 0-5999999/<upstream_size_bytes>` with the upstream
   size pinned from Content-Length on 2026-12-22 (this detects a replaced
   upstream file), exactly 6,000,000 received bytes, bzip2 magic, and a first
   MRT record that is a TABLE_DUMP_V2 PEER_INDEX_TABLE stamped within
   [00:00, 00:10] UTC on the file date (the collector stamps the dump when the
   job starts; e.g. `rib.20250501.0000` is stamped 00:00:02). It writes `SHA256SUMS`, and the per-prefix SHA-256 is
   pinned into the manifest after the first download.
2. `build.sh`: runs the parser self-test, then (`scripts/linx_mrt.py build`)
   decompresses each prefix in memory with a one-shot `bz2.BZ2Decompressor`
   (multi-stream aware) and walks the 12-byte MRT headers (`>IHHI`). For each
   RIB_IPV4_UNICAST record it reads the sequence number, prefix length, prefix
   bytes and entry count. For each entry it reads `>HIH` (peer index,
   originated time, attribute length) and walks the attribute block (structural
   validation, plus the AS-path length used only for the order-regime
   statistic). Each originated time is written as a little-endian uint32 in
   dump order to
   `samples/<id>/<id>/rib_YYYYMM01_0000.u32`, and `index/<id>/samples.jsonl` is
   written with min/max/distinct computed from the stored uint32. The build is
   resumable per sample and parallel (`BUILD_JOBS`, default 16).
3. `verify.sh`: re-derives every sample with an independently written decoder
   (64 KiB-chunked `BZ2Decompressor`, `int.from_bytes` over a sliding buffer)
   and requires byte identity. It then checks the index fields against the
   stored bytes (sha256, min, max, distinct, distinct low-3-byte count), the
   trailing-partial byte count, peer count, record count and prefix range. It
   also requires >= 1,000,000 entries, >= 1,000 distinct values, no value
   > 80% of a sample, no non-IPv4 subtype, >= 20 peers, the single order
   regime, every value in [2000-01-01, dump time + 1 h], dump timestamps within
   10 minutes after 00:00 UTC of the file date, unique timestamps and payloads, the manifest
   `sample_count`/`total_size_bytes`, and the 1 GB cap.

Missing-value policy: none. Every entry in every complete MRT record is
emitted, and nothing is clamped or remapped. Out-of-range values, unexpected
MRT types, peer indexes out of range and structural inconsistencies are
fatal.

## Scripts

- `download.sh`: license pages + 24 pinned byte-range prefixes (24 x 6,000,000
  B = 144,000,000 B plus two small HTML pages).
- `build.sh`, `verify.sh`: thin wrappers around `scripts/linx_mrt.py`.
- `scripts/linx_mrt.py`: `check` (download validation), `selftest` (both
  decoders against synthetic multi-block bzip2 MRT streams truncated
  mid-block, with IPv6 records, extended-length and > 255-hop AS_PATHs, and
  negative cases), `build`, `verify`. Pure standard library.

The parser was written for this recipe, using the rv2 recipe's MRT parser as a
reference. It imports nothing from other recipes.

## Realized scope

Expected from the probes: 24 samples, ~1.75M entries each, ~42M values,
~168 MB primary output. The exact counts are filled in after the build.
