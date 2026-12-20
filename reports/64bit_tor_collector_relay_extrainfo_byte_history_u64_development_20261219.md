# Tor CollecTor relay extra-info daily byte histories uint64 development

## Outcome

Accepted `tor_collector_relay_extrainfo_byte_history_u64` from the Tor Project's CollecTor archive of relay extra-info descriptors.

Every public Tor relay self-reports per-day written-byte totals in its extra-info descriptors. This recipe collects them as native uint64 in three primary series, one per counter:

- `write_history_bytes_u64`: all relayed traffic.
- `dirreq_write_history_bytes_u64`: directory-request traffic.
- `ipv6_write_history_bytes_u64`: traffic over IPv6.

It is a new source and instrument line (tor bwhist / rephist relay accounting) in the network-traffic byte-count modality. The only local 64-bit family of that type is `cesnet_ts24_institution_traffic_bytes_u64`, and Strict v2 does not place it near any of the three series.

## Source and rights

- Source: `https://collector.torproject.org/archive/relay-descriptors/extra-infos/`, monthly `extra-infos-YYYY-MM.tar.xz`.
- Pinned scope: 17 archives on a fixed every-4th-month cadence, 2021-06 to 2026-10. Total 4,443,480,024 B.
- Pins: exact size and the sha256 from `https://collector.torproject.org/index/index.json.xz` (`index_created` 2026-12-20 01:37), stored in `scripts/months.tsv`.
- License: CC0 1.0 for Tor Metrics data. The footer of `https://metrics.torproject.org/collector.html` (the page that links these archives) and of `about.html` reads: "Data on this site is freely available under a CC0 no copyright declaration: To the extent possible under law, the Tor Project has waived all copyright and related or neighboring rights in the data." Graphs are CC BY 3.0 US; no graphs are used.
- Privacy: extra-info descriptors are public relay operational documents with aggregate counters. Relay fingerprints are used only as in-memory sort and de-dup keys. They never appear in samples, the index or `build_stats.jsonl`.

## Shape and conversion

- Each archive is streamed with `tarfile` mode `r|xz` and never extracted.
- Only `(86400 s)` history lines are kept. All 17 months were 100% 86400 s lines with 0 malformed lines.
- Value i of n on a line ending at T is assigned the interval end `T-(n-1-i)*86400`, per dir-spec (oldest first).
- Successive descriptors repeat about 4 of their 5 values, so values are de-duplicated on (fingerprint, interval end), and the latest-published descriptor wins. 76,389,428 repeats were removed; 9,434,157 of them conflicted with an earlier value.
- Only intervals ending inside the archive's calendar month are kept, so samples never overlap. The last day of each month is slightly under-covered.
- Each month's values are sorted by (fingerprint, interval end) and packed as little-endian uint64.
- One sample is one series × one month: a monthly relay × day panel.
- `read-history` is excluded as a near-clone of write-history, and bridge descriptors as a different, sanitized population.

## Accepted output

| series | samples | values | bytes | relays per month |
|---|---|---|---|---|
| `write_history_bytes_u64` | 17 | 4,297,923 | 34,383,384 | 8,087–19,089 |
| `dirreq_write_history_bytes_u64` | 17 | 3,775,261 | 30,202,088 | 7,471–16,163 |
| `ipv6_write_history_bytes_u64` | 17 | 1,957,703 | 15,661,624 | 2,323–6,308 |

- Totals: 51 samples, 10,030,887 values, 80,247,096 B.
- Smallest sample: 59,826 values (ipv6, 2021-06).
- Median sample: 209,512 values.
- Largest sample: 396,124 values (write, 2026-02).

Value ranges:

- **write**: median 4.6e10–3.4e11 B/day, maximum 1.21e13. 61–94% of values exceed 2^32. Zeros are 0.4–0.9% in 16 months and 14.0% in 2026-02.
- **dirreq**: median 2.7e8–2.4e9. Zeros are 2.6–15.9%.
- **ipv6**: median 2.9e10–1.1e11. Zeros are 0.8–1.7%.

