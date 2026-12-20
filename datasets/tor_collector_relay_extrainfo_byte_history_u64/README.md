# Tor CollecTor relay extra-info daily byte histories (uint64)

Per-relay **daily written-byte totals** self-reported by every public Tor relay
in its extra-info descriptors, from the Tor Project's CollecTor archive
(CC0 data). Three primary uint64 series, one sample per series per calendar
month, 17 months (every 4th month, 2021-06 .. 2026-10):

| series | descriptor line | what it counts |
|---|---|---|
| `write_history_bytes_u64` | `write-history` | all bytes the relay wrote per 86400 s interval |
| `dirreq_write_history_bytes_u64` | `dirreq-write-history` | bytes written answering directory requests |
| `ipv6_write_history_bytes_u64` | `ipv6-write-history` | bytes written over IPv6 (relays that report it) |

`read-history` (and the dirreq/ipv6 read lines) are deliberately excluded: for
relays that forward traffic, read ≈ write, so it would be a near-clone sibling.
Bridge descriptors are not used (a different population with sanitized data).

## Source and license

- Archive listing: <https://collector.torproject.org/archive/relay-descriptors/extra-infos/>
  (monthly `extra-infos-YYYY-MM.tar.xz`, 2019-07 to the present, 170–480 MB each).
- Sizes and sha256 come from the CollecTor index
  <https://collector.torproject.org/index/index.json.xz> (index_created
  2026-12-20 01:37). They are pinned in `scripts/months.tsv`, with the base64
  sha256 converted to hex.
- License: Tor Metrics footer on <https://metrics.torproject.org/about.html> and
  on the CollecTor page <https://metrics.torproject.org/collector.html>, which
  links these archives: *"Data on this site is freely available under a CC0 no
  copyright declaration: To the extent possible under law, the Tor Project has
  waived all copyright and related or neighboring rights in the data."*
  `download.sh` re-checks that wording.
- Privacy: descriptors are public relay operational documents. Fingerprints are
  used only as internal sort and de-dup keys and are never written. Nicknames,
  addresses, contact info and geoip statistics are not read.

## Descriptor format and conversion

```
extra-info <nickname> <FINGERPRINT>
published 2026-10-01 00:26:15
write-history 2026-09-30 01:30:41 (86400 s) 69229209600,78589440000,85436467200,68583714816,44960572416
dirreq-write-history 2026-09-30 01:30:41 (86400 s) 445132800,475631616,485913600,371174400,188178432
```

Value *i* of *n* on a line ending at *T* covers the interval ending at
`T - (n-1-i)*86400`. Each relay publishes a new descriptor every few hours
to about 18 h, and each one repeats the last ~5 days. So the build:

1. streams the archive with `tarfile` mode `r|xz` and never extracts to disk;
2. keeps only `(86400 s)` lines. 2021-05 and later archives contain nothing
   else per probing, and the build fails if a month drops below 95%. 2020-01
   still had ~8% 900 s or 14400 s lines, which is why the range starts in 2021;
3. de-duplicates on (fingerprint, interval end). On a conflict, the value from
   the latest `published` descriptor wins, and an exact tie keeps the larger
   value. Conflicts are real: about 11% of repeated slots differ slightly, and
   the later descriptor usually reports a marginally smaller value. Counts per
   month are in `filtered/<id>/build_stats.jsonl`;
4. keeps only intervals that **end inside the archive's calendar month**, so
   monthly samples never overlap. Intervals ending in the last hours of a month
   are mostly published in the next month's archive, so each sample's final day
   is slightly under-covered;
5. sorts by (fingerprint, interval end) and packs the values as little-endian
   uint64. That gives relay-major order, chronological within each relay.

Values are tor's native integers. ~99.99% are multiples of 1024 (tor rounds
history totals). A few values per month are not: they are multiples of
86400, apparently from rate-limited relays. They are kept as published, so
the check is "≥ 99% multiples of 1024" rather than "all". Zero-traffic intervals
are genuine and kept (≈0.3% of write values, a few % to ~15% of dirreq values).
Missing intervals are absent, never imputed.

## Scope (pinned)

17 archives, 4,443,480,024 bytes:
2021-06, 2021-10, 2022-02, 2022-06, 2022-10, 2023-02, 2023-06, 2023-10, 2024-02,
2024-06, 2024-10, 2025-02, 2025-06, 2025-10, 2026-02, 2026-06, 2026-10.
The months follow a fixed cadence, sized to stay under the driver's 5 GB
download cap.

Realized build (2026-12-19): 51 samples, 10,030,887 values, 80,247,096 bytes.

| series | samples | values | bytes |
|---|---|---|---|
| `write_history_bytes_u64` | 17 | 4,297,923 | 34,383,384 |
| `dirreq_write_history_bytes_u64` | 17 | 3,775,261 | 30,202,088 |
| `ipv6_write_history_bytes_u64` | 17 | 1,957,703 | 15,661,624 |

All months were 100% `(86400 s)` lines. Across all months, 76.4M repeated slot
values were de-duplicated and 9.4M of them (12%) conflicted with an earlier
descriptor; the latest-published rule resolved those. Oddity: in 2026-10 at least one
relay reports a dirreq-write value (max 1.47e13) larger than the month's write
maximum (1.21e13). Values are kept as published.

## Early breadth check (author phase)

A Strict v2 `zlsim.py gate` run on prefix-derived samples (4 months, ~5 MB)
returned **STRONG** with no sibling clones and no fill warnings:

- write: nearest fdist 0.47, gap −0.2%
- dirreq: nearest fdist 0.58 (SEC 13F values), gap −5.6%
- ipv6: nearest fdist 0.41 (Backblaze LBA written), gap −6.9%

`cesnet_ts24_institution_traffic_bytes_u64` was not among the nearest
neighbours.

On the full build (51 samples), `zlsim.py gate` again returned **STRONG**: no
redundant series, no sibling clones, no fill warnings and no interleave warnings.

- write: best_bf 2.35, gap −2.1%, nearest fdist 0.54 (MESSENGER MLA ground radius)
- dirreq: best_bf 3.18, gap −11.4%, nearest fdist 0.45 (SEC 13F holding value, d_bf 0.12)
- ipv6: best_bf 2.50, gap −0.2%, nearest fdist 0.44 (MESSENGER MLA ground radius)

No CESNET family appears among the listed neighbours.

## Scripts

- `download.sh`: curl, resumable (`-C -`, `--speed-limit/--speed-time`, no
  `--max-time`). Checks exact size, pinned sha256, an xz/ustar first member that
  is an `@type extra-info 1.0` descriptor of the right month, and the CC0
  wording.
- `build.sh` → `scripts/tor_history.py build`: tarfile + regex decoder.
- `verify.sh` → `scripts/tor_history.py verify`: an independent decoder
  (incremental `lzma` plus a hand-written tar header walker and plain line
  splitting). It re-hashes the archives, compares sample bytes exactly,
  recomputes index statistics, and checks degeneracy (≥ 1,000 values and
  distinct values, top value < 80%, ≥ 99% multiples of 1024, max in [1e10, 2^63),
  median ≥ 1e6), scope (17 × 3) and manifest totals.
