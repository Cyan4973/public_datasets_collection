# RouteViews route-views.sydney BGP UPDATE community values (uint32)

This dataset holds every **RFC 1997 standard BGP community** word carried in
the COMMUNITIES path attribute (type 8) of the BGP UPDATE messages that the
University of Oregon RouteViews **route-views.sydney** collector logged from
its peers. Each word is a native 32-bit protocol value: the tagging AS number
sits in bits 16–31 and that AS's operator-defined code in bits 0–15. Examples:
`7575:1000`, `4826:500`, `0:x` (route-server "do not announce to AS x") and
`65535:65281` (NO_EXPORT).

Values are stored as little-endian `uint32` in MRT record order, then attribute
order, then stored word order. There is one sample per 15-minute MRT UPDATES
file.

- **Collector:** route-views.sydney only. The other RouteViews collectors have
  different peer sets and community vocabularies and are not mixed in.
- **Slots:** the fixed 00:00 UTC file (`updates.YYYYMM01.0000.bz2`, covering
  00:00:00–00:14:59) on the 1st of every month, 2018-01 to 2026-12. That is
  108 slots, of which 106 exist upstream.
  - `updates.20220601.0000.bz2` and `updates.20220701.0000.bz2` returned
    HTTP 404 on 2026-12-24. The listings for those months start at `.0137`
    and `.1958` on the 1st, which points to collector outages.
  - Both slots are skipped and listed in `manifest.toml [schedule].skipped_slots`.
    No other hour, day or collector replaces them. `verify.sh` checks the
    schedule.
- **License:** CC BY 4.0. The RouteViews page says: "Use of the data created
  and owned by RouteViews ("RouteViews Data") is licensed under a Creative
  Commons Attribution 4.0 International License (CC BY 4.0)." This was
  re-fetched on 2026-12-24.
  - Cite DOI 10.7264/1y7v-2d90.
  - Commercial derivative works must carry the attribution line given at
    https://www.routeviews.org/routeviews/licenses/.
  - `download.sh` re-checks both pages on every run.

## Quantity and conversion

Decoding uses MRT (RFC 6396), BGP-4 (RFC 4271) and communities (RFC 1997):

1. Stream-decompress the `.bz2` file. Multi-stream input is handled.
2. Read each 12-byte MRT header `>IHHI`: timestamp_s, type, subtype, length.
3. Decode only types 16 (BGP4MP) and 17 (BGP4MP_ET). A type-17 body opens with
   a 4-byte microsecond field, which is skipped.
4. Decode only the MESSAGE subtypes 1, 4, 6 and 7, plus the ADDPATH subtypes
   8–11. The peer and local AS fields are 2 bytes for subtypes 1, 6, 8 and 10,
   and 4 bytes for the others. Then skip the ifindex and read the AFI: AFI 1
   means 4-byte peer and local IPs, AFI 2 means 16-byte IPs.
5. Check the BGP marker and that the BGP length equals the bytes left in the
   MRT record. Only UPDATE messages (BGP type 2) are walked.
6. In each UPDATE, skip the withdrawn routes, then walk the path attributes:
   flags, type, and a length of 2 bytes if flag 0x10 is set, else 1 byte.
7. For **type 8 only**, unpack the value as `>%dI` and append the words as
   little-endian `uint32`.

The following are **not** emitted: LARGE_COMMUNITY (32), EXTENDED COMMUNITIES
(16), AS_PATH, MED and NLRI. The recipe has a single primary series. No other
attribute from these files is added as a family.

Records with other subtypes or types are skipped and counted in the index
(`mrt_types`, `bgp4mp_subtypes`, `bgp_message_types`): STATE_CHANGE records,
non-UPDATE BGP messages and non-BGP4MP MRT records.

The following are **fatal** in `download.sh`, `build.sh` and `verify.sh`:

- a type-8 length that is not a multiple of 4;
- any attribute or withdrawn-routes length that overruns its block;
- a BGP/MRT length mismatch, a missing marker, or an AFI other than 1 or 2;
- a truncated MRT record or bz2 stream;
- non-BGP4MP records making up more than 1 % of a file.

Zero-length COMMUNITIES attributes and UPDATEs with two type-8 attributes are
counted (`empty_community_attributes`, `multi_community_updates`) and kept
as-is.

## Character of the data (probe files, full build pending)

| File | bz2 size | MRT records | UPDATEs with COMMUNITIES | values | distinct | tagging ASNs | modal share | ≥ 2^31 | zlib-9 | xz |
|---|---|---|---|---|---|---|---|---|---|---|
| 2018-01-01 | 154 KB | 16,617 (type 16, subtypes 4/1) | 12,053 | 48,426 | 594 | 83 | 0.109 | 7.8 % | 11.1× | 14.9× |
| 2021-03-01 | 408 KB | 36,289 (type 16, subtype 4) | 28,367 | 136,210 | 1,805 | 223 | 0.047 | 15.1 % | 8.6× | 13.9× |
| 2026-12-01 | 5.2 MB | 271,741 (type 17, subtype 4) | 233,821 | 2,450,618 | 5,628 | 605 | 0.025 | 16.0 % | 11.3× | 25.8× |

