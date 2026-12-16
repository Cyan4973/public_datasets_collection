# TU Wien Pixel GnssLogger ReceivedSvTimeNanos int64 development

## Outcome

Accepted `tuwien_pixel_gnsslogger_raw_received_sv_time_nanos_i64` from TU Wien Research Data record `y6gxm-6mg51`, "Smartphone GNSS and Sensor Data with RTK Reference Trajectory" (J. Dürnberger, 2026).

This is the first smartphone-chipset raw GNSS family in the corpus, and the first GNSS family stored as native int64. Existing GNSS families are float64 products of geodetic receivers or missions:
- NOAA CORS RINEX pseudorange, carrier phase and signal strength
- COSMIC-1 excess phase
- IGS satellite clocks
- Galileo broadcast ephemeris

The emitted quantity is Android `GnssMeasurement.getReceivedSvTimeNanos()`. It is the satellite transmit time of each received signal, in ns of week-based system time: the code-phase observable that pseudoranges are formed from. It is not a record timestamp.

## Source and rights

- Source: TU Wien InvenioRDM record `y6gxm-6mg51`, published 2026-04-15, version index 1 (latest).
- Archive: `collected_data.zip`, 650,971,340 B, md5 `45f3edeb907137409a3eb4847c6f01ed`, 599 entries.
- Central-directory SHA-256: `25bc974aaa1db69168c78e6d5f20321e740a7193b95219d56ded85ee1b928857`.
- Members used: the 84 `collected_data/<dd_mm_yyyy>/dataset_NN/Pixel_{7pro,9a}/gnss_log_*.txt` members, range-fetched as 406.7 MB of DEFLATE data (1.94 GB inflated). Each member's CRC-32, sizes and byte range are pinned in `members.tsv`.
- License: CC BY 4.0. The record API `metadata.rights` holds exactly one entry, `cc-by-4.0`. Record and file access are public, with no embargo. `download.sh` re-checks this on every run.

## Shape and conversion

Each natural record is one complete GnssLogger v3.1.1.1 session log from one phone in one of the 42 sessions recorded on five days, 2025-12-02 to 2026-01-15:
- Pixel 7 Pro with Broadcom BCM4776
- Pixel 9a with Samsung S.LSI SPOTNAV

Conversion steps:
1. Columns are mapped by name from the `# Raw` header.
2. Raw rows are kept if they are GPS, QZSS, BeiDou or Galileo and have `TOW_DECODED` or `TOW_KNOWN` set. GLONASS (time-of-day scale) and SBAS are excluded.
3. Every kept value must imply a signal travel time in (0, 0.3 s) against the receiver clock (`TimeNanos − FullBiasNanos + TimeOffsetNanos − BiasNanos`, BeiDou −14 s). All 1,051,563 candidates passed, so 0 were dropped.
4. Values are written as little-endian int64 in file order, one sample per log.

In sessions `dataset_10` (2025-12-10) and `dataset_23` (2025-12-18), the deposit swaps the logs between the `Pixel_7pro/` and `Pixel_9a/` directories. Samples are therefore named after the device in the log's own `# Version:` line. The index records both `device` and `device_dir`.

## Accepted output

- Raw rows parsed: 1,189,068
- Rows excluded: 133,674 other-constellation and 3,831 TOW-unknown
- Candidate values: 1,051,563; dropped 0
- Primary samples: 84 (42 Pixel 7 Pro: 655,826 values; 42 Pixel 9a: 395,737 values)
- Primary values: 1,051,563
- Primary bytes: 8,412,504
- Minimum sample: 4,248 values
- Median sample: 11,042 values
- Maximum sample: 33,652 values
- Value range: 219,879,869,225,817 to 399,726,929,830,929 (48–49 significant bits)
- Constellations: GPS 327,159; BeiDou 375,405; Galileo 348,998; QZSS 1
- Aggregate SHA-256 of the samples, concatenated in sorted sample-path order: `b04fd064020c57109df65ba8ed34df9174a9d37368a8fd5ef68d94c2f1fed602`
- Strict v2: STRONG. Nearest family is `tr_ood:chandra_asol_mnc_ra_dec_roll_f64` (fdist 0.1824, d_bf 0.33, c_top3 0.39), production gap −10.07%, best_bf 2.929 (`zl.range_pack`), no clones, no fill, no interleave warnings.

## Judge checks

- **Gate:** `gate.py` PASS with no warnings.
- **Verify:** I ran `verify.sh` myself and it passed. Its independent csv-module re-derivation matched every one of the 84 samples byte for byte.
- **Local build:** `build.sh` reads only local member ranges plus the pinned `members.tsv`.
- **Rights:** I fetched the record API myself. It lists only `cc-by-4.0`, record and files are public, and the zip size and md5 match the pins.
- **Credentials:** none in the scripts. No personal data is emitted.
- **Bytes**, decoded with `struct` across 5 samples covering both phones and the first and last dates:
  - Within an epoch, steps are 1–16 ms of travel-time differences.
  - Dual-frequency pairs of one satellite sit 70–85 ns apart.
  - BeiDou rows form a ±14.0e9 ns cluster; epochs advance by about 1.01e9 ns.
  - Sub-second parts cluster at 0.86–0.93 s, i.e. integer-second epochs minus travel time.
  - Trailing zeros are geometric and the odd-value fraction is 0.500 / 0.499, so both chipsets have full-nanosecond resolution.
  - The distinct-value ratio is about 1.0 and all 84 hashes are unique.
  - Paired phones in the same session share 1 identical value out of 395,737, so they are not near-duplicates.
- **Device swap:** the 4 swapped files carry the other phone's header (`Model: Pixel 9a … S.LSI` under `Pixel_7pro/` and the reverse). The per-session 7 Pro / 9a value ratio stays between 1.44 and 1.88 after relabelling.
- **Homogeneity:** the chipsets differ in record order. The Pixel 9a interleaves BeiDou, so 37% of its steps are ±14 s jumps, against 4.5% on the Pixel 7 Pro, which groups BeiDou. They also differ in tracking density: 26.8 vs 44.3 values per epoch. Unit, scale, lattice and value distribution are the same, so I treat this as variation within one family.
- **Novelty:** `novelty.py` (URL, terms, type/instrument/archive) finds only this recipe. A downstream check finds GNSS only as CORS RINEX f64 and IGS clocks.
