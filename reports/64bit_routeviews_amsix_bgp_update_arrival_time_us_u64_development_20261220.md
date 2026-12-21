# RouteViews route-views.amsix BGP4MP_ET receive-time uint64 development

## Outcome

Accepted `routeviews_amsix_bgp_update_arrival_time_us_u64`.

The recipe takes collector receive timestamps of every BGP message that the University of Oregon RouteViews **route-views.amsix** collector (AMS-IX, Amsterdam) logged in its 15-minute MRT UPDATES files. Each timestamp is stored as Unix-epoch microseconds in native file order, one sample per file.

How it differs from neighbouring families:
- **routeviews_rv2_rib_bgp_as_path_length_u8**, the only other RouteViews recipe: different collector (route-views2), different file type (RIB TABLE_DUMP_V2 snapshots), different quantity (AS-path length) and different width.
- **Other u64 event-timestamp families** (google_clusterdata2011 scheduler events, HiSPARC shower triggers, MAVEN STATIC ion events, NIST Bell-test and tbqkd photon time tags, DAVIS346 event camera): this is the same modality with new content, namely a bursty network control-plane point process. Strict v2 measures it as distinct.

## Source and rights

- **Source:** archive.routeviews.org, `route-views.amsix/bgpdata/YYYY.MM/UPDATES/updates.YYYYMMDD.1200.bz2`.
- **Files:** 70 files, 333,507,060 compressed bytes.
- **Pinning:** each file has its Content-Length, ETag and SHA-256 pinned in the manifest. `download.sh` fails on any drift.
- **Schedule:** the fixed 12:00 UTC slot on the 1st and 15th of every month, 2024-01 to 2026-12, which is 72 slots.
  - `updates.20240201.1200.bz2` and `updates.20260915.1200.bz2` return HTTP 404 upstream.
  - Both are declared in `[schedule].skipped_slots` and are never replaced by another hour, day or collector.
- **License:** CC BY 4.0. routeviews.org/routeviews states: "Use of the data created and owned by RouteViews ("RouteViews Data") is licensed under a Creative Commons Attribution 4.0 International License (CC BY 4.0)." The citation DOI is 10.7264/1y7v-2d90.
- **Commercial terms page:**
  - It restates the grant.
  - Commercial derivative works must carry an attribution line, the RouteViews logo and a boilerplate description.
  - The permission can be revoked if attribution is missing or the permission is abused.
  - This is recorded in `usage_notes`. It is the same terms basis as the accepted route-views2 RIB recipe.
- **Re-checks:** `download.sh` re-fetches both pages and asserts the grant and attribution text on every run.

## Shape and conversion

Each natural record is one 15-minute MRT UPDATES file.

For every MRT type-17 (BGP4MP_ET) record:
- the 12-byte header `>IHHI` gives timestamp_s, type, subtype and length; the ET length includes the µs field;
- the body opens with a big-endian uint32 microsecond field;
- the emitted value is `timestamp_s * 1_000_000 + usec`, as little-endian uint64.

This is a lossless integer join of the two native fields. `usec >= 1e6` is fatal. Nothing is offset, sorted, differenced or deduplicated.

All type-17 subtypes are kept under one rule for every file. In the realized output:
- subtype 4 (MESSAGE_AS4): 19,826,951 records;
- subtype 1 (MESSAGE): 142,316 records, in 40 files;
- no STATE_CHANGE records;
- every record carries a BGP UPDATE;
- no non-17 MRT records were skipped.

The manifest labels the series `native_numeric`. The analogous secs+nsecs join in `hf_edged_uslam_davis346_event_timestamps_u64` was labelled `derived_operational_numeric`. Either class is acceptable, and `representation_notes` documents the join exactly.

Documented native character:
- **Bursty point process:** per-file median deltas run from 17 µs (table-transfer bursts) to 472 µs; maxima are 2.5-41 s.
- **Falling message rate:** median values per file are about 301k in 2024 and about 157k in 2026, as the active peer set shrinks.
- **Session-reset slots:** four slots are dominated by table transfers after session resets (2024-03-01, 2025-05-15, 2025-09-15, 2026-09-01).

## Accepted output

| Measure | Value |
|---|---|
| Primary samples | 70 |
| Primary values | 19,969,267 |
| Primary bytes | 159,754,136 |
| Minimum sample | 123,214 values (2026-08-01) |
| Median sample | 254,868 values |
| Maximum sample | 1,751,721 values (2024-03-01) |
| Ties | 0 in every file |
| Negative deltas | 0 in every file |
| Distinct values | 100% per sample |
| Value range | about 1.704e15 to 1.797e15 µs |
| First value after slot start | 0.02-54.25 s |
| Last value after slot start | 899.98-911.80 s |
| Strict v2 verdict | OK |
| Best depth-3 ratio | 5.46 (top op `zl.delta_int`) |
| Production gap | +0.19% |
| Nearest family | `local:orfeo_hpc_net_interface_cumulative_bytes_recv_u64` |

Distance to the nearest family: fdist 0.2445, d_bf 1.82, c_top3 0.31. It is not a clone. There were no redundant series, sibling clones, fill warnings or interleave warnings.

## Judge checks

- **Gate:** `python3 tools/autocollect/gate.py staging/routeviews_amsix_bgp_update_arrival_time_us_u64` passed with no warnings.
- **verify.sh:** I ran it myself.
  - Result: `verify_ok samples=70 values=19969267 total_bytes=159754136 ties=0 negative_deltas=0`.
  - Its second decoder (chunked multi-stream BZ2Decompressor) re-derived every sample byte-identically.
- **build.sh:** uses only local `.data/downloads` files. It runs a synthetic MRT self-test first.
- **Download log:** shows `license_ok`, `commercial_terms_ok` and `updates_files=70`. SHA256SUMS has 70 entries.
- **Independent decode:** I wrote my own decoder with stdlib `bz2.decompress` and a `struct` `>IHHI` walk, separate from both builder decoders.
  - 20260801: 123,214 values from 11 peer ASes. Byte-identical to the stored sample.
  - 20240301: 1,751,721 values from 36 peer ASes. Byte-identical to the stored sample.
  - Both files contain only type-17 records.
- **Byte inspection:** I inspected 6 samples spread over 2024-2026.
  - The values are little-endian epoch µs, within each slot window and strictly increasing.
  - The last decimal digit is uniform (0.10 each), so the values are a real clock, not a counter.
  - The delta distributions are bursty and match the claimed process.
- **Rights:** I fetched both RouteViews pages myself and confirmed the CC BY 4.0 grant and the commercial attribution and revocation terms. The scripts contain no credentials, and no personal data is emitted.
- **Novelty:** I ran a /tmp patched copy of `novelty.py`. The repo copy crashes on an invalid URL in some manifest.
  - URL check: only the same-host route-views2 RIB recipe.
  - Downstream: no hits.
  - Breadth keys: 0 same-type, same-instrument and same-archive entries.
  - The vocabulary confirms a populated u64 event-timestamp modality, so `novelty_kind` is `new_content_same_modality`.
