# EarthScope TA Hyperion microbarometer infrasound counts (EP/BDF, 40 sps), int32

Native int32 digitizer counts of atmospheric infrasound pressure from USArray
Transportable Array (network `TA`) stations. Each station carried a Hyperion IFS
microbarometer on the Q330 Environmental Processor (location `EP`, channel
`BDF`, 40 samples/s, overall sensitivity 64704.1 counts/Pa at 0.5 Hz). The
signal holds microbaroms near 0.2 Hz, wind noise, and transient infrasound
(explosions, thunder, bolides) on top of a slowly drifting offset.

- Source: NSF EarthScope (formerly IRIS DMC) FDSN web services, `fdsnws-station`
  and `fdsnws-dataselect`, network DOI [10.7914/SN/TA](https://doi.org/10.7914/SN/TA).
- License: CC BY 4.0. The EarthScope data-license page states that "all data
  originating from EarthScope operated facilities will be licensed under the
  Creative Commons Attribution 4.0 International License (CC BY 4.0)". TA was
  operated by IRIS for the NSF EarthScope/SAGE facility, which the EarthScope
  Consortium now runs. `download.sh` re-fetches the page and checks the
  statement. This is the same basis as the accepted
  `earthscope_pb_borehole_strain_counts_i32` and `earthscope_4p_mt_magnetic_field_counts_i32`.
- Scope: 51 distinct stations with one 2017 UTC day each (38 Alaska/Yukon,
  13 contiguous US). Days are spread over every month (3–5 per month), so the
  set mixes winter storms with calm summer days.
- Output: a single primary series, `ta_hyperion_infrasound_bdf_40sps_counts_i32`.
  Each sample is one contiguous run of a station-day, at least 1 h long. A full
  day is 3,456,000 values (13.8 MB).

## Selection (`discover.sh`, `selection.tsv`, `probe_report.txt`)

The availability web service is retired (it returns "This service has been
retired"), so liveness was probed with small dataselect windows:

1. Read the 2017 TA BDF channel listing: 449 epochs, of which 240 are EP at
   40 sps. Keep the 131 stations that have exactly one standard epoch covering
   all of 2017. A standard epoch has location EP, sensor description starting
   with "Hyperion microbarometer", scale 64704.1 at 0.5 Hz, units Pa and
   40.0 sps.
2. Take 64 of these stations, evenly spaced in station-code order. Station `i`
   gets the day `2017-01-02 + round(i*361/63)`.
3. One dataselect POST fetches three 2-minute windows per station-day
   (02:00, 10:00 and 18:00 UTC), about 2.3 MB in total. A station-day passes
   only if every window has at least 90% of its samples, at least 50 distinct
   counts, no dominant value, and no full-scale value. The run of
   2026-11-30 used |count| ≥ 2^23−1. The code now uses |count| ≥ 2^23−2,
   and this would not change the selection, because every passing window
   peaks below ±7.0e6 (`probe_report.txt`).
4. 51 station-days pass. Twelve had no data at the probed times. F21K was
   rejected for clipping (±7.8e6 counts with full-scale hits).
5. The probe is only a coarse screen: three 2-minute windows per day. It
   rejected F21K but did not see Q32M's saturation, which happens at other
   times of the day (see Realized output).

## Decode (`scripts/ta_bdf_mseed.py`, pure standard library)

- Each record is checked for the following:
  - stream `TA.<sta>.EP.BDF`
  - blockette 1000 with encoding 11 (Steim2) and big-endian word order
  - an exact 40 sps rate from the SEED factor/multiplier pair. Ten
    contiguous-US stations (K22A, KMSC, L61B, M65A, MSTX, P52A, SFIN, SUSD,
    TIGA, WHTX) deliver 512-byte records with the rate pair 32760/−819. The
    other 41 stations deliver 4096-byte records with 40/1.
  - the Steim2 reverse integration constant (Xn) matches the last decoded sample
- An unapplied time correction is added to the record start, as SEED 2.4
  specifies.
- Times are kept as integer 100-µs ticks; one sample is 250 ticks. Records are
  sorted by start time. They are concatenated while each start lies within half
  a sample of the predicted start; a larger gap or an overlap starts a new run.
- Each run is trimmed to the samples timed inside `[day, day+1)`.
- A run is kept if it has at least 144,000 values (1 h). A run with fewer than
  256 distinct counts, or with one value above 50%, is dropped as flat-lined or
  DC-only and counted in `filtered/<id>/ingest_stats.json`.
- Clipping and dominant values above 5% are kept verbatim and flagged per
  sample in the index. `clipped_values` counts values with |count| ≥ 2^23−2
  (8,388,606, the Q330 saturation code). `dominant_fraction` gives the share
  of the most common value. `max_identical_run` is the longest run of equal
  consecutive values, which shows saturation plateaus.
- Output values are written little-endian as int32, without scaling.
  `min_value` and `max_value` in the index come from the stored int32 values.

`verify.sh` re-decodes every payload and compares the sample bytes. It reads
the stored words back independently, recomputes and checks every index field,
and rejects short or degenerate samples. It also checks that the sample
directory matches the index exactly, that at least 20 stations are realized,
and that the manifest totals match.

## Notes and risks

- Values use about 17–24 bits. The calm-day probe 121A spans
  −101,543..209,503 counts, mostly 15–18 bits. Windy-day probes reach about
  ±7e6, close to the Q330 24-bit full scale. The top byte is always sign
  extension.
- Microbaroms overlap the oceanic microseism band. The zlsim gate should
  compare this family with `seismic_waveform_i32`,
  `earthscope_pb_borehole_strain_counts_i32` and
  `earthscope_4p_mt_magnetic_field_counts_i32`.
- `selection.tsv` pins `expected_values`, the in-day value count of each
  station-day after the first build. All are 3,456,000 except C23K
  (3,452,400, one 90 s gap). download.sh, build and verify enforce the pin.
  `mseed_sha256` stays `-` on purpose, because the service may repack
  records without changing the samples. The payload hashes observed on
  2026-11-30 are kept in `observed_pins_2026-11-30.tsv` for reference.

## Realized output (build of 2026-11-30)

- 51 station-days, 409,290,752 bytes of miniSEED (4.5–14.3 MB per day).
- 52 samples, 176,252,400 values, 705,009,600 bytes. Fifty days are complete
  single 3,456,000-value runs. C23K 2017-01-19 splits at a 90 s gap into
  1,789,139 + 1,663,261 values.
- No runs were dropped as short, flat-lined or DC-only. The maximum
  dominant-value fraction is 4.4e-4, and distinct values per sample range
  from 224k to 2.6M.
- Per-sample ranges go from about ±2e5 counts (calm days, A21K) to ±8.5e6
  (Q32M 2017-10-27, a very windy day with a quarter of its values beyond
  ±2e6). Three samples have values with |count| ≥ 2^23−2 and are flagged in
  `clipped_values`:
  - Q32M 2017-10-27 saturates the digitizer: 4,255 flagged values, 0.12% of
    the sample. It has constant plateaus at −8,388,606 (1,516 values) and
    +8,388,606 (110 values). The longest constant run is 165 samples (4.1 s),
    so `max_identical_run` = 165. Next to the plateaus are 2,629 FIR-overshoot
    values at or beyond ±(2^23−1): 4 exactly at ±8,388,607 and 2,625 beyond,
    up to −8,575,532 and +8,425,313. Q32M is kept verbatim as natural
    wind-saturated material.
  - E22K: 19 values, all isolated overshoot values, with no plateaus
    (`max_identical_run` = 3).
  - I23K: 1 isolated overshoot value, with no plateau.

  Every other sample has `max_identical_run` ≤ 6. R17K holds one 40 s
  transient down to −7.1e6.
