# EarthScope TA Alaska/Yukon Q330 SOH system temperature (VKI), int8

Native whole-degree-Celsius readings of the Quanterra Q330 datalogger's
internal (system) temperature, state-of-health channel `VKI` (0.1 sps,
StationXML scale 1.0 counts per celsius), from the USArray Transportable Array
(network `TA`, doi:10.7914/SN/TA) stations north of 54 N: Alaska, Yukon,
northern British Columbia and the Northwest Territories. One sample is one
station's complete calendar year 2017, stored as signed int8 in time order.

## Source and license

- fdsnws-station listing:
  `https://service.earthscope.org/fdsnws/station/1/query?net=TA&cha=VKI&minlatitude=54&level=channel&format=text&starttime=2017-01-01&endtime=2018-01-01&nodata=404`
  (202 epochs at 195 stations on 2026-12-25).
- fdsnws-dataselect, one request per pinned station:
  `.../dataselect/1/query?net=TA&sta=<sta>&loc=--&cha=VKI&starttime=2017-01-01T00:00:00&endtime=2018-01-01T00:00:00&nodata=404`
- License: CC BY 4.0. The EarthScope/GAGE data-license page
  (https://www.unavco.org/data/policies_forms/data-policy/data-license.html,
  sha256 `43b8e6d2...ffaf90c` on 2026-12-25) says: "Effective immediately, all
  data originating from EarthScope operated facilities will be licensed under
  the Creative Commons Attribution 4.0 International License (CC BY 4.0)".
  `download.sh` checks that sentence each time it runs. This is the same basis
  as the accepted TA recipes (VEP, VEC, VCO, VM1, Hyperion BDF).

## Station selection (`selection.tsv`, `discover.sh`)

`ta_vki_mseed.py plan` pins every station north of 54 N whose **only** VKI
epoch overlapping 2017:

- spans the whole of 2017,
- has an empty location code,
- is 'Quanterra 330 Linear Phase Composite' at Scale 1.0, unit `celsius`
  (compared case-insensitively, because R17K says `CELSIUS`), SampleRate 0.1.

That gives 109 stations (A21K .. V35K, 55.33-71.99 N, 159.6-124.1 W). The
following are excluded:

- the 7 stations with several 2017 epochs: F31M, G16K, L20K, N20K, P19K, S12K
  and TCOL;
- stations installed or removed during 2017, for example A19K (from
  2017-09-26), C16K and J29M (until 2017-09-21).

The download and the build both re-check every pinned row against the live
listing (`check-station`).

Lower-48 TA stations are left out on purpose. Their vault installations give
VKI series with only about 4-6 levels per month (scout probe of 109C, K22A and
O20A in March 2013), which is a different and much narrower regime than the
Alaskan surface huts.

## Decode and policy (`scripts/ta_vki_mseed.py`)

The decoder is the accepted `earthscope_ta_q330_sts2_mass_position_vm1_i8`
decoder (pure stdlib, from the VEP recipe), retargeted to VKI/2017:

- **Records.** Only these are accepted: stream `TA.<sta>.--.VKI`, a
  blockette-1000 encoding of 10 or 11 (Steim1/2), word order 1, and a SEED
  rate pair within 1e-4 of 0.1 sps.
- **Steim check.** Each record is checked against its X0 forward and Xn
  reverse integration constants.
- **Assembly.** Records are sorted by start time. A record within 5 s of the
  predicted time continues the current segment; a later one opens a new
  segment. Gaps are not interpolated, and the samples on each side are
  concatenated. Overlaps are de-duplicated, and differing overlap values are
  counted as `overlap_value_mismatches`. The result is trimmed to
  [2017-01-01, 2018-01-01).
- **Range.** Every value must be in -128..127. A value outside that range
  invalidates the payload. Nothing is clipped.
