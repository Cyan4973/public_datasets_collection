# RouteViews route-views.eqix announced IPv4 prefix addresses (uint32)

This dataset holds the **network address of every IPv4 prefix announced** in
the classic NLRI field of the BGP UPDATE messages that the University of
Oregon RouteViews **route-views.eqix** collector (Equinix Ashburn IXP) logged
from its eBGP peers. A prefix `a.b.c.d/L` is stored as the integer
`a·2^24 + b·2^16 + c·2^8 + d`, which is the start of the announced address
block. Values are little-endian `uint32` in MRT record order, then NLRI order,
with one sample per 15-minute MRT UPDATES file.

- **Source format / field:** MRT BGP4MP (`source_format`), BGP UPDATE NLRI
  (`source_field`).
- **Collector:** route-views.eqix only. No other RouteViews collector is mixed
  in, and no accepted recipe uses route-views.eqix.
- **Slots:** the fixed 00:00 UTC file (`updates.YYYYMMDD.0000.bz2`, covering
  00:00:00–00:14:59) on the **1st and 15th** of every month, 2020-01 to 2026-12.
  That is 168 slots, of which **162** are collected. Six are skipped:
  - `updates.20260201.0000.bz2` returns HTTP 404. The 2026.02 listing starts at
    `updates.20260204.0227.bz2`, which points to a collector outage.
  - `20220301`, `20241201`, `20241215`, `20250101` and `20250115` exist but are
    14-byte bzip2 files that decompress to nothing. The neighbouring
    00:15–00:45 files of those days are also 14 bytes, so the collector logged
    nothing.

  The skipped slots are listed in `manifest.toml [schedule].skipped_slots`.
  No other hour, day or collector replaces them, because a fixed slot keeps the
  samples homogeneous. `verify.sh` checks the schedule.
- **License:** CC BY 4.0. www.routeviews.org/routeviews/ and
  www.routeviews.org/routeviews/licenses/ (both fetched 2026-12-24) state:
  "Use of the data created and owned by RouteViews ("RouteViews Data") is
  licensed under a Creative Commons Attribution 4.0 International License
  (CC BY 4.0)."
  - Cite DOI 10.7264/1y7v-2d90.
  - Commercial derivative works must carry the attribution line on the
    licenses page.
  - `download.sh` re-checks both pages on every run.

## Quantity and conversion

Decoding uses MRT (RFC 6396) and BGP-4 (RFC 4271, section 4.3):

1. Stream-decompress the `.bz2`. Multi-stream input is handled.
2. Read each 12-byte MRT header `>IHHI`: timestamp_s, type, subtype, length.
   Only types 16 (BGP4MP) and 17 (BGP4MP_ET) are decoded. A type-17 body opens
   with a 4-byte microsecond field, which is skipped.
3. Walk only subtypes 1 (MESSAGE, 2-byte AS) and 4 (MESSAGE_AS4, 4-byte AS).
   Skip the peer AS, local AS and ifindex, then read the AFI: AFI 1 means
   4-byte peer and local IPs, AFI 2 means 16-byte IPs, and any other AFI is
   fatal.
   - STATE_CHANGE records (0/5) and other subtypes are counted and skipped.
   - Subtypes 6/7 (collector-local) and **8–11 (ADD-PATH)** are **fatal**: an
     ADD-PATH NLRI puts a 4-byte path ID in front of each prefix, so those
     records would need a different decode.
4. Check the BGP marker and that the BGP length equals the bytes left in the
   MRT record. Only UPDATE messages (BGP type 2) are walked.
5. In each UPDATE, skip the withdrawn routes (2-byte length plus bytes) and
   then the **whole** path-attribute block (2-byte length plus bytes), which
   includes MP_REACH/MP_UNREACH, i.e. IPv6 and other AFIs. The bytes left up
   to the end of the message are the classic IPv4 NLRI.
