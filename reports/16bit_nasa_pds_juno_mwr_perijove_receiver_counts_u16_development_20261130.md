# Juno MWR perijove receiver counts uint16 development

## Outcome

Accepted `nasa_pds_juno_mwr_perijove_receiver_counts_u16`: raw receiver output counts from the Juno Microwave Radiometer (MWR) during full-rate Jupiter perijove hours, stored as native unscaled little-endian uint16.

Before this recipe, the corpus held Juno only as SPICE orbit records (`naif_juno_rec_orbit_spk_mda_records_f64`) and JunoCam images (`nasa_pds_juno_junocam_perijove_rgb_framelets_u8`). No microwave-radiometer count family existed at any width. The nearest u16 relatives differ in quantity:
- `noaa20_atms_sdr_microwave_brightness_temperature_u16`: calibrated, scaled Earth-scan brightness temperatures.
- `nasa_pds_lro_diviner_edr_detector_counts_u16`: thermal-IR thermopile counts.

zlsim measured breadth `OK`, with nearest distances 0.085-0.111 per series.

## Source and rights

- **Source:** NASA PDS Atmospheres Node, PDS3 volume `jnomwr_0100V2` (DATA_SET_ID `JNO-J-MWR-2-EDR-V2.0`, PDS4 bundle `urn:nasa:pds:juno_mwr`), <https://atmos.nmsu.edu/PDS/data/jnomwr_0100V2/DATA/EDR/>.
- **Downloaded:** 68 hourly `MWRppDRyyyydddhh0000_R36000_V02.CSV` products (781,470,024 bytes) and their PDS3 `.LBL` labels (~165 KB). Each file's byte size and label MD5 are pinned in `files.tsv`.
- **License:** NASA SMD open-data policy plus the NASA science data license page (<https://science.data.nasa.gov/about/license>). That page licenses "data that is provided from a NASA-led mission including observations, engineering, calibration, and auxiliary data" as Creative Commons Zero, unless the file is marked with a restrictive notice.
  - Juno is a JPL-managed NASA New Frontiers mission; MWR was built by JPL, and the labels name JPL MIPS as producer.
  - None of the 68 labels carries a license, copyright or restriction notice.
- **Citation:** Janssen et al. 2017, Space Sci Rev 213:139, doi:10.1007/s11214-017-0349-5.

## Shape and conversion

**Natural record.** One natural record is one hourly full-rate EDR product: 36,000 contiguous 100-ms integrations. One sample is one count column of that product.

**Series.** Seven columns are emitted as separate primary series: `R1_1Count`, `R1_2Count` (R1 0.6 GHz low and high gain), `R2_1Count`, `R2_2Count` (R2 1.25 GHz low and high gain), `R3Count` (2.6 GHz), `R4Count` (5.2 GHz) and `R6Count` (22 GHz).

**Conversion.**
- Columns are looked up by header name. The header must be exactly 1,275 bytes with 147 unique names.
- Only `pktType == 0` rows are used, and every count must match `^[0-9]{1,10}$`.
- Values are written unscaled in source row order.
- The interleaved calibration integrations (internal load and noise diodes, `RecvrConfig` 1-9) stay in the stream; `RecvrConfig`, timestamps and housekeeping fields are not emitted.

**Range policy.** The FMT declares each count as a 10-byte ASCII_INTEGER with no bit depth, and the hardware counter is evidently wider than 16 bits.
- `R5Count` (10 GHz) runs from 36,002 to 70,543 and exceeds 65535 in 34 of the 68 hours, so it is not emitted.
- One R1 low-gain hour (PJ54, `MWR54DR2023250110000`) peaks at 156,099 when a bright source crosses the beam once per 30-second spin. That hour is withheld, never clipped, and recorded in `ingest_stats.json`.
- All other emitted values lie within 8,922-60,910.

**Selection.** The rule was fixed before any counts were examined.
- The 673 R36000 inventory products are grouped into passes.
- Passes of 5-10 hours spanning at most 10 h are kept: 68 perijove passes, PJ1 and PJ3-PJ73. Orbit-1 multi-day campaigns, the orbit-2 14-hour run and two isolated hours are dropped.
- Pass k contributes the hour at position k mod n, so the selection steps through every position of the perijove window.

## Accepted output

| Series | Samples | Bytes |
|---|---|---|
| `juno_mwr_r1_low_gain_counts_u16` | 67 | 4,824,000 |
| `juno_mwr_r1_high_gain_counts_u16` | 68 | 4,896,000 |
| `juno_mwr_r2_low_gain_counts_u16` | 68 | 4,896,000 |
| `juno_mwr_r2_high_gain_counts_u16` | 68 | 4,896,000 |
| `juno_mwr_r3_counts_u16` | 68 | 4,896,000 |
| `juno_mwr_r4_counts_u16` | 68 | 4,896,000 |
| `juno_mwr_r6_counts_u16` | 68 | 4,896,000 |
| **Total** | **475** | **34,200,000** |

- Primary values: 17,100,000.
- Sample size: every sample is exactly 36,000 values (min, median and max).
- Time span: 2016-08-27T08:00 to 2025-06-08T17:00 UTC.
- Rows dropped: 0. Time gaps: 0. Withheld samples: 1.
- Aggregate SHA-256 of all samples, concatenated in sorted `sample_path` order: `2ea5f194e09ea62e130674c65a135a875596e1ede03120c8c70efcf246a96023`.
- zlsim nearest distances: R1 low gain 0.085 (Diviner), R1 high gain 0.100, R2 low gain 0.108, R2 high gain 0.096, R3 0.095, R4 0.104, R6 0.111. No series is redundant.

## Judge checks

- **Gate and verify.** `gate.py` passed with no warnings. I re-ran `verify.sh` myself: 475 samples and 34,200,000 bytes byte-identical to an independent csv-module re-parse, with the index, withheld set and manifest totals consistent. `build.sh` uses only local files; no script contains network code outside `download.sh`/`discover.sh`, and none contains credentials.
- **Bytes, per sample.**
  - All 475 samples decoded with `struct`. Order-0 entropy medians run from 6.5 bits (R2 high gain) to 10.4 bits (R1 low gain). The lowest sample has 3.26 bits, and the most common value never exceeds 29.4% of rows.
  - No two samples share a SHA-256.
  - Per-series ranges stay stable across the mission (2-4% gain drift).
- **Bytes, against the raw CSV.**
  - PJ35 shows a smooth antenna signal (config 0) interleaved with flat internal-load calibration rows (configs 1, 5, 9) and noise-diode offset rows (configs 2, 4, 8).
  - The `RecvrConfig` cycle is identical in all 68 files (30000/3000/600x5).
  - PJ18 R2 high gain is real cold-sky noise (8945-8954) plus 7 calibration levels, not fill. This justifies lowering the verify floor to 32 distinct values plus a 50% dominant-value cap.
- **Range claims re-measured.**
  - R5 exceeds 65535 in 34/68 hours, over 36,002-70,543.
  - PJ54 R1 low gain has 285 rows above 65535, in 45 runs spaced at the 30-second spin period, so it is a genuine signal.
- **Recorded caveats.**
  - The R1 and R2 high-gain columns are almost linear images of their low-gain columns (slope 0.13/0.16, r ≈ 1.0000, residual RMS ~1 count, about their own noise floor). They are separate native FMT fields of a dual-gain chain, not a local derivation, so they stay. Note this for downstream sampling.
  - The seven kept columns fit uint16 because of their signal levels, not because the hardware word is 16 bits.
- **Rights.** I fetched the NASA science data license page myself and grepped the labels for restrictive notices (none found).
- **Novelty.** `novelty.py --url/--terms`, `--vocabulary` and `--type/--instrument/--archive` (0/0/0 hits) show no existing MWR or microwave-radiometer-count family.
- **Cosmetic, not blocking.** The `build.sh` header comment still says "eight" columns, and the README's "Why R5" subsection absorbs two bullets from the missing-value list.
