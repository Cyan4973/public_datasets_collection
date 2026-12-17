# RouteViews route-views2 BGP RIB AS-Path Length (uint8)

Per-route **BGP AS-path length** (autonomous-system hop count) for every
IPv4-unicast entry of 24 monthly routing-table snapshots from the University
of Oregon **RouteViews** collector `route-views2`: the 00:00 UTC RIB dump of
the 1st of each month, 2025-01 through 2026-12.

Data: University of Oregon RouteViews Project, <https://www.routeviews.org/>,
DOI 10.7264/1y7v-2d90, licensed **CC BY 4.0**. The project page states: "Use
of the data created and owned by RouteViews ("RouteViews Data") is licensed
under a Creative Commons Attribution 4.0 International License (CC BY 4.0)."
`download.sh` re-fetches that page and fails if the grant sentence is gone.

RouteViews also publishes "Commercial Terms of Use for RouteViews BGP Data
Services" at <https://www.routeviews.org/routeviews/licenses/>. That page
restates the CC BY 4.0 grant and adds attribution requirements for anyone who
sells services, products, reports or other derivative works based on
RouteViews Data to third parties:

- the attribution line "This [Product/Report] utilizes data provided by
  RouteViews (www.routeviews.org). Use of this data is subject to the CC BY 4.0
  license."
