# InSight SEIS VBB U-axis velocity counts (Mars) int32 development

## Outcome

Accepted `earthscope_xb_elyse_insight_seis_vbb_velocity_bhu_counts_i32`. It collects raw digitizer counts from the InSight SEIS Very-Broad-Band seismometer's oblique U-axis velocity output on the Martian surface: FDSN network XB (2016), station ELYSE, location 02, channel BHU, science mode, 20 samples/s.

This is the first Mars seismometer waveform family. Seismometer waveforms already exist in the corpus at 32 bits (`seismic_waveform_i32`, Earth broadband), at 16 bits (`earthscope_xa_apollo_pse_lunar_seismogram_i16`, `earthscope_dw_dwwssn_lp_seismogram_i16`) and at 8 bits (`nasa_pds_viking2_seis_highrate_velocity_i8`). The novelty is therefore new content in a known modality, not a new modality. Strict v2 measured OK. The nearest family is `cod_iucrdata_shelx_hkl_intensity_centi_i32` at fdist 0.213 (d_bf 0.170, c_top3 0.122), with best_bf 3.47, top op `zl.range_pack` and production gap -1.19%. No Earth seismic family is among the nearest.

## Source and rights

- Source: the NSF EarthScope FDSN web services. `fdsnws-dataselect` provides one miniSEED request per UTC day, and `fdsnws-station` provides the 02.BHU channel epochs.
- Network DOI: 10.18715/SEIS.INSIGHT.XB_2016 ("SEIS raw data, Insight Mission", InSight Mars SEIS Data Service; publisher IPGP, JPL, CNES, ETHZ, ICL, MPS, ISAE-Supaero, LPG, MFSC).
- License: CC BY 4.0. The DataCite rightsList reads `Creative Commons Attribution 4.0 International`, rightsIdentifier `cc-by-4.0`. The DOI's resourceType is "Seismic Network" (FDSN temporary network XB 2016-2022). EarthScope's station service cites the same DOI for network XB and marks no restriction.
- Download: 46 miniSEED payloads totalling 268,679,007 bytes, plus the channel listing and the DataCite record. `download.sh` re-validates the license title and identifier and fully decodes every payload before keeping it.

## Shape and conversion

- Natural record: one UTC day of the continuous 02.BHU stream. A day is split into separate samples at data gaps larger than half a sample, and runs are trimmed to [day, day+1).
- Decoding: pure standard-library parsing of the 512-byte records. The blockette chain is walked from header byte 46 (B1001 first, then B1000 with encoding 11). Steim2 frames are decoded with the X0 forward and Xn reverse integration checks. Each record must carry exactly stream XB.ELYSE.02.BHU at a SEED rate of exactly 20. Record times are integer microseconds, including the B1001 microsecond offset.
- Output values are the digitizer integers as little-endian int32. There is no scaling, detrending or filtering.
- Quality rules: runs must hold at least 1 h of data, at least 256 distinct values, and no value above 50%. Each day must keep at least 80% of its samples. Every pinned day passed all of these.
- Excluded: the BHV and BHW sibling axes (clones), 00.HH* at 100 sps, the 03/07/08 decimated streams, low-gain channels and SP channels.
- Selection: a deterministic grid of 50 days from 2019-03-01 to 2022-06-30, with per-day coverage probes. 40 grid days passed as is and 5 passed on a substitute day. Five slots stayed empty: spring 2019, the January 2022 safe mode and late June 2022. One named day was added, S1222a on 2022-05-04.

## Accepted output

- Pinned days: 46 (45 grid days, 5 of them substitutes, plus S1222a). All 46 produced samples.
- Primary samples: 48. Two days split at one gap each: 2019-03-02 (1,880 s gap) and 2020-10-19 (3.04 s gap).
- Primary values: 79,450,224
- Primary bytes: 317,800,896
- Full-day samples: 44, of 1,727,987 to 1,728,000 values each. The 4 gap-split segments hold 417,604 to 1,272,797 values.
- Median sample: 1,728,000 values.
- Records: 524,605, all encoding 11, quality M, 512 bytes. None were duplicate or overlapping, no time corrections were applied, and no value was clipped.
- Value range: -1,556,852..+1,592,707 (S1222a). Ordinary days lie in about ±20k-40k.

### Width caveat (accepted)

The datalogger word is a 24-bit ADC count carried natively as int32 (Steim2), and int16 cannot hold the family losslessly. 15,214 values in 11 of 48 samples fall outside int16:

| day | range | values outside int16 |
|---|---|---|
| 2022-05-04 (S1222a) | ±1.6e6 | 13,689 |
| 2022-02-26 | -175,540..+155,050 | 1,282 |
| 2019-09-19 | -41,848..+119,844 | 191 |
| 2020-04-01 | -121,603..+153,997 | 28 |
| 7 other days | up to +56,877 | 1 to 5 each |

On ordinary sols, though, the upper two bytes carry only sign extension. In 44 of 48 samples byte lane 2 holds only 0x00/0xFF, and lane 3 is always 0x00/0xFF.

This is accepted as native logger width rather than a widened or hollow code. It matches the precedent of `earthscope_4p_mt_magnetic_field_counts_i32` LFE, which was sign-extended near zero with 0.57% of values beyond int16. Downstream users should expect a `range_pack`-friendly int32 regime.

## Judge checks

- **Gate:** `python3 tools/autocollect/gate.py staging/<id>` passed. The one hollow-width warning was resolved by scanning every sample: byte lanes, values outside int16, and the episodes behind them.
- **Verify:** `bash staging/<id>/verify.sh` run by the judge exited 0 in 74 s.
  - Selftest ok; station check ok (346 epochs, all "VBB Velocity SCI mode", 8.62622E10, 20.0 sps).
  - 46 days and 48 samples re-decoded byte-identical; manifest totals match.
  - build.sh and verify.sh make no network calls.
- **Independent decode:** a separately written minimal Steim2 decoder checked against raw records.
  - 2022-02-26: the full 1,728,000 values match exactly.
  - 2021-04-09 and 2022-05-04: head and tail match.
  - 2019-07-28: the first 1,728,000 values are identical. My reconstruction has 2 extra values at the day end, because the recipe trims on the run-start lattice while I used per-record timestamps. This is a documented convention, not a decode error.
- **Bytes:**
  - Value entropy is 13.2-14.9 bits and difference entropy 9.8-13.2 bits.
  - There are 16.8k-53k distinct values per sample, the dominant fraction is at most 0.0007, and the longest identical run is at most 5.
  - Sample hashes are unique.
  - The S1222a excursion is one 1,168 s episode starting at 23:27:51 UTC, which fits the event's P arrival. Other excursions are short glitches or tilts, plus a repeating 8 s pattern on 2022-02-26.
- **Rights:** the judge fetched the DataCite record (CC BY 4.0, SPDX cc-by-4.0) and the EarthScope network-level station XML (DOI identifier, no restriction). No credentials and no personal data were found.
- **Novelty:** novelty.py found no URL hits for ELYSE or the DOI.
  - Term hits are only the unrelated InSight APSS pressure and ARPA-I INSIGHTS lidar recipes.
  - The `planetary_seismometer_waveform` type lists only Viking i8.
  - Strict v2 OK, with no redundant series, sibling clones, fill warnings or interleave warnings.
- **Homogeneity:** one axis, channel, location, sensitivity, rate and generation process, enforced per record and per epoch.
