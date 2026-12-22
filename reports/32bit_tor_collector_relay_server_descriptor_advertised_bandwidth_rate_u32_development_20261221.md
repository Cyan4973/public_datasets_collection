# Tor CollecTor relay server-descriptor advertised bandwidth rate uint32 development

## Outcome

Accepted `tor_collector_relay_server_descriptor_advertised_bandwidth_rate_u32` from the Tor Project's CollecTor archive of relay server descriptors.

Every public Tor relay publishes a router descriptor containing a `bandwidth bandwidth-avg bandwidth-burst bandwidth-observed` line. `bandwidth-avg` is "the volume that the OR is willing to sustain over long periods", in bytes/s. tor computes it as min(BandwidthRate, RelayBandwidthRate, MaxAdvertisedBandwidth), clamped to INT32_MAX. The result is an operator-configured capacity commitment that clients and authorities consume numerically.

This recipe emits that one field as native uint32: one sample per July monthly archive, values in the archive's stored tar-member order.

The quantity is new to the corpus:

- The only other Tor recipe, `tor_collector_relay_extrainfo_byte_history_u64`, collects measured byte-history counters from the separate extra-info archives, at 64-bit.
- The rejected `tor_sbws_relay_measured_bandwidth_u32` was scanner-measured throughput, which is why `bandwidth-observed` is deliberately not emitted here.

Statistically, the series is a low-cardinality lattice of round settings in random order. Strict v2 places it far from every wired family.

## Source and rights

- Source: `https://collector.torproject.org/archive/relay-descriptors/server-descriptors/`, monthly `server-descriptors-YYYY-MM.tar.xz` (252 archives listed, 2005-12 .. 2026-12).
- Pinned scope: the 21 July archives 2006-07 .. 2026-07, which is every July archive CollecTor lists. Total 4,451,310,960 B of xz.
- Pins: exact size and the sha256 from `https://collector.torproject.org/index/index.json.xz`, stored in `scripts/months.tsv`.
- License: CC0 1.0 for Tor Metrics data. The footer of `https://metrics.torproject.org/collector.html` (the page that lists the Relay Server Descriptors archive) and of `about.html` reads: "Data on this site is freely available under a CC0 no copyright declaration: To the extent possible under law, the Tor Project has waived all copyright and related or neighboring rights in the data." `download.sh` re-checks this wording on tag-stripped text.
- Privacy: descriptors are public relay operational documents. Only the `bandwidth-avg` integer is written. Nicknames, addresses, fingerprints, keys, platform strings and contact lines never reach samples or the index. Bridge descriptors are not used.

## Shape and conversion

- Each archive is streamed with `tarfile` mode `r|xz` and never extracted.
- A member is accepted only if:
  - its first line is `@type server-descriptor 1.x`;
  - it has exactly one `router ` line;
  - it has exactly one line starting `bandwidth ` (with the space, so `bandwidth-weights` never matches);
  - that line has three ASCII-decimal tokens;
  - `avg <= 2^31-1`.
- All members in all 21 archives passed. Skips are 0 for every reason.
- The first token is packed with `array('I')` as little-endian uint32. Members keep the archive's stored order (digest-named, effectively random), with no sorting and no de-duplication.
- One sample is one monthly archive: a population snapshot of one descriptor field. This is the publisher's distribution unit and the same framing as the accepted extra-info recipe. A relay republishes about every 18 h, so its value recurs throughout the month. Each recurrence is a distinct published document, not an overlapping measurement window.
- Excluded fields:
  - `burst`: a near-duplicate of `avg`.
  - `observed`: the measured-throughput regime.
  - `uptime`: a different quantity.

## Accepted output

- Primary series: `advertised_bandwidth_rate_u32` (uint32, little-endian).
- Samples: 21.
- Values: 8,554,441.
- Bytes: 34,217,764.
- Sample size: minimum 69,248 values (2006-07), median 463,587 (2025-07), maximum 662,146 (2014-07).
- Distinct values per sample: 173 to 10,966. Entropy: 3.50 to 5.39 bits per value.
- Top-value share: 0.208 (2014-07) to 0.614 (2026-07). The top value is 3145728 in 2006-08, 5242880 in 2009-14 and 1073741824 from 2015 on. There is no fill warning.
- Values above 16 bits: 63% to 99.9% of each sample.
- Edge values: `2147483647` (the INT32_MAX clamp) appears 0 to 617 times per month in 2017-2025; `avg = 1` appears 138 to 572 times in 2018-2020. Both are genuine published values and are kept.
- Strict v2: STRONG, best_bf 7.37, top op `zl.divide_by_gcd`, production gap -14.7%. The nearest family is `nd:bike_windspeed` (fdist 0.44, d_bf 0.22, c_top3 0.23). There are no redundant series, sibling clones, fill warnings or interleave warnings.

## Judge checks

- `python3 tools/autocollect/gate.py staging/<id>`: PASS, no warnings.
- I ran `bash staging/<id>/verify.sh` myself and it exited 0. All 21 archives were re-hashed, and all 21 samples were re-derived by the independent lzma, tar-walker and line-splitting decoder and matched byte for byte. Skips were 0. Index stats and manifest totals were rechecked. `build.sh` reads only local `.data/downloads`.
- I downloaded the live CollecTor `index.json.xz` (index_created 2026-12-22 06:25). All 21 pinned sizes and sha256 values match it, and exactly these 21 July archives are listed.
- I decoded every sample with `struct '<I'` and checked:
  - value counts, ranges, distinct counts, entropy, top-value shares and upper-byte use;
  - the 2016-17 non-round values, which are fractional-MByte settings such as 52428 = 0.05 MiB and 1258291 = 1.2 MiB;
  - that adjacent values repeat only as often as a random permutation would produce;
  - that no sample is a concatenation or a duplicate.
- I fetched `about.html` and `collector.html` myself and confirmed the CC0 data waiver, and that `collector.html` lists the Relay Server Descriptors archive.
- Novelty:
  - The `novelty.py` term search and the `--type`, `--instrument` and `--archive` lookups found nothing outside this staging recipe and its ledger row.
  - `novelty.py --url` crashed on another recipe's malformed URL, so I grepped manifests instead: only the extra-info recipe uses this host, through its `extra-infos/` archives.
  - Label: new_quantity.
- Minor and non-blocking: the README states the extraction ratio as "about 200:1" (the card's estimate). The realized ratio is about 130:1 (4.45 GB xz to 34.2 MB).
