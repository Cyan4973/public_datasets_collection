# RouteViews route-views.chicago announced IPv6 prefix network addresses (upper 64 bits, uint64)

This dataset holds the **network part of every IPv6 unicast prefix announced**
in the `MP_REACH_NLRI` path attribute (type 14, AFI 2 / SAFI 1) of the BGP
UPDATE messages that the University of Oregon RouteViews
**route-views.chicago** collector (Equinix Chicago IXP) logged from its eBGP
peers. A prefix `P/L` with `L ≤ 64` is stored as the first 8 bytes of its
zero-padded 128-bit network address, read big-endian. That is the whole network
part, so nothing is lost. Values are little-endian `uint64` in MRT record
order, then attribute order, then NLRI order, with one sample per 15-minute
MRT UPDATES file.

- **Source format / field:** MRT BGP4MP (`source_format`), BGP UPDATE
  MP_REACH_NLRI IPv6-unicast NLRI (`source_field`).
- **Collector:** route-views.chicago only. No other collector is mixed in, and
  no accepted recipe uses route-views.chicago.
- **Slots:** the fixed 00:00 UTC file (`updates.YYYYMMDD.0000.bz2`, covering
  00:00:00–00:14:59) on the **1st and 15th** of every month, 2020-01 to 2026-12.
  All **168** slots exist and are non-empty: `discover.sh` sent one HEAD per
  slot on 2026-12-24, and file sizes range from 565,994 to 6,938,721 bytes.
  Absent or empty slots would be listed in `manifest.toml
  [schedule].skipped_slots` and never replaced by another hour, day or
  collector. `verify.sh` checks the schedule.
- **Why the window starts in 2020:** the collector's archive goes back to
  2016-06, and all 2017–2019 00:00 slots also exist. The probe 00:00 files of
  2017-01-01, 2017-07-01, 2018-01-01 and 2019-07-01, however, yield only
  2,594–9,052 announced IPv6 prefixes (21–72 KB) each. One table transfer on
  2018-07-01 gives 51,774. From 2020 on, even the three smallest files by bz2
  size (2020-01-01, 2020-02-01, 2020-03-15) give 23,367–31,432 values
  (187–251 KB). Rather than pad the recipe with thin samples, it starts at
  2020-01.
- **License:** CC BY 4.0. www.routeviews.org/routeviews/ and
  www.routeviews.org/routeviews/licenses/ (both fetched 2026-12-24) state:
  "Use of the data created and owned by RouteViews ("RouteViews Data") is
  licensed under a Creative Commons Attribution 4.0 International License
  (CC BY 4.0)."
  - Cite DOI 10.7264/1y7v-2d90.
  - Commercial derivative works must carry the attribution line given on the
    licenses page.
  - RouteViews may revoke the permission if attribution is missing or the
    permission is abused.
  - `download.sh` re-checks both pages on every run.
  - The rights basis is the same as for the accepted `routeviews_*` recipes.

## Quantity and conversion

Decoding follows MRT (RFC 6396), BGP-4 (RFC 4271), multiprotocol BGP
(RFC 4760) and ADD-PATH (RFC 7911 / RFC 8050):

1. Stream-decompress the `.bz2`. Multi-stream input is handled.
2. Read each 12-byte MRT header `>IHHI`: timestamp_s, type, subtype, length.
   Only types 16 (BGP4MP) and 17 (BGP4MP_ET) are decoded. A type-17 body opens
   with a 4-byte microsecond field, which is skipped.
3. Walk subtypes 1 (MESSAGE, 2-byte AS), 4 (MESSAGE_AS4), 8 (MESSAGE_ADDPATH)
   and 9 (MESSAGE_AS4_ADDPATH). STATE_CHANGE (0/5), the collector-originated
   LOCAL subtypes (6/7/10/11) and any other subtype are counted and skipped.
   Skip the peer AS, local AS and ifindex. Read the AFI (1 means 4-byte IPs,
   2 means 16-byte IPs), then skip the peer and local IPs.
4. Check the BGP marker and that the BGP length equals the bytes left in the
   MRT record. Only UPDATE messages are walked.