6. **Per-peer NLRI encoding (ADD-PATH mislabelled as subtype 4).** The first
   download run failed on `updates.20220115.0000` with `NLRI prefix length 111`.
   The cause is peer AS57695 (206.126.236.214): every one of its 19,933
   non-empty NLRI blocks in that file is ADD-PATH encoded (RFC 7911, a 4-byte
   path ID before each prefix), yet the collector logged them as plain
   MESSAGE_AS4 (subtype 4) rather than 8–11. Of those blocks, 18,468 are invalid
   as classic NLRI. The other 1,465 parse as classic only by misreading the
   path ID as runs of 0.0.0.0/0 entries. The 49 earlier files have no such
   blocks and no /0 prefix at all. The encoding is therefore decided per file
   and per peer (peer AS, peer IP), over all of that peer's non-empty NLRI
   blocks in the file:
   - `C` means every block is a valid classic encoding.
   - `A` means every block is a valid ADD-PATH encoding.
   - `Z` means some classic parse contains a /0.
   - The peer is **classic** if `C` and not (`Z` and `A`), otherwise
     **ADD-PATH** if `A`, otherwise **fatal**. A peer that mixes the two
     encodings is fatal.

   For ADD-PATH peers the path ID is dropped and only the prefix is decoded,
   so the stored quantity is the same. The index counts these peers and their
   prefixes (`addpath_encoded_peers`, `addpath_encoded_prefixes`, plus
   `nlri_peers`), and both decoders must agree on the counts. The self-test
   covers an interleaved mislabelled ADD-PATH peer (including id-0 /0 blocks
   that also parse as classic), a peer that mixes encodings (fatal), and an
   ADD-PATH prefix length of 40 (fatal).
7. For each NLRI entry, read the length byte `L` and then `ceil(L/8)` octets.
   - `L > 32` and any entry that overruns the message are fatal, under the
     peer's chosen encoding.
   - Right-pad the octets with zero bytes to 4 and unpack as `>I`.
   - Store the value as little-endian `uint32`. No masking, sorting or
     deduplication is applied.

One primary series is emitted. Withdrawn prefixes, IPv6/MP_REACH prefixes and
the prefix length are **not** emitted as series. The prefix length is visible
as trailing zero bits, and its histogram is kept in the index for reference
only.

Repeated announcements of the same prefix are kept. Each one is a separate
routing message, and these repeats are part of the material. Prefixes whose
transmitted bits past `L` are non-zero are stored verbatim and counted
(`nonzero_host_bit_prefixes`). The full build has none.

## Why these are numbers, not opaque IDs

These values are positions in the 32-bit address space. Evidence from four
probe files. The full-build statistics are in the index and summarized
under "Realized output" below:

| File | values | distinct | /8 blocks | zero low byte | bogon /8 share | adjacent same /16 | shuffled same /16 | adjacent same /8 | shuffled same /8 |
|---|---|---|---|---|---|---|---|---|---|
| 2020-01-01 | 406,603 | 47,494 | 196 | 100 % | 0 | 43.9 % | 0.12 % | 58.0 % | 1.7 % |
| 2022-02-15 | 3,641,383 | 140,441 | 205 | 99.92 % | 0 | 62.5 % | 0.03 % | 72.2 % | 1.4 % |
| 2024-06-01 | 284,516 | 35,060 | 188 | 99.995 % | 0 | 34.8 % | 0.32 % | 43.0 % | 2.2 % |
| 2026-12-01 | 543,068 | 88,513 | 203 | 99.999 % | 0 | 31.6 % | 0.96 % | 42.2 % | 2.7 % |

- **Alignment:** a `/L` prefix has at least `32−L` trailing zero bits. The
  length mix is /24 about 59–73 %, then /22, /23, /21 and /20 down to /8. So
  almost every value has a zero low byte, and many have 10 or more trailing
  zero bits.
- **Allocation structure:** the high byte follows the IANA/RIR /8 map.
  - The densest /8s are RIR-delegated blocks that were split finely late in
    IPv4 depletion: 45, 103, 185, 102, 104, 5.
  - 0, 10, 127 and 224–255 never appear: values run from about 16.8 M
    (1.0.0.0) to 3,758,093,824 (223.255.255.0).
  - `verify.sh` fails if more than 1 % of a file's values fall in bogon /8s,
    if fewer than 50 /8s are covered, or if the global range does not span
    the unicast space.
- **Locality:** consecutive values share a /16 far more often than a random
  shuffle of the same values would: 30–60 times in the probes, and over the
  full build a median of 68 times, ranging from 5.7 to 2,400 times per file. The shuffled expectation is
  computed exactly as Σp², not sampled. This happens because operators
  announce runs of neighbouring blocks together, and table transfers walk the
  table in address order. Numeric closeness therefore means address-space
  adjacency, as with the accepted ISIS detector-pixel address family.
- All four bytes are used. Compression on the probes: zlib-9 1.9–2.4×,
  xz 3.5–3.6×.

## Character of the data and scope

- Every file is MRT type 17 subtype 4, with no STATE_CHANGE records and no
  ADD-PATH subtypes. One file has an ADD-PATH-encoded peer logged as subtype 4
  (step 6).
- Volume per file depends on routing churn. Most bz2 files are 1–6 MB, giving
  0.06–0.77 M prefixes per file.
  - `updates.20220215.0000.bz2` (20.4 MB) holds 3.64 M prefixes: table
    transfers after peer session resets. It is the same quantity from the same
    collector and slot, so it is kept, not trimmed. That is a natural record.