- **Motif-rich and highly compressible.** Consecutive UPDATEs often repeat the
  same community set, for example during route-server re-announcements.
  - Top tagging ASNs: 7575 (AARNet), 4826 (Vocus) and 24516 in the early
    years; 0 (route-server action communities), 6939, 35280, 7578 and 3356
    in 2026.
  - Values span the whole 32-bit range. About 8–16 % are ≥ 2^31 (ASN ≥ 32768,
    including the 65535 well-known block), so all four bytes are used.
- **Volume grows about 50× from 2018 to 2026** as peers join the collector.
  The bz2 files grow from 154 KB to 5.2 MB, and a few months carry table
  transfers after session resets (2018-03: 4.2 MB; 2021-03: 5.6 MB). This is
  growth inside one regime: the collector, attribute and packing are the same
  throughout.
- **The MRT type changes from 16 to 17 at 2023-07** (realized: every file
  2018-01..2023-06 is type 16, subtypes 4 and 1; every file 2023-07..2026-12 is
  type 17 subtype 4), when the collector began writing microsecond timestamps.
  That changes only the MRT timestamp header. The BGP message and the
  COMMUNITIES encoding are identical.
- **Realized scope (build 2026-12-24):** 106 samples, 54,679,067 values,
  218,716,268 bytes, from a 171,064,101-byte download. Per-file value counts
  range from 48,426 (2018-01) to 2,452,723 (median 303,866.5); distinct values per
  file 594–7,573; modal share per file 0.016–0.237. No zero-length or
  duplicate COMMUNITIES attributes occurred. All 106 sha256 values are pinned
  in the manifest (3 from probes, 103 from the first full download).

## Novelty and neighbours

- No local recipe, registry row or downstream family carries BGP communities.
  The `novelty.py` vocabulary has no community measurement type.
  - The four accepted `routeviews_*` recipes use other collectors (route-views2,
    route-views6, linx and amsix) and other quantities: AS-path length (u8),
    IPv6 prefix length (u8), route originated time (u32) and message receive
    time (u64).
  - No source file is shared with them. `route-views.sydney` appears in no
    accepted manifest.
- **Caveat:** community words are packed operator codes (an ASN namespace plus
  a coded value), closer to structured identifiers than to magnitudes. The
  case for including them is that they are native protocol attribute words
  with strong internal structure and sorted lists.

## Files

- `discover.sh`: documents how the slot list, Content-Length sizes and ETags
  were resolved (one HEAD per slot). It is not part of the build path.
- `download.sh` first checks the license pages. Then, for each file, it:
  - HEADs the URL and fails on any ETag or size drift;
  - resumes with `curl -C -`, stall-bounded;
  - checks the size and runs `bzip2 -t`;
  - runs a **full decode** (`rv_communities.py check`) that enforces every
    fatal rule above and checks that the first MRT timestamp falls inside the
    00:00 slot;
  - writes `SHA256SUMS` and fails on any mismatch against a pinned sha256.

  Three sha256 values are pinned from probe downloads; the rest are pinned
  from the first full download's `SHA256SUMS`.
- `build.sh` runs the synthetic self-test, then the build decoder
  (`bz2.open` + `struct`), in parallel and resumable per sample. It writes:
  - `samples/<id>/<id>/updates_YYYYMM01_0000.u32`;
  - per-sample stats under `filtered/<id>/stats/`;
  - `index/<id>/samples.jsonl`.
- `verify.sh` re-derives every sample with a second, independently written
  decoder and requires byte identity. That decoder uses a chunked multi-stream
  `BZ2Decompressor`, explicit reassembly of records that span chunks, and
  `int.from_bytes`. It then checks:
  - the index fields;
  - min, max, distinct count, modal share and SHA-256 from the stored bytes;
  - that every decoder counter matches between both decoders and the index;
  - non-degeneracy: at least 1,000 values, at least 100 distinct, modal share
    at most 50 %, and at least 100 UPDATEs with COMMUNITIES;
  - the schedule, the manifest totals and the 1 GB cap.
- `scripts/rv_communities.py selftest` builds a synthetic MRT stream and checks
  both decoders against the expected words at several chunk sizes. The stream
  covers:
  - types 16 and 17;
  - subtypes 1, 4, 6, 7 and 9, plus STATE_CHANGE_AS4;
  - AFI 1 and 2;
  - COMMUNITIES attributes with and without the extended-length flag,
    including 80-word lists;
  - empty and duplicate type-8 attributes;
  - ignored attribute types 16, 32, 14 and 4, KEEPALIVE messages and foreign
    MRT types;
  - records that span chunks, and a two-stream bz2 file split mid-record.

  It also confirms that both decoders reject truncated bz2 input, truncated
  records, COMMUNITIES lengths of 6 and 3, attribute overruns, a BGP/MRT
  length mismatch and AFI 7.