5. Skip the withdrawn routes, then walk the path attributes one by one. Each
   has flags, a type, and a 1-byte length, or a 2-byte length when the
   **extended-length flag 0x10** is set.
6. For each `MP_REACH_NLRI` with **AFI 2 / SAFI 1**, read AFI, SAFI and the
   next-hop length, skip the next hop and the reserved byte, then read NLRI
   entries up to the end of the attribute. The next hop is 16 bytes, or 32 with
   a link-local address. Its length is counted per sample (`v6u_nexthop_lengths`)
   and never emitted.
7. **ADD-PATH.** A 4-byte path ID precedes each NLRI entry when ADD-PATH is in
   use. Subtypes 8/9 announce it, but collectors also log ADD-PATH peers under
   plain subtype 4 (the accepted route-views.eqix recipe found such a peer).
   The encoding is decided per file and per key `(peer AS, peer IP, ADD-PATH
   label)`, over all of that key's IPv6-unicast NLRI blocks:
   - `C` means every block parses as classic NLRI (L ≤ 128, exact fit).
   - `A` means every block parses as ADD-PATH NLRI.
   - `Z` means some classic parse contains a `::/0`.
   - Records labelled 8/9 use ADD-PATH if `A`, otherwise classic if `C`.
   - Records labelled 1/4 use classic if `C` and not (`Z` and `A`), otherwise
     ADD-PATH if `A`.
   - Blocks of a key that fits neither encoding are skipped and counted. They
     are fatal above 1 % of a file's blocks.

   Path IDs are dropped.
8. Each NLRI entry is a length byte `L` followed by `ceil(L/8)` octets.
   - **`L > 64` is dropped and counted** (`long_prefixes_dropped`), never
     truncated. It is fatal above 1 % of a file's prefixes. The six 2020–2025
     probe files drop 8 of 686,477 prefixes in total.
   - Otherwise, right-pad the octets with zero bytes to 8, unpack as `>Q`, and
     store as little-endian `uint64`.
   - No masking, sorting or deduplication is applied. Bits past `L` are kept
     verbatim and counted (`nonzero_host_bit_prefixes`, 0 in the probes).

These are **not** emitted: withdrawals (`MP_UNREACH_NLRI`, counted), IPv4
NLRI (classic field and MP_REACH AFI 1, counted), other AFI/SAFI, next hops
and the prefix length. Only one quantity is stored. The prefix length shows up
as trailing zero bits, and its histogram is kept in the index for reference.

