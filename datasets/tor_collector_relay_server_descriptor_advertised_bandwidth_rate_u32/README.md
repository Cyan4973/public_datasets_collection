# Tor CollecTor relay server descriptors: advertised bandwidth rate (uint32)

The **advertised sustained bandwidth rate** (`bandwidth-avg`, bytes/s) of every
public Tor relay server descriptor in the Tor Project's CollecTor archive (CC0
data). There is one primary uint32 series, `advertised_bandwidth_rate_u32`, with
one sample per July monthly archive for 21 years (2006-07 .. 2026-07).

```
@type server-descriptor 1.0
router <nickname> <address> 9001 0 0
platform Tor 0.1.2.19 on Darwin i386
published 2008-07-23 23:33:58
uptime 976
bandwidth 3145728 6291456 52361      <- avg (kept), burst, observed
```

The dir-spec defines the line as `bandwidth bandwidth-avg bandwidth-burst
bandwidth-observed`, appearing exactly once, in decimal bytes per second.
"bandwidth-avg is the volume that the OR is willing to sustain over long
periods" (https://spec.torproject.org/dir-spec/server-descriptor-format.html).
tor publishes min(BandwidthRate, RelayBandwidthRate, MaxAdvertisedBandwidth),
clamped to INT32_MAX. So it is an operator-configured capacity commitment that
clients and authorities consume numerically. It takes values on a
low-cardinality lattice of round settings. In the author-phase probes these were
3145728 and 5242880 (the old defaults), 1073741824 (the 1 GiB default of later
versions), and 20480, 51200, 102400, 1024000, 10485760, 65536000, and so on,
with 128–286 distinct values per 4 MB prefix.

Only `avg` is emitted:

- `burst` is a near-duplicate sibling of `avg`, usually equal to it or to a
  fixed multiple of it.
- `observed` is measured throughput, which is the regime of the rejected
  `tor_sbws_relay_measured_bandwidth_u32` family (a Strict v2 clone of a CMS
  photon energy column).
- `uptime` (seconds) is left out to keep the recipe single-regime. It is a
  heavy-tailed, random-order u32 and is likely to be flagged as a clone.

## Source and license

- Archive listing:
  <https://collector.torproject.org/archive/relay-descriptors/server-descriptors/>
  (252 monthly `server-descriptors-YYYY-MM.tar.xz`, 2005-12 .. 2026-12).
- Sizes and sha256 come from <https://collector.torproject.org/index/index.json.xz>
  (index_created 2026-12-22 05:37). They are pinned in `scripts/months.tsv`, with
  the base64 sha256 converted to hex.
- License: the Tor Metrics footer on <https://metrics.torproject.org/about.html>
  (fetched 2026-12-21) reads: *"Data on this site is freely available under a
  CC0 no copyright declaration: To the extent possible under law, the Tor
  Project has waived all copyright and related or neighboring rights in the
  data."* The HTML splits the sentence across tags, so `download.sh` checks it
  on tag-stripped text.
- Privacy: descriptors are public relay operational documents. Only the
  `bandwidth-avg` integer is written. Nicknames, addresses, fingerprints, keys,
  platform strings and contact lines are never emitted. Bridge descriptors are
  not used.

## Sample framing and order

One sample is one CollecTor monthly archive. That archive is the publisher's own
distribution unit, and the sample is a population snapshot of a single
descriptor field over everything relays published that month. The accepted
`tor_collector_relay_extrainfo_byte_history_u64` uses the same monthly-archive
framing for extra-info descriptors, which are a different descriptor type in
different archive files.

Values are written in the archive's **stored tar-member order**, without sorting
or de-duplication. That order comes from CollecTor's packing. It is neither
chronological nor relay-grouped: older archives start with digest-named
directories, and 2026-07 has no directory entries and its digests appear in no
sorted order. Each relay republishes a descriptor roughly every 18 h, or when
its configuration changes, so a relay's value recurs many times per month in
scattered positions. That redundancy is genuine archive content.

## Scope (pinned)

There are 21 archives, one per July from 2006 to 2026, totalling
4,451,310,960 bytes of xz. That is every July archive CollecTor lists (the series
starts in 2005-12), and it stays under the 5 GB download cap. Recent archives
are large (2026-07 alone is 558 MB), so adding a second month per year would not
fit. The screened card proposed 2008–2026. 2006-07 and 2007-07 add only
96 MB, and a probe showed they use the same `@type server-descriptor 1.0` and
`bandwidth A B C` format (0.1.x relays), so they are included.

The extraction ratio is poor, about 200:1 (xz text to u32). Descriptors are
whole text documents, ~2–4 KB each, and no leaner public source carries
per-descriptor values.

Realized build (2026-12-21): 21 samples, 8,554,441 values, 34,217,764 bytes
of uint32. All 21 archives had zero skipped members: every tar member passed
the acceptance rule. Per month:

