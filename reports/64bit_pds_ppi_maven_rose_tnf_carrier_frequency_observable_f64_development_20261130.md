# MAVEN ROSE TNF two-way X-band carrier frequency observable float64 development

## Outcome

Accepted `pds_ppi_maven_rose_tnf_carrier_frequency_observable_f64` after one repair cycle.

The family holds DSN closed-loop radiometric tracking of the MAVEN spacecraft at Mars. Each sample is the received X-band (~8.4453 GHz) carrier frequency observable `rcv_carr_obs` (Hz, TNF negative sign convention, 1-s count time). It covers one DSN tracking session, at one station, in two-way coherent mode.

This is a new source and a new generation process, not a new modality:
- The local corpus already holds a received-carrier-frequency quantity at 64 bits: `hamsci_grape1_wwv10_doppler_frequency_f64`, an HF broadcast on a 1 mHz print lattice.
- No DSN radiometric (TRK-2-34) observable existed before this recipe, locally or downstream.

Repair cycle 1 removed three parallel-receiver-channel near-duplicate samples and added an independent verify guard for them. It also corrected the date span and documented the `ul_band = 0` tails and the in-lock glitches.

## Source and rights

- Source: NASA PDS Planetary Plasma Interactions node.
  - Bundle `urn:nasa:pds:maven.rose.raw` v1.36, DOI 10.17189/1517632.
  - TNF collection v1.33 (inventory CSV of 1,167 products, MD5 `45b1665e179685922d8e635f2e49776f`).
  - The inventory CSV, the collection label, the bundle label and the readme are all MD5-pinned.
- Selection: every second LID of the sorted inventory, 584 products from `mvn_rse_l0_tnf_20160219t151033` to `mvn_rse_l0_tnf_20251205t224535`.
  - `sources.tsv` pins the exact size of every label and every `.dat`.
  - The full set (~5.9 GB of transfer) exceeds the 5 GB per-candidate cap.
- Transfer: only the label-declared Data Type 16 table of each `.dat` is fetched, by HTTP Range GET.
  - 12,639,542 records x 220 B = 2,780,699,240 B, plus 584 labels (206 MB).
- License: CC0 1.0. The NASA science data license page says data from NASA-led missions, "including observations, engineering, calibration, and auxiliary data are licensed as Creative Commons Zero", unless marked with a restrictive notice. None of the pinned labels or the readme carries such a notice.

## Shape and conversion

- Natural record: one TNF product (one DSN tracking session), split by downlink station and receiver channel.
  - At most one channel per station is emitted: the one with the most kept records, lowest channel number on a tie.
  - The build fails if a dropped channel holds at least 1,000 time tags that the emitted channel lacks.
  - In practice there is exactly one sample per product.
- Keep rule:
  - `vld_dl_band = 2` (X band);
  - `prdx_mode = 2` with `ul_prdx_stn = dl_dss_id` (two-way coherent);
  - `carr_lock_stat = 4` (in lock);
  - `obs_cnt_time = 1.0` s;
  - value finite and within [-8.5e9, -8.4e9] Hz.
- Excluded:
  - one-way stretches (2,338,736 records): onboard-oscillator downlink, a different generation process;
  - three-way (41,417) and mode 0 (151);
  - 10-s count time (22,149), a different cadence;
  - 1 value out of window;
  - 4 groups with fewer than 1,000 values (1,685 records);
  - 3 parallel duplicate channels (37,562 records).
- Conversion: the source IEEE754MSBDouble values with the byte order reversed, and nothing else.
  - Field offsets come from each label's `Group_Field_Binary` nesting, with a drift guard.
  - Every record's SFDU/CHDO headers are validated.
- Kept as source and documented:
  - 71,226 two-way values with `ul_band = 0`: end-of-pass round-trip tails;
  - 192 in-lock glitch values (more than 1 MHz from the sample median) in 9 samples.

## Accepted output

| Item | Value |
|---|---|
| Products pinned | 584 |
| Products with a sample | 569 (15 without: 11 with only 10-s counts, the rest one-way only or under 1,000 values) |
| DT16 records decoded | 12,639,542 |
| Primary samples | 569 |
| Primary values | 10,197,841 |
| Primary bytes | 81,582,728 |
| Values per sample | min 4,455, median 17,527, max 34,647 |
| Value range | -8,456,178,778.62 .. -8,434,879,480.58 Hz |
| Time span | 2016-02-19T19:05:15Z .. 2025-12-06T03:24:59Z |
| float32-exact values | 0 |
| Aggregate SHA-256 (sample bytes in index order) | `ebbe3ab866d984bea8a924cc4226accd1c4942d78d16f502809a3c3d2f5c7404` |

Samples per station: DSS-14 19, 24 26, 25 68, 26 29, 34 47, 35 86, 36 25, 43 14, 53 47, 54 33, 55 89, 56 14, 63 31, 65 41.

zlsim gate: OK. The nearest family is `backblaze_drivestats_seagate_smart_lba_counters_u64:lba_written_st12000nm0008` (distance 0.0503, loss 0.27), and the own compression ratio is 3.56.

## Judge checks

- **Gate:** `tools/autocollect/gate.py` passes with no warnings.
- **Verify:** I ran `verify.sh` myself: `verify_ok samples=569 values=10197841 bytes=81582728`, exit 0.
- **Local only:** build and verify scripts make no network calls, and the DT16 tables are SHA-256-checked against `dt16_tables.tsv`.
- **Independent re-decode:** with my own decoder (hardcoded TRK-2-34 offsets, no recipe code), I decoded 5 raw tables: both repaired products, 20180714T125018, 20190523T110018 and 20251205T224535.
  - The emitted samples equal the decoded kept values exactly.
  - The dropped channels are true duplicates. At shared time tags the median |diff| is 0.071 mHz (DSS-63 ch03, 1,523 tags), 0.160 mHz (DSS-63 ch08, 19,060 tags) and 0.278 mHz (DSS-25 ch08, 16,893 tags).
- **All 569 samples:**
  - the sign/exponent field is the single value 3103;
  - the gcd of consecutive int64 diffs is 1 in every sample (full mantissa, no lattice);
  - 1 within-sample repeated value in total;
  - low-byte entropy is 7.89-7.97 bits;
  - per-sample median |d2| is 0.011-0.437 Hz, with the noisiest samples at the 2019 and 2023 Mars solar conjunctions;
  - 0 time-span overlaps across products, and 1 sample per product.
- **ul_band = 0 tails:** across 78 checked transitions into `ul_band = 0` in 1-s contiguous data, the median |d1| is 12.4 Hz, i.e. a smooth continuation of coherent two-way data.
- **Rights:** I opened the license page myself and grepped the evidence files and a label: no restrictive notice. No credentials appear in any script.
- **Novelty:**
  - `novelty.py --url`, run on the TNF directory and on the bundle root, finds same-host matches only, for different products (LRO CRaTER, Voyager PWS).
  - The specific terms match nothing outside this recipe, and there are no downstream hits.
  - The type/instrument/archive keys give 0/0/0.