- the RouteViews logo (<https://www.routeviews.org/routeviews/logos/>)
- the boilerplate description: "With contributions from network operators and
  volunteers all over the world, RouteViews collects BGP data by direct peering
  at Internet Exchange Points (IXPs) or multi-hop peering. Data are archived and
  made publicly available for download at archive.routeviews.org,
  lg.routeviews.org, and api.routeviews.org."

The page calls the permission revocable if this attribution is not given or
the permission is abused, and it disclaims warranty and liability. These
requirements are copied into `manifest.toml` `[safety].usage_notes`.
`download.sh` also fetches this page and fails unless it still carries its
title, the CC BY 4.0 grant sentence and the attribution line.

## Material

- Source: `https://archive.routeviews.org/bgpdata/YYYY.MM/RIBS/rib.YYYYMM01.0000.bz2`,
  bzip2-compressed MRT `TABLE_DUMP_V2` files (RFC 6396). There are 24 files,
  68-95 MB each, 1,950,859,597 bytes in total. Sizes are pinned from HTTP
  Content-Length (2025 files on 2026-12-16, 2026 files on 2026-12-17).
  RouteViews publishes no checksums, so the SHA-256 values in `manifest.toml`
  come from the first download of each file, and `download.sh` enforces them.
- Natural record: one complete RIB snapshot file gives one sample. Each sample
  holds every `RIB_IPV4_UNICAST` entry in native dump order: prefixes in
  address order, then the peer entries of each prefix. That is 16.9-22.5 M
  entries per snapshot over 1.03-1.17 M prefixes, so 15.5-21.5 entries per
  prefix. The PEER_INDEX_TABLE lists 27-29 configured peers.
- Quantity: for each (prefix, peer) route, the RFC 4271 path length, i.e. the
  sum of ASN counts of AS_SEQUENCE segments plus 1 per AS_SET segment. AS_CONFED
  segments count 0. AS_PATH uses 4-byte ASNs in TD2. Over the 24
  snapshots, realized values run 1-237 (per-sample max 69-237), with mode 4
  in every sample. 3 and 4 make up 58-64% of entries, 99.3-99.5% are at most
  12, and AS prepending gives a thin tail. No entry lacked an AS_PATH, no
  AS_PATH was empty, and no confederation segments occurred. AS_SET segments
  are rare (2.6-5.2 k per snapshot).
- Entries over 255: from 2026-04 on, each file holds 1-10 routes whose
  AS_PATH is 257-260 hops long (extreme prepending). uint8 cannot store
  them, so they are skipped and counted, never clamped. The counts for
  2026-04..12 are 1, 6, 8, 8, 8, 10, 8, 6 and 7, 59 of 471.8 M entries in
  total. The first build found them, because the old policy made such
  lengths fatal; the policy changed instead of dropping 9 months.
- Homogeneity: one collector, one address family, one quantity, one snapshot
  time of day, and one dump-order regime.
  - Why it starts in 2025-01: from 2025-01 on, route-views2 lists the peer entries of
    each prefix in ascending AS-path length. That holds for 99.963-99.996% of
    the 1.0-1.1 M prefixes that have more than one distinct value, and `verify.sh`
    requires at least 99.9%. Every 2024 dump used a different, unsorted entry
    order, with only 0.1-0.4% of prefixes non-decreasing, and compressed about
    2x worse: the zlib ratio was ~0.17 against ~0.085. The author phase
    downloaded 24 months (2024-2025). The build phase found this break and
    dropped 2024 so that the family does not mix two ordering regimes.
  - The 2026 months keep the same regime. The repair phase added them after
    the judge's 2 MiB prefix probes of 2026-01/06/12 showed 99.98-100% of
    multi-valued prefixes non-decreasing. The full build confirms it:
    99.972-99.996% for the 2026 files, against 99.963-99.993% for 2025.
  - The peer count stays at 27-29. Entries per prefix drift from 20.7 (early
    2025) to about 16 (2026) as peer sessions come and go, which is normal
    collector evolution.
  - Other collectors, IPv6 RIBs, and intra-day snapshots are deliberately
    excluded.

## Conversion

`scripts/rv_mrt.py` uses only the standard library:

1. Stream-decompress the `.bz2` in memory. The 1.6-2.2 GB of decompressed MRT
   is never written to disk.
2. Walk the 12-byte MRT headers (`>IHHI`). Only type 13 is allowed. Exactly one
   PEER_INDEX_TABLE (subtype 1) must come first. Subtype 2 entries are
   emitted. Subtype 4 (IPv6) and every other subtype are skipped and counted.
3. For each entry, walk the path attributes. Flag `0x10` selects a 2-byte
   attribute length. Find AS_PATH (type 2) and sum its segments.
4. Write one `uint8` per entry to
   `samples/<id>/<id>/rib_YYYYMM01_0000.u8`.

Missing-value policy, identical in build and verify:

- An entry with no AS_PATH attribute is skipped and counted. More than 0.1% of
  such entries is fatal.
- An empty AS_PATH emits 0.
- An entry with a length above 255 is skipped, counted and its length
  logged in the stats JSON and the index field `entries_over_255_skipped`.
  More than 100 such entries in one file is fatal.
- An unknown segment type, a peer index out of range, or
  any length or overrun inconsistency is fatal. Nothing is clamped.

## Scripts

- `download.sh`:
  - downloads the files with curl, resumable (`-C -`) and bounded by stall
    limits rather than a fixed timeout
  - checks the exact size, the bzip2 magic, `bzip2 -t`, and that the first MRT
    record is a TD2 PEER_INDEX_TABLE stamped 00:00 UTC on the file date
  - records SHA-256 and compares it with the manifest value once pinned
- `build.sh`:
  - uses local files only, in parallel across files (`BUILD_JOBS`)
  - resumes per sample (a stats JSON with SHA-256 for each sample under
    `filtered/<id>/stats/`)
  - writes `index/<id>/samples.jsonl` with min and max taken from the stored
    bytes
- `verify.sh`:
  - re-derives every sample with a second, separately written decoder
    (chunked multi-stream `BZ2Decompressor`, `int.from_bytes`) and requires
    byte identity with the stored sample
  - checks the index fields, SHA-256, and min/max
  - checks that both decoders and the index agree on the skip counts (missing
    AS_PATH, length > 255)
  - asserts the single dump-order regime: at least 99.9% of multi-valued
    prefixes must be non-decreasing in path length
  - rejects degenerate samples: fewer than 10 distinct values, a mode outside
    2..6, or one value above 80%
  - checks the MRT timestamp against the file name, rejects duplicate
    timestamps or payloads, and checks the manifest totals and the 1 GB cap

The parser was self-tested on synthetic MRT input covering:

- extended-length attributes, AS_SET, and confed segments
- empty and missing AS_PATH
- a skipped IPv6 subtype and a multi-stream bz2
- negative cases: truncated bz2 or record, out-of-range peer, bad segment
  type, non-TD2 type
- after the policy change, an entry with a 258-hop path, skipped identically
  by both decoders, and the over-255 cap being enforced

It was also run on real 2 MiB prefixes of the 2024-01 and 2025-12 RIBs. The
two decoders gave identical bytes at about 2 µs per entry.

## Realized scope

The download is 24 files, 1,950,859,597 bytes. The primary output is 24
samples (2025-01..2026-12) of 16,921,071 to 22,504,121 uint8 each,
471,817,363 bytes in total: 254,759,745 bytes for 2025 and 217,057,618 for
2026.
