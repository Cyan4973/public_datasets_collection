# EarthScope TA Hyperion microbarometer infrasound int32 development

## Outcome

Accepted `earthscope_ta_hyperion_infrasound_bdf_i32`: native int32 Q330 digitizer counts of atmospheric infrasound pressure from USArray Transportable Array Hyperion microbarometers (location `EP`, channel `BDF`, 40 samples/s).

The corpus has no other infrasound or microbarometer material, locally or downstream. Its nearest relatives are:
- absolute barometric series: InSight APSS 10 Hz f32 and NOAA CO-OPS air pressure f64;
- other EarthScope Steim2 int32 counts: PB strain and 4P magnetics.

This makes it `new_quantity`. Measured breadth: zlsim verdict OK, nearest family `seismic_waveform_i32` at distance 0.0976 with loss 4.4%.

One repair cycle changed four things:
- The clipping flag now uses the Q330 saturation code, |count| ≥ 2^23−2.
- The index has a new `max_identical_run` field.
- False claims that the samples have no saturation plateaus were removed.
- The record-geometry text was corrected.

The repair did not change the sample bytes: all 52 `sample_sha256` values are identical.

## Source and rights

- **Source:** NSF EarthScope (formerly IRIS DMC) FDSN web services.
  - `fdsnws-station`: the 2017 TA BDF channel listing, 449 epochs.
  - `fdsnws-dataselect`: one anonymous GET per station-day.
  - Network DOI: 10.7914/SN/TA.
- **License:** CC BY 4.0.
  - The EarthScope/GAGE data-license page says "all data originating from EarthScope operated facilities will be licensed under the Creative Commons Attribution 4.0 International License (CC BY 4.0)" and names SAGE among those facilities.
  - Contributed data with no explicit license also default to CC BY 4.0.
  - TA was operated by IRIS for NSF EarthScope/SAGE, so either reading gives CC BY 4.0.
  - `download.sh` re-fetches the page and checks the statement.
  - This is the same basis as the accepted `earthscope_pb_borehole_strain_counts_i32` and `earthscope_4p_mt_magnetic_field_counts_i32`.
- **Download:** 51 miniSEED payloads, 409,290,752 bytes in total (4.5–14.3 MB each).
  - The observed hashes are recorded in `observed_pins_2026-11-30.tsv`, and all 51 match the local files.
  - The hashes are not enforced, because the service may repack records without changing the samples.
  - The in-day value count of each station-day is pinned and enforced.

## Shape and conversion

**Selection.** Start from the 131 TA stations that have exactly one standard Hyperion EP/BDF 40 sps epoch (64704.1 counts/Pa) covering all of 2017.
- Take 64 of them, evenly spaced in station-code order.
- Give each one day, spread across every month of the year.
- Probe three 2-minute windows per station-day.
- 51 pass. Twelve had no data at the probed times, and F21K was rejected for clipping.

**Decode.** Pure-standard-library Steim2. Every record is checked for:
- stream `TA.<sta>.EP.BDF`;
- blockette 1000 with encoding 11 and word order 1;
- an exact 40 sps rate from the SEED factor/multiplier pair;
- the X0/Xn integration constants.

Record geometry:
- 41 stations deliver 4096-byte records with rate pair 40/1.
- Ten contiguous-US stations deliver 512-byte records with 32760/−819: K22A, KMSC, L61B, M65A, MSTX, P52A, SFIN, SUSD, TIGA and WHTX.

**Segmentation.**
- Records are joined while each start lies within half a sample of the predicted start.
- Runs are trimmed to the UTC day.
- Runs of at least 1 h are kept.

**Output and flags.** Values are written unchanged as little-endian int32. Three per-sample index fields record unusual values, which stay in the data:
- `clipped_values`: count of values with |count| ≥ 8,388,606;
- `dominant_fraction`: share of the most common value;
- `max_identical_run`: longest run of equal consecutive values.

## Accepted output

- Station-days: 51, at 51 stations (38 Alaska/Yukon, 13 contiguous US), 2017-01-02 to 2017-12-29.
- Primary samples: 52. Fifty are full days of 3,456,000 values; C23K 2017-01-19 splits at a 90 s gap into 1,789,139 + 1,663,261 values.
- Primary values: 176,252,400.
- Primary bytes: 705,009,600.
- Sample size: minimum 1,663,261 values, median 3,456,000, maximum 3,456,000.
- Value range: −8,575,532 (E22K) to +8,425,313 (Q32M).
- Distinct values per sample: 224,560 to 2,634,952.
- Largest dominant-value fraction: 4.39e-4.
- Saturation:
  - Q32M 2017-10-27 has 4,255 flagged values (0.12% of the sample):
    - −8,388,606 ×1,516 and +8,388,606 ×110;
    - ±8,388,607 ×4;
    - 2,625 values beyond those codes.

    Its longest constant run is 165 samples, and its extremes are −8,511,893 and +8,425,313.
  - E22K has 19 overshoot values inside one negative excursion, with no plateau.
  - I23K has 1 overshoot value.
  - Every other sample has a longest constant run of at most 6.
- Aggregate SHA-256 over all sample bytes in sorted `sample_path` order: `f2fa5f4f06f23ef4087a211f1157603e1e2ec830c07fc8013f030296708facc5`.

**README erratum:** the Realized output section says Q32M's overshoot reaches "up to −8,575,532 and +8,425,313". The value −8,575,532 is E22K's minimum; Q32M's minimum is −8,511,893.

## Judge checks

- **Gate:** `gate.py` passes with no warnings.
- **verify.sh:** my own run passed (exit 0, 15:33:03–15:36:34). It verified 51 station-days, 52 samples, 176,252,400 values and 705,009,600 bytes, and the manifest totals matched.
- **Build path:** `build.sh` and `verify.sh` read only `.data/downloads`, with no curl and no network imports.
- **Independent decode:** a Steim2 decoder I wrote from the SEED 2.4 manual, with its own segmentation and day trimming, reproduces the sample bytes exactly for six station-days:
  - E22K, H22K, I23K and R17K (4096-byte records);
  - SUSD and WHTX (512-byte records).

  The previous judge matched KMSC, Q32M, 121A and C23K.
- **Record geometry:** I tallied record length and rate pair across all 51 payloads. The result matches the documentation: 41 stations with 4096-byte records and 40/1, and the ten named stations with 512-byte records and 32760/−819.
- **Sample statistics:** over all 52 samples:
  - bit lengths are mostly 15–21, reaching 24 in Q32M;
  - lag-1 autocorrelation is 0.92–1.0;
  - no two samples share a 4,000-value head.

  I recounted the Q32M, E22K, I23K and R17K extremes from the sample bytes. The index fields `clipped_values` and `max_identical_run` match the bytes.
- **Homogeneity:** in the station listing, all 51 pinned epochs share one sensor description, one scale, location EP and 40.0 sps.
- **Rights:** I read the CC BY 4.0 statement in the local copy of the license page.
- **Novelty:** `novelty.py` with `--url`, `--terms`, `--vocabulary` and `--type/--instrument/--archive` finds no infrasound or microbarometer match anywhere in the corpus.