| month | values | distinct | top value | top share | min | max |
|---|---:|---:|---:|---:|---:|---:|
| 2006-07 | 69,248 | 173 | 3145728 | 0.275 | 2048 | 1023998976 |
| 2007-07 | 95,878 | 204 | 3145728 | 0.308 | 2048 | 2097152000 |
| 2008-07 | 151,226 | 232 | 3145728 | 0.260 | 8192 | 2147482624 |
| 2009-07 | 201,718 | 272 | 5242880 | 0.355 | 10000 | 1073741824 |
| 2010-07 | 229,654 | 231 | 5242880 | 0.377 | 10240 | 1073741824 |
| 2011-07 | 285,913 | 294 | 5242880 | 0.372 | 10240 | 1024000000 |
| 2012-07 | 276,163 | 390 | 5242880 | 0.330 | 10240 | 1073741824 |
| 2013-07 | 409,013 | 541 | 5242880 | 0.349 | 10240 | 2147482624 |
| 2014-07 | 662,146 | 575 | 5242880 | 0.208 | 10240 | 1073741824 |
| 2015-07 | 546,522 | 520 | 1073741824 | 0.227 | 10240 | 1073741824 |
| 2016-07 | 621,705 | 5644 | 1073741824 | 0.286 | 10240 | 1650065408 |
| 2017-07 | 552,694 | 10966 | 1073741824 | 0.325 | 20480 | 2147483647 |
| 2018-07 | 531,939 | 515 | 1073741824 | 0.395 | 1 | 2147483647 |
| 2019-07 | 427,834 | 491 | 1073741824 | 0.289 | 1 | 2147483647 |
| 2020-07 | 407,901 | 520 | 1073741824 | 0.540 | 1 | 2147483647 |
| 2021-07 | 475,662 | 501 | 1073741824 | 0.587 | 38400 | 2147483647 |
| 2022-07 | 581,888 | 606 | 1073741824 | 0.504 | 38400 | 2147483647 |
| 2023-07 | 482,778 | 481 | 1073741824 | 0.484 | 38912 | 2147483647 |
| 2024-07 | 472,271 | 551 | 1073741824 | 0.497 | 38400 | 1342177280 |
| 2025-07 | 463,587 | 440 | 1073741824 | 0.593 | 38400 | 2147483647 |
| 2026-07 | 608,701 | 719 | 1073741824 | 0.614 | 38400 | 1342177280 |

The most common value never fills 80% of a sample: the highest share is 61.4%,
in 2026-07, where 1073741824 (1 GiB/s, tor's default since 0.2.x) dominates.
Some 2017–2025 descriptors carry exactly 2147483647 (INT32_MAX clamp, up to
617 per month). A few 2018–2020 descriptors publish avg = 1. Both are genuine
published values and are kept.

## Acceptance rule and checks

A tar member is accepted only if:

- its first line is `@type server-descriptor 1.x`;
- it has exactly one `router ` line;
- it has exactly one line starting with `bandwidth ` (with the space, so
  `bandwidth-weights` never matches);
- that line has three ASCII-decimal tokens;
- `avg ≤ 2^31-1`.

Every other member is counted per reason in `filtered/<id>/build_stats.jsonl`.
More than 1% skipped members in a month is fatal. On 8 real 4 MB archive
prefixes (2006–2026, 59,575 descriptors) both decoders accepted every member.

Build and verify fail when any of these holds:

- fewer than 20,000 accepted descriptors in a month;
- fewer than 50 distinct values;
- the top value fills 80% or more;
- max outside [1e6, 2^31-1];
- a constant sample.

The top-value share is reported per sample, since the 1 GiB default dominates
recent years: 62% in the 2026-07 prefix.

## Early breadth check (author phase)

I ran `zlsim.py gate` (Strict v2) on 8 prefix-derived samples (2006, 2008, 2010,
2013, 2016, 2020, 2023, 2026; 59,575 values). It returned **OK**:

- not redundant, no fill warning;
- best_bf 6.44 (top op `divide_by_gcd`), production gap −9.0%;
- nearest family fdist 0.28 (thingi10k STL vertex z f32, d_bf 2.27), then the
  DEA water-observation frequency (0.29) and CMS Electron_vidNestedWPBitmap
  (0.32);
- no Tor family among the neighbours.

## Scripts

- `download.sh`: uses curl, resumable (`-C -`, `--speed-limit/--speed-time`, no
  `--max-time` on archives). It checks the exact size, the pinned sha256, that
  the first regular member is a server descriptor of the right month, and the
  CC0 wording.
- `build.sh` runs `scripts/tor_bandwidth.py selftest` and then `build`, a
  tarfile `r|xz` + regex decoder.
- `verify.sh` runs `scripts/tor_bandwidth.py verify`, an independent decoder
  (incremental `lzma`, a hand-written tar header walker, plain line splitting).
  It re-hashes the archives, compares sample bytes exactly, recomputes the index
  statistics from the stored u32, and checks the degeneracy rules, the 21-month
  scope and the manifest totals.