- **Keep rule.** A station-year is kept only if all of these hold:
  - it has at least 90% of 3,153,600 values;
  - it has at least 20 distinct values;
  - no single value covers 50% or more of the year;
  - no single value is held for 30 days or more (259,200 consecutive stored
    values, counted across gap joins).

  This drops stuck sensors and thermostatted or vault-like enclosures (the
  screener's ">= 80% fill" concern, applied more strictly). The run rule was
  added in the build phase after POKR passed the other rules (20 distinct
  values, top share 0.26). POKR sat at 3-5 C for about half of 2017, in runs
  of 94, 28, 30 and 36 days, which looks like a clamped or heated enclosure.
- **Output.** `array('b')` little-endian int8, one file per station-year:
  `samples/<id>/ta_alaska_q330_system_temperature_vki_celsius_i8/TA_<sta>_VKI_2017.bin`.
  Index min/max/distinct are computed from the stored bytes, read back as
  signed values.
- **Verify.** `verify.sh` re-decodes every source and compares the bytes. It
  re-applies the policy to the stored bytes, checks every index field, and
  rejects duplicate samples and manifest totals that disagree with the index.

## Pre-gate (2026-12-25)

These stats come from full-2017 VKI downloads of 12 pinned stations, evenly
spaced in latitude (47.6 MB total):

| sta | lat | completeness | segs | min..max C | distinct | top share | median daily range |
|---|---|---|---|---|---|---|---|
| V35K | 55.33 | 1.000 | 1 | 2..30 | 29 | 0.103 | 2 |
| S31K | 57.96 | 1.000 | 2 | 8..34 | 27 | 0.079 | 2 |
| P17K | 59.20 | 0.891 | 55 | rejected (< 90%) | | | |
| P23K | 60.00 | 1.000 | 4 | -6..36 | 43 | 0.076 | 9 |
| O28M | 60.77 | 0.930 | 125 | -34..32 | 67 | 0.110 | 20 |
| M24K | 62.11 | 1.000 | 1 | -17..34 | 52 | 0.046 | 5 |
| L29M | 63.11 | 1.000 | 2 | -29..43 | 73 | 0.027 | 16 |
| I21K | 65.18 | 0.903 | 12 | -34..45 | 80 | 0.051 | 13 |
| EPYK | 66.37 | 0.972 | 28 | -22..40 | 63 | 0.038 | 9 |
| F21K | 67.22 | 1.000 | 15 | -34..42 | 77 | 0.059 | 12 |
| TOLK | 68.64 | 0.976 | 190 | -33..35 | 69 | 0.046 | 10 |
| A36M | 71.99 | 1.000 | 1 | -22..25 | 48 | 0.053 | 2 |

Every record in all 12 files was Steim2, and there were no overlap value
mismatches.

`zlsim.py gate` (Strict v2) on the 11 kept station-years returned **STRONG**:

- production gap -14.12%, best_bf 112.3, top op `zl.range_pack`, mode share
  0.19;
- nearest family `noaa_ndfd_conus_marine_wave_height_decimetre_u8` at fdist
  0.204 (d_bf 0.86, not a clone);
- the accepted sibling `earthscope_ta_q330_sts2_mass_position_vm1_i8` at fdist
  0.428 (d_bf 1.05);
- VEP u8, VEC u8 and ASOS 1-min temperature/dewpoint i8 were not among the 10
  nearest families (all at fdist > 0.468);
- no fill warnings.

## Realized scope (build 2026-12-25)

- Download: 109 of 109 payloads were valid miniSEED, 431,277,056 bytes in
  total, with no missing or invalid payloads.
- Kept: **103 station-years**, **322,418,839 bytes** of int8, in one primary
  series.
- Rejected for completeness below 90%: H25L 0.434, P17K 0.891, P29M 0.748,
  S14K 0.500, U35K 0.468.
- Rejected by the flat-run rule: POKR.
- Kept stations cover -38..48 C, with 27-87 distinct values per station-year,
  a top-value share of 0.027-0.156 and 3,287 segments in total.
- There were no overlap value mismatches.
- The longest kept flat run is R32K at 26.5 days: a late-winter plateau at
  7 C inside a normal annual cycle from -10 to 32 C.

## Caveats

- This is the fifth TA Q330 SOH family from the same service (after VEP, VEC,
  VCO and VM1). It is a different physical quantity (enclosure temperature),
  from a different deployment and year, and the bytes are not close to any of
  them (see the pre-gate).
- Large gap counts (TOLK 190, O28M 125 segments) are real telemetry gaps. They
  are concatenated, not filled, and are recorded per sample.