Over 99.99% of values are multiples of 1024 (tor's `& ~0x3ff` rounding). The few exceptions (0–47 per sample) are multiples of 86400, which is tor's RelayBandwidthRate × interval cap.

Strict v2 (driver, full build) returned STRONG:

| series | best_bf | gap | nearest family | fdist |
|---|---|---|---|---|
| write | 2.35 | −2.1% | MESSENGER MLA ground radius | 0.54 |
| dirreq | 3.18 | −11.4% | SEC 13F holding value (d_bf 0.12) | 0.45 |
| ipv6 | 2.50 | −0.2% | MESSENGER MLA ground radius | 0.44 |

There were no redundant series, sibling clones, fill warnings or interleave warnings.

## Known characteristics and documentation corrections

**2026-02 Sybil-like relay influx.** The 2026-02 archive is 482 MB, about twice the usual size. It holds 998,488 descriptors and 19,089 write-reporting relays, against about 470k descriptors and 10k relays in other months. About 7,300 low-traffic relays appeared at once, many with serial-style nicknames. Most were first published on 2026-02-04, and they supply 122,536 of the month's 396,124 write values (31%). That raises the write zero share to 14.0% and the share of values below 1e7 to 15%, mostly repeated small multiples of 691200. These are genuine published descriptors, kept as published: the unit and generation process are unchanged, and the top value stays far below the 80% fill limit.

**Corrections to the recipe text.** The README's "≈0.3% of write values" and the manifest's write-series "a fraction of a percent" zero share are understated. The real range is 0.4–0.9%, and 14.0% in 2026-02. Neither the README nor the manifest mentions the influx. The manifest's "~90% of 2026 values exceed 2^32" is true for 2026-06 and 2026-10 (92–94%) but not for 2026-02 (61.5%). The per-sample index records the exact `zero_count` and `values_ge_2p32`.

**State-reload sub-lattice.** A stable 5–20% of nonzero values in every month and series are multiples of 691200 (8 × 86400). A random multiple of 1024 would give 0.15%. This matches tor's bwhist state reload after a restart, which spreads each saved total as a per-second average. It is native tor behaviour and stable across all months, not a regime change.

**dirreq above write.** In 2026-10 a dirreq-write maximum (1.47e13) exceeds the month's write maximum (1.21e13). It is a self-reported outlier and is kept as published.

## Judge checks

- **Gate:** `python3 tools/autocollect/gate.py staging/tor_collector_relay_extrainfo_byte_history_u64` passed with no warnings.
- **verify.sh:** I ran `bash staging/.../verify.sh` myself: exit 0, 8m15s, `verify OK samples=51 bytes=80247096`. It re-hashed all 17 archives against the pinned sha256 and re-derived every sample byte-exactly with the independent lzma, tar-walker and line-split decoder. build.sh and the scripts are local-only, with no network code.
- **Third parser:** my own parser (`/tmp/autocollect/<id>/phase.py`) reproduced 2026-10 exactly: 10,922 relays and 289,836 write values. Interval-phase overlap from relay restarts is 0.07% of values (21 relays), which is negligible.
- **Bytes:** I decoded samples with `struct '<Q'` for 2021-06, 2024-02, 2026-10 and others, checking ranges, digit-count histograms, the 1024 lattice, the 86400 and 691200 divisibility per month, repetition and consecutive-equal runs. I characterized the 2026-02 influx by re-parsing that archive for per-relay medians and first-published dates.
- **Rights:** I fetched `metrics.torproject.org/collector.html` and confirmed the CC0 data waiver and the direct link to the extra-infos archive directory. I also checked the downloaded `about.html` wording. No credentials in any script; no personal data in the outputs.
- **Novelty:** `novelty.py --terms` and `--type/--instrument/--archive` found only the rejected u32 sbws Tor attempt (a different quantity) and CESNET as the same-type 64-bit family. `novelty.py --url` with the full URL crashed on a malformed URL in another recipe, so I grepped `datasets/`, `attempts/dataset_status.tsv`, `pipeline/candidates.tsv` and `transformer/source_data/*` manually: no Tor material at any width.
- **Homogeneity:** one counter per series, one unit (bytes per 86400 s), 100% 86400 s lines in every month, a consistent lattice, and no interleaving.
- **Volume:** 80 MB kept from a 4.44 GB download. The absolute signal is substantial and no leaner raw source exists. 17 samples per series, bounded by the 5 GB download cap on a fixed cadence.
