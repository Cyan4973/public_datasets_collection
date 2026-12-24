# Cascadia Initiative 7D LDEO APG seafloor-pressure int32 development

## Outcome

Accepted `earthscope_7d_cascadia_ldeo_apg_hdh_pressure_counts_i32`. It holds native int32 logger counts of absolute seafloor pressure from Paroscientific Digiquartz absolute pressure gauges on LDEO ocean-bottom seismometers of the Cascadia Initiative Community Experiment, OBS component (FDSN network 7D, channel HDH, empty location).

This is the first 125 Hz ocean-bottom APG family in the corpus. The only 32-bit family with the same measurement type is `ndbc_dart_bpr_water_column_height_mm_i32`: a DART tsunameter sampled every 15 s to 15 min, in mm of water column. That record is a smooth tidal curve. This one carries surface swell and infragravity waves at shelf sites and the APG counter-noise/microseism floor at deep sites, all on top of the tide. Novelty: new content in a known modality.

## Source and rights

- Source: NSF EarthScope (formerly IRIS DMC) FDSN web services.
  - fdsnws-station text channel listing (15,327 bytes).
  - fdsnws-dataselect: one Steim2 miniSEED request per station-day.
- Network DOI: 10.7914/SN/7D_2011. DataCite title "Cascadia Initiative Community Experiment - OBS Component", creator "IRIS OBSIP", publisher FDSN, `rightsList` empty.
- License: CC BY 4.0, from the EarthScope data-license page, which `download.sh` re-fetches and checks.
  - "Effective immediately, all data originating from EarthScope operated facilities will be licensed under the Creative Commons Attribution 4.0 International License (CC BY 4.0)."
  - For provider data: "If data have a more permissive license or no explicit license at all, CC BY 4.0 will now apply by default", explicitly including data that had no license ("all rights reserved" by default).
  - The 7D data are archived at SAGE, an EarthScope-operated facility, and served anonymously and unrestricted.
  - The TA BDO and 4P MT recipes rely on the same license page.
- Downloaded miniSEED: 404,830,895 bytes, 15.0–23.2 MB per day. The service generates bodies per request, so the sha256 of each kept day is recorded in `chosen.tsv` at download time, and build and verify enforce it.

## Shape and conversion

- **Natural record:** one complete UTC station-day, 10,800,000 samples at 125 sps (43,200,000 bytes).
- **Station selection:** 20 stations from the 88 standard APG epochs, 5 per deployment year (A 2011-12, B 2012-13, C 2013-14, D 2014-15), one per water-depth tier (shelf 52–67 m, outer shelf 123–198 m, slope 650–1015 m, mid slope 1297–1764 m, abyssal 2389–3130 m), with no site repeated across years.
- **Candidate days:** six pinned candidates per station, chosen by a deterministic schedule. G02D's data end in mid-February 2015, so its candidates are moved to 2015-02-01..06, as documented.
- **Excluded:** the FN09A epoch at scale 9.97254, the 3 SIO/ABALONES DPG HDH epochs at 100 sps, all BDH/LDH channels and all seismometer channels.
- **Decode:** pure-stdlib miniSEED 2.4 reader.
  - Header byte order is detected from BTIME plausibility; record length, encoding and word order come from blockette 1000.
  - Steim2 decoding covers all control codes and dnib subcases, with an X0/Xn integrity check on every record.
  - Anything other than `7D.<sta>..HDH`, encoding 11, word order 1 or 125 sps is fatal.
- **Day assembly:**
  - Records are chained end to start, each starting within 0.2 ms of where the previous one ended. The archive's drift correction steps record starts by single 0.1 ms ticks.
  - The day is the 10.8M consecutive samples from the first sample stamped at or after midnight.
  - Any gap or conflicting overlap rejects the day, and the next candidate is tried.
- **Output:** unscaled little-endian int32 in time order. Index min/max come from the stored words.
- **Rejected first choices:** M18B 2012-11-27 (`short_1_missing`), J25D 2015-01-12 (`leading_gap_7.500ms`), M14D 2015-01-24 (`short_1_missing`).

## Accepted output

- Series: `cascadia_7d_ldeo_apg_hdh_125sps_counts_i32` (primary, native_numeric, int32 LE)
- Samples: 20 of 20 pinned stations
- Values: 216,000,000; bytes: 864,000,000
- Per sample: 10,800,000 values (min = median = max)
- Overall value range: −21,262,030 (FN13C) to +25,776,490 (G18D); 23–26 signed bits
- Daily range: 1,532,400 (FS07B) to 5,412,322 (FS15B) counts
- Distinct counts per day: 540,830 (G34B) to 3,608,562 (FS15B)
- Largest mode share: 0.008% (J26A)
- Longest identical run: 6 samples
- Mean absolute step between samples: 114 (J25D) to 1,043 (FS15B) counts; maximum 67,234 (FS07B); no step above 100,000
- Strict v2: OK
  - best_bf 3.7423 (top op `zl.range_pack`), gap −1.95%, mode_share 0.0003
  - Nearest family: `tr_train:urban_das_channel_day_f32`, fdist 0.2429, d_bf 0.191, c_top3 0.3067, not a clone
  - No redundant-series, sibling-clone, fill or interleave flags

## Judge checks

- **Gate:** `gate.py` passes with no warnings.
- **verify.sh:** I reran it (exit 0). Its independent concatenation path re-derived all 20 days, byte-identical to the samples. sha256 values, index rows and manifest totals all match.
- **Independent decode:** I wrote a separate Steim2 decoder from the SEED spec and compared it with the samples.
  - The first 56k–86k values of J26A 2012-04-20, FS15B 2012-12-13 and J25D 2015-01-13 match exactly.
  - Each day's noon record is found at the expected sample offset (±1).
  - Every record is encoding 11, word order 1, 4096 bytes, with blockettes 100 and 1000; the blockette-100 rate is 125.0 (124.999992 on M14D).
- **Byte inspection with struct/array:**
  - Hourly means show the semidiurnal tide on every station, at 1–3M counts amplitude, consistent with 99.7 counts/Pa.
  - There are no wraps or splices.
  - Deep sites show the APG period-counter quantization: effective steps of 6–19 counts that vary within a single day and do not track depth. This is one sensor mechanism, not separate regimes.
- **Timing (one of the builder's open questions):**
  - 17 of 20 days have activity flag 0x02 ("time correction applied") with populated time-correction fields between −353 and +482 ms. The archive applied the OBS clock-drift correction, the recipe correctly does not apply it twice, and the per-record correction explains the 0.1 ms re-stamps.
  - FN09C, FN17C and FS07B carry data-quality bit 7 ("time tag questionable") with no correction. This affects only day-boundary alignment, not the values.
  - The README's statement that the correction "was not checked" is therefore conservative, not wrong.
- **Station listing:** I tallied the listing myself: 88 standard epochs at 99.7254 PA and 125.0 sps, 1 epoch at 9.97254, 3 ABALONES epochs at 100 sps. Each of the 20 pinned stations has exactly one standard epoch, empty location, and a depth matching selection.tsv.
- **Rights:** I read the license page text and the DataCite JSON myself. No script contains credentials, and build.sh and verify.sh have no network access.
- **Novelty:**
  - `novelty.py --url` crashes on a malformed URL in an existing corpus recipe (a tool bug). I grepped the committed layers by hand: no recipe uses net=7D or the 7D DOI.
  - `--terms`, `--vocabulary` and the breadth-key query show the same measurement type only in the DART and BOTPT families, with no instrument-line or archive match and no downstream match.