The deterministic skip policy is screener note 4 ("skip truncated or malformed
records deterministically, with counters"). Both decoders must agree on every
counter:

- **Malformed records** are counted by reason (`malformed_records`). They are
  fatal above 0.1 % of a file's MRT records. Reasons: BGP4MP header truncated,
  AFI not 1/2, missing marker, BGP length different from the MRT remainder,
  withdrawn/attribute/attribute-value overrun, short MP_REACH.
- **A truncated final MRT record** is counted in `truncated_tail_bytes`.
- **A truncated bz2 stream** is fatal. `download.sh` also runs `bzip2 -t`.
- **Non-BGP4MP records** are fatal above 1 % of a file.

None of these occurred in the probe files.

## Why these are numbers, not opaque IDs

The values are positions in the IPv6 address space. Evidence from the probe
files (2020-01-01, 2020-02-01, 2020-03-15, 2020-07-01, 2022-01-01,
2025-06-01):

| File | values | distinct | /16s | /32s | in 2000::/3 | ≥16 trailing zero bits | adjacent same /32 | shuffled same /32 |
|---|---|---|---|---|---|---|---|---|
| 2020-01-01 | 31,432 | 765 | 33 | 484 | 100 % | 100 % | 29.9 % | 1.3 % |
| 2020-02-01 | 23,367 | 437 | 31 | 232 | 100 % | 100 % | 34.9 % | 1.8 % |
| 2020-03-15 | 29,996 | 954 | 35 | 486 | 100 % | 100 % | 38.8 % | 1.8 % |
| 2020-07-01 | 464,452 | 2,051 | 39 | 711 | 100 % | 100 % | 89.6 % | 72.5 % |
| 2022-01-01 | 37,774 | 1,668 | 38 | 253 | 100 % | 99.8 % | 48.4 % | 7.5 % |
| 2025-06-01 | 99,448 | 5,260 | 44 | 1,331 | 100 % | 100 % | 53.1 % | 5.7 % |

- **Allocation structure:** the top bits follow the IANA global-unicast map
  (2000::/3, split into RIR /12s). Values run from `0x2001…` to `0x2c0f…`
  (AFRINIC). The densest /16s are RIR blocks such as `2a05`, `2a06`, `2a10`
  (RIPE), `2804` (LACNIC), `2405`/`2406` (APNIC) and `2600` (ARIN).
- **Alignment:** a `/L` prefix has at least `64−L` trailing zero bits.
  - Prefix lengths in the probes: /48 is 64–91 %, then /32, /44, /40, /36 and
    /29 (LIR allocations). /64 is rare and longer than /64 almost never occurs.
  - The low 16 bits are therefore almost always zero, and the low 32 bits are
    usually zero too. The verifier requires at least 90 % of values to have 16
    or more trailing zero bits.
- **Locality:** consecutive values share a /32 6–23 times more often than a
  random shuffle of the same values would. The exception is 2020-07-01,
  dominated by a /48 re-announcement burst. The cause is that peers announce
  runs of neighbouring blocks together.
- **Repetition is real behaviour.** One prefix is announced over and over
  (path hunting and churn), and many peers relay the same route, so only about
  2–5 % of the values in a file are distinct. Modal share is 0.7–4.1 %. The
  2020-07-01 file holds 464 k values: 422 k /48 announcements from a
  re-advertisement burst. That is still the same quantity, collector and slot,
  so it is a natural record and is kept.
- **Compressibility** (probes): zlib-9 5.6–6.5×, xz 8.7–10.6×, and 24.6× /
  34.3× on the 2020-07-01 burst file. The material is highly repetitive and
  aligned.

## Novelty, neighbours and risks

- This is the first IPv6 prefix-address family at any width, and the first
  network-address family at 64 bits (see the candidate card: there are 0
  same-type families). `novelty.py` crashes with "Invalid IPv6 URL" on a
  malformed URL in another recipe, not on this source. The scout ran it
  through a wrapper and found no route-views.chicago use anywhere.
- These accepted `routeviews_*` recipes use other collectors and other
  quantities:
  - route-views.eqix IPv4 NLRI prefix address (u32): the closest relative,
    but at another width;
  - route-views6 IPv6 RIB prefix **length** (u8);
  - amsix update arrival time (u64);
  - linx originated time (u32);
  - sydney community value (u32);
  - route-views2 AS-path length (u8).

  No source file is shared with any of them.
- **Strict v2 risk:** u64 memory-address families (for example Google
  workload-trace data addresses) share constant high bytes, aligned low bits
  and repeats. These IPv6 values differ: at least 16 trailing zero bits, a
  `0x2xxx` top nibble, and 2–5 % distinct values. No fdist has been measured
  yet. The build-phase gate reports it.
- **Identifier argument:** a judge could call addresses identifiers. The
  counter-evidence is the allocation, alignment and locality structure above,
  plus the accepted u32 IPv4 prefix-address precedent.
- **Caveat:** this is the seventh recipe from the RouteViews archive. What is
  new is the quantity (IPv6 address-space position) and the width.

## Files

- `discover.sh` documents how the slot list, sizes and ETags were resolved:
  one HEAD per slot, 2026-12-24. With `LISTING=1`, a missing slot's monthly
  UPDATES listing is consulted. The script is not part of the build path.
- `download.sh`:
  - checks both license pages;
  - HEADs each missing file and fails on ETag or size drift;
  - resumes with `curl -C -` (stall-bounded, no `--max-time`);
  - checks the size and runs `bzip2 -t`;
  - runs `rv6.py check`, which checks the bz2 magic, runs a **full decode**
    with every threshold above, requires at least 1,000 values and checks that
    the first MRT timestamp falls inside the slot;
  - writes `SHA256SUMS` and fails on a mismatch against a pinned sha256. All
    168 sha256 values are pinned: 6 from author-phase probe downloads (they
    matched), 162 from `SHA256SUMS` of the full download on 2026-12-24.
- `build.sh` runs the synthetic self-test, then the build decoder (`bz2.open`
  + `struct`), in parallel and resumable per sample. It writes:
  - `samples/<id>/<id>/updates_YYYYMMDD_0000.u64`;
  - per-sample stats under `filtered/<id>/stats/`;
  - `index/<id>/samples.jsonl`. Min/max and all statistics are computed from
    the stored `uint64` bytes. The build log prints per-sample counters
    (long-prefix drops, malformed records, undecodable blocks, truncated tail)
    and their totals.
- `verify.sh` re-derives every sample with a second, independently written
  decoder (chunked multi-stream `BZ2Decompressor`, explicit reassembly of
  records split across chunks, `int.from_bytes`) and requires byte identity.
  It then checks:
  - the index fields, the stored-byte statistics and every decoder counter;
  - non-degeneracy: at least 1,000 values, at least 100 distinct, modal share
    at most 50 %, at least 20 /16s;
  - at least 98 % of values in 2000::/3 and at least 90 % with 16 or more
    trailing zero bits;
  - that the global range spans the RIR space;
  - the schedule, the manifest totals and the 1 GB cap.
- `scripts/rv6.py selftest` checks a synthetic MRT stream against the
  expected words, using both decoders at three chunk sizes and with single- and
  two-stream bz2. The stream covers:
  - types 16 and 17; subtypes 1, 4, 9, plus LOCAL 7 and STATE_CHANGE 0/5;
  - AFI 1/2 sessions;
  - extended-length and short attributes;
  - next hops of 16 and 32 bytes;
  - MP_REACH for AFI 1 / SAFI 1 and AFI 2 / SAFI 2 (ignored), MP_UNREACH,
    classic NLRI and withdrawn routes (ignored);
  - a labelled ADD-PATH peer and a mislabelled one (including `::/0`-looking
    path IDs);
  - prefix lengths 0–64 with hand-checked vectors (e.g. `/48 2605:9cc0:c0c` →
    `0x26059cc00c0c0000`), and /65, /96, /112, /128 drops;
  - injected host bits, three malformed records, a truncated final record, and
    records that span chunks.

  It also confirms that both decoders reject: a truncated bz2 stream,
  malformed records above 0.1 %, a peer mixing encodings above 1 % of blocks,
  more than 1 % of prefixes longer than /64, and fewer than 1,000 values.

## Realized output

Build of 2026-12-24 (verify: both decoders byte-identical, all counters equal):

- 168 samples, 17,889,132 `uint64` values, 143,113,056 bytes, from a
  319,468,463-byte download (all 168 sha256 pinned).
- Values per sample: 23,367 (2020-02-01, 187 KB) to 545,312; median 88,956.
  The five smallest samples are all 2020 files with 23k–32k values.
- Distinct values per sample: 437–54,021. Modal share 0.4–31.8 %; the four
  samples above 20 % are a single prefix flapping across many peers in that
  15-minute window. This is real routing behaviour and is kept.
- Long prefixes (> /64) dropped: 401 in total, at most 104 in one file
  (2025-03-15, 0.08 % of its prefixes). There are no non-zero host bits, no
  malformed records, no truncated tails, no undecodable blocks and no
  ADD-PATH-encoded keys (every record is BGP4MP_ET subtype 4).
- Global unicast (2000::/3) share is ≥ 99.993 % in every sample. The only
  exception is 8 values in 2024-02-01 and 2024-03-15: a leaked ULA
  announcement `fd57:a302:9620:400::/56` (`0xfd57a30296200400`), the global
  maximum. It is stored verbatim like any other announced prefix.
- The global minimum is `0x20000b7000250000`.
- Strict v2 (`tools/autocollect/strict_v2.py gate`): verdict OK, no clone.
  The nearest family is `binance_spot_aggtrades_btc_eth_2024_w01:quantity`
  at fdist 0.253 (d_bf 0.48, c_top3 0.63). best_bf is 8.72 against a
  production geomean of 8.36 (gap −6.75 %). No u64 memory-address family is
  among the nearest neighbours.