- **Realized output (build of 2026-12-24):** 162 samples, 38,354,452 values,
  153,417,808 bytes, from a 478,421,605-byte download. The pre-build estimate of
  70–90 M values was too high.
  - Per sample: 56,876 to 3,641,383 values (median 192,318), and 2,691 to
    639,421 distinct values.
  - Across the build, 141–218 /8 blocks are covered per file (median 197). No
    value falls in a bogon /8. 99.73–100 % of values have a zero low byte. No
    prefix has non-zero bits past `L`. No classic NLRI arrived on an IPv6
    session.
  - Prefix-length mix over all values: /24 63.1 %, /22 11.5 %, /23 10.6 %,
    /20 4.9 %, /21 4.7 %, /19 2.1 %, /18 1.1 %, and /16 or shorter about 1.5 %.
  - Every record in every file is MRT type 17 subtype 4 (25,863,410 records).
  - ADD-PATH-encoded peers occur only in `updates.20220115.0000` (1 peer,
    69,187 prefixes).
  - The largest modal share is 13.2 % (`updates.20200601.0000`, a single
    prefix announced over and over). The fill warning (one value at 80 % or
    more) does not trigger for any file.
  - All 162 sha256 values are pinned: 4 from the probe downloads, and 158 from
    the full download's `SHA256SUMS`, which matched the 4 probe pins.

## Novelty and neighbours

- `novelty.py --terms nlri eqix "prefix address" "announced prefix"` returns
  0 matches in recipes, the registry and the downstream corpus. The only hit
  is this candidate's own ledger row.
- The five accepted `routeviews_*` recipes use other collectors (route-views2,
  route-views6, linx, amsix and sydney) and other quantities: AS-path length
  (u8), IPv6 prefix length (u8), route originated time (u32), message receive
  time (u64) and community words (u32). No source file is shared with them.
- **Caveat:** this is the sixth recipe from the RouteViews archive. What is
  new is the quantity, an IPv4 address-space position. A judge may still see
  prefix addresses as identifier-like. The evidence for genuine magnitude and
  ordering meaning is the alignment, allocation and locality data above.

## Files

- `discover.sh` documents how the slot list, sizes and ETags were resolved
  (one HEAD per slot, 2026-12-24). It is not part of the build path.
- `download.sh`:
  - checks both license pages;
  - HEADs each file and fails on ETag or size drift;
  - resumes with `curl -C -` (stall-bounded, no `--max-time`);
  - checks the size and runs `bzip2 -t`;
  - runs a **full decode** with `rv_nlri.py check`, which enforces every fatal
    rule above, requires at least 1,000 prefixes and checks that the first MRT
    timestamp falls inside the slot;
  - writes `SHA256SUMS` and fails on a mismatch against any pinned sha256.
- `build.sh` runs the synthetic self-test, then the build decoder (`bz2.open`
  + `struct`), in parallel and resumable per sample. It writes:
  - `samples/<id>/<id>/updates_YYYYMMDD_0000.u32`;
  - per-sample stats under `filtered/<id>/stats/`;
  - `index/<id>/samples.jsonl`. Index min/max and all statistics are computed
    from the stored `uint32` bytes.
- `verify.sh` re-derives every sample with a second, independently written
  decoder (chunked multi-stream `BZ2Decompressor`, explicit reassembly of
  records split across chunks, `int.from_bytes`) and requires byte identity.
  It then checks:
  - the index fields, the stored-byte statistics and the decoder counters;
  - non-degeneracy: at least 1,000 values, at least 100 distinct, modal share
    at most 50 %;
  - the address-space sanity checks above;
  - the schedule, the manifest totals and the 1 GB cap.
- `scripts/rv_nlri.py selftest` checks a synthetic MRT stream against the
  expected words, using both decoders at three chunk sizes and with single- and
  two-stream bz2. The stream covers:
  - types 16 and 17; subtypes 1 and 4; STATE_CHANGE 0 and 5;
  - AFI 1 and 2;
  - NLRI lengths 0–32, including hand-checked vectors such as `/12 172.16` →
    `0xAC100000`;
  - withdrawn routes, MP_REACH/MP_UNREACH, KEEPALIVEs and foreign MRT types;
  - injected non-zero host bits;
  - records that span chunks.

  It also confirms that both decoders reject: a truncated bz2 stream or
  record, `L = 33`, NLRI, attribute and withdrawn-route overruns, a BGP/MRT
  length mismatch, AFI 7, subtypes 6–11, and a corrupt marker.
