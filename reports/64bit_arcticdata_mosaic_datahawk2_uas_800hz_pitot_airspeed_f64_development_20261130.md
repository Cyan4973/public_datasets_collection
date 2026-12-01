# MOSAiC DataHawk2 UAS 800 Hz pitot airspeed float64 development

## Outcome

Accepted `arcticdata_mosaic_datahawk2_uas_800hz_pitot_airspeed_f64` after one repair cycle.

It is the corpus's first airborne in-situ airspeed family. It holds whole-flight indicated airspeed from the pitot-static probe of the CU Boulder DataHawk2 fixed-wing uncrewed aircraft, flown over central-Arctic sea ice during MOSAiC (March to July 2020). The signal carries boundary-layer turbulence and wind-relative flight dynamics such as orbits, climbs and spirals.

Nothing comparable existed locally or downstream at any width. The nearest material is station or buoy wind speed, eddy-covariance products and UAV actuator commands. It is also the first Arctic Data Center recipe.

The first judge round found 92 undocumented, exactly linear gap-interpolation segments in the source product. The repair documented them, indexed them per sample, and added an independent verify check with caps. The sample bytes did not change.

## Source and rights

- Source: NSF Arctic Data Center package `doi:10.18739/A2DR2P96F`, the latest version, "DataHawk2 Uncrewed Aircraft System data from the MOSAiC campaign, A1 level" (Jozef, de Boer, Cassano et al., 2021).
- Package contents: 87 `CU_DH2_<date>_<time>_A1.nc` NetCDF-3 objects, 9,179,395,896 bytes in total.
- License: CC0 1.0. The EML `intellectualRights` reads "This work is dedicated to the public domain under the Creative Commons Universal 1.0 Public Domain Dedication".
- Pinning: the EML is pinned by size (5,379,705 bytes) and SHA-256 (`d090a6aa5ac86997f85992ca74cf6520b9fee3ee8a49188226d0b1e47fe52e40`), and the CC0 sentence and title are re-checked.
- Scope of the license: the CC0 covers the package's 87 A1 data entities.
- Courtesy request: the related raw-data package asks users to contact the authors. This is a request, not a condition; CC0 governs.
- Access: anonymous DataONE object API with HTTP Range (206). There are no credentials and no personal data.

## Shape and conversion

- Natural record: one flight, the complete `Airspeed_Pitot(time_800hz)` variable of one A1 file, including pre- and post-flight ground segments.
- Selection: the 87 files sorted by name (chronological), indices `round(i*86/39)` for i = 0..39, pinned in `flights.tsv` with object id, size, MD5, begin offset and value count. By month: Mar 3, Apr 14, May 4, Jun 3, Jul 16.
- Download: two range GETs per file.
  - Bytes 0–16,383 hold the CDF-1 header. A stdlib parser, self-tested on synthetic CDF-1 and CDF-2 files, must reproduce the pinned offset, vsize, dimension length, attributes and object size.
  - The exact contiguous big-endian `Airspeed_Pitot` span follows. It is a fixed-dimension double, not a record variable.
- Build: each value is byte-swapped to little-endian float64, bit-exact, with NaN payloads kept. One file is written per flight.
- Kept as published:
  - Values come in runs of 2–4 near-equal readings on the 800 Hz clock, because a lower-rate pitot update is interpolated onto the synchronized clock.
  - Low-speed values sit in v² clusters, the square root of quantized differential-pressure counts scaled by density.
  - About 2.37% of values lie in exactly linear gap-interpolation segments.
- Ramp index fields per sample: `linear_ramp_count`, `linear_ramp_values`, `linear_ramp_fraction`, `linear_ramp_max_len`, `linear_ramp_discontinuous_ends` and `max_outside_linear_ramps`.
- Ramp caps: verify fails if one flight exceeds 0.20 or the corpus exceeds 0.05.
- Excluded variables:
  - `Air_Temp_Coldwire` is a regression of a quantized voltage.
  - `Volt_HW` and `Volt_CW` are float32-exact.
  - The 100/10/5 Hz variables and the B1 10 Hz package would add other quantities, rates or processing levels.

## Accepted output

- Series: `datahawk2_a1_airspeed_pitot_800hz_f64`, little-endian IEEE-754 float64, `native_numeric`.
- Samples: 40 whole flights.
- Values: 54,354,895.
- Bytes: 434,839,160.
- Sample length: 454,364 to 2,459,988 values; median 1,097,584.5.
- NaN: 1, the last value of `CU_DH2_20200704_074756_A1`.
- Linear gap ramps:
  - 92 ramps in 37 of the 40 flights, covering 1,288,197 values (0.02370).
  - Worst flight: `CU_DH2_20200721_125626_A1` at 0.1398, with a longest span of 326,546 values (about 408 s).
  - 22 ramps end in a jump of more than 1 m/s.
  - In 15 flights the indexed maximum is a ramp artefact (23.37–24.94 m/s). Maxima outside ramps range from 17.69 to 23.91 m/s.
- Download: 440,874,225 bytes (434,839,160 span bytes, 655,360 header bytes and the 5,379,705-byte EML).
- Breadth (zlsim): OK. The nearest family is `gwtc3_imrphenomxphm_posterior_samples_f64:final_mass_source`, at distance 0.0844 with loss 0.0296.

## Judge checks

- **Gate:** `gate.py` PASS with no warnings; values, bytes, samples and median as above.
- **verify.sh:** I ran it myself and it passed in 25.6 s. Its `verify_totals` line matches the builder's report.
- **Local-only build:** build, verify and the helper scripts contain no curl, http, urllib or credential patterns.
- **Ramp detector:** I wrote my own run-length detector in `/tmp/autocollect/<id>/`. It reproduces every per-sample ramp field in `samples.jsonl` exactly, for totals of 92 / 1,288,197 / 22 / 15. The end values of 23.37–24.94 m/s and the drops of 8.55–11.95 m/s, plus 5.67 and 7.62, match the README.
- **Byte statistics:** checked on 8 flights.
  - Cruise median 11.5–14.9 m/s, no negatives, ground (<3 m/s) at most 0.49%.
  - No exact repeats; 97–100% of values distinct.
  - 0 float32-exact; mantissa trailing zeros follow the geometric distribution, so these are full-mantissa computed doubles.
  - 40 unique sample SHA-256s.
- **Rights:** I read the pinned EML myself. The SHA-256 matches, the CC0 `intellectualRights` text is present, the title names the A1 level, and there are 87 otherEntity records. The EML's "in-flight data logging resets" note names only `CU_DH2_20200721_113203_A1`, which is not selected. The README now correctly says the linear filling is inferred from the data, not documented.
- **Selection:** `round(i*86/39)` over the 87 name-sorted A1 files in the local Solr listing reproduces `flights.tsv` exactly.
- **Novelty:** `novelty.py --url/--terms` matched only this recipe and unrelated "mosaic" hits. `--type/--instrument/--archive` returned 0/0/0. `--vocabulary` has no airborne airspeed type.
- **Known wording issue (not blocking):** README and manifest say low-speed ground segments take "few distinct values". The measured picture is different.
  - Sub-3 m/s values fall into about 100 v² clusters per flight (alternating sub-level steps such as 0.131/0.262 m²/s²).
  - About 95% of the raw doubles are still distinct, because each cluster drifts with air density. For example, 20200504 has 5,049 low-speed values, 4,773 distinct, in 103 clusters at 3 decimals.
  - The cited 20200713_075204 figure is 226 distinct out of only 227 sub-3 m/s values.
  - This affects under 0.5% of values and no bytes.
