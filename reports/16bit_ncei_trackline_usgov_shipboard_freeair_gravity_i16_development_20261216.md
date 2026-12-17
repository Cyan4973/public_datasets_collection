# NCEI Marine Trackline shipboard free-air gravity anomaly int16 development

## Outcome

Accepted `ncei_trackline_usgov_shipboard_freeair_gravity_i16`. It collects the FREEAIR column of U.S.-federal survey cruises in the NOAA NCEI Marine Trackline Geophysical Database (MGD77T, DOI 10.7289/V5CZ35DR), stored as native integer tenths of a mGal in int16, one sample per cruise.

This is the first shipboard gravity-anomaly family at any width, locally or downstream. The nearest accepted gravity recipe, `noaa_ngs_gravd_airborne_full_field_gravity_f64`, is airborne full-field gravity stored as float64: a different platform, quantity and representation. Strict v2 measured the family as OK. Its nearest family is `tpehg_ehg_unfiltered_adc_step1_i16`, at fdist 0.321, d_bf 62% and c_top3 62%. The gap is +3.7%.

The recipe went through two judge repairs:
1. The first added the `coarse_step`, `held_coarse` and `implausible_level` screens. They removed 14 cruises on a 0.5 or 1 mGal lattice and one with a datum error.
2. The second added `stale_fill` and `time_order`. They removed F989NC and F889NC, which interleave a frozen placeholder value, and L-2-90-NC, which is stored in latitude order.

## Source and rights

- Survey table: `https://www.ngdc.noaa.gov/mgg/trk/survey_tables.zip`, 11,109,244 bytes, SHA-256 `79627fd3525ddfff3d3706a7fac6131bd04451e11d489c69a6aba9b3b20e2c78`. Its member `trk_survey.h77ts` has 6,142 surveys.
- Selection: `COUNTRY == USA`, `COUNT_GRAV >= 1000`, and `INST_SHORT` starting with USGS, NOAA or US Navy. This gives 208 surveys holding 2,914,396 gravity records according to the table. build.sh re-derives the selection.
- Cruise files: 208 MGD77T `.m77t` files under `/mgg/trk/trackline/<ship>/<cruise>/mgd77/`, pinned in `sources.tsv` by size and Last-Modified (332,527,675 bytes). download.sh records a SHA-256 for each file.
- Rights: the NCEI ISO record G00129 carries only use and distribution liability text and a citation request; no restriction is stated, and download.sh grep-checks the record on every run. All kept cruises are attributed to USGS, NOAA or U.S. Navy data sources, so they are U.S. government works (17 U.S.C. 105). Academic-ship cruises are excluded.

## Shape and conversion

- **Natural record:** one survey cruise file. A sample holds every non-empty FREEAIR value of the cruise, in file record order. The `time_order` screen guarantees that file order is chronological for every kept cruise.
- **Conversion:** FREEAIR is located by header name. Each decimal string matching `^-?[0-9]+(\.[0-9])?$` is converted exactly, without going through a float, to integer tenths and written as int16 LE.
- **Screens:** each one excludes the whole cruise; nothing is dropped or imputed inside a kept cruise. The screens are parse, off_lattice, sentinel (|v| >= 999.9 mGal), too_few, low_distinct, integer_mgal, integer_mgal_segment, placeholder_zero_run, coarse_step, held_coarse, implausible_level, stale_fill, time_order and duplicate.

Exclusions: integer_mgal 17, coarse_step 11, integer_mgal_segment 8, placeholder_zero_run 6, low_distinct 5, too_few 2, held_coarse 2, stale_fill 2, off_lattice 1, sentinel 1, implausible_level 1, time_order 1.

## Accepted output

- Cruises screened: 208. Kept: 151. Excluded: 57.
- Kept by institution: USGS 100 (Pacific Marine Geology 93, USGS 6, Woods Hole 1), U.S. Navy NAVOCEANO 45, NOAA 6.
- Start years: 1967-1993.

| measure | value |
|---|---|
| Primary samples | 151 |
| Primary values | 2,004,425 |
| Primary bytes | 4,008,850 |
| Minimum sample | 1,039 values |
| Median sample | 8,632 values |
| Maximum sample | 97,971 values |
| Global range | -9312 to 9689 tenths (6,458 distinct values) |
| Values within ±200 mGal | 98.3% |

Aggregate SHA-256 of the samples concatenated in index order: `19368f1b1d85b2fafbeb9404d1a1ef57742599db2a646f006628c343b4779ee3`.

## Judge checks

- **Gate:** `gate.py` PASS with no warnings.
- **Verify:** my own run of `verify.sh` passed in about 11 s. Its separate `decimal.Decimal` parser re-derived byte-identical samples, the same 151-cruise kept set and the same exclusion counts.
- **Local only:** a grep of build.sh, verify.sh, trk_build.py and trk_verify.py found no network I/O or credentials. `discover.sh` is documentation only.
- **Physics:** on two L876NP records, FREEAIR = GRA_OBS + EOTVOS − γ(1967) to within 0.2 mGal (28.5 vs 28.6; 31.6 vs 31.8), so the values are free-air anomalies.
- **Bytes:** the last digit is uniform at about 10% per digit, so the 0.1 mGal lattice is real. Kept-cruise maxima, each with a clear gap below its threshold:
  - most frequent value share: 0.026 (threshold 0.10)
  - backward time steps: 0.0002 (threshold 0.01)
  - nonzero steps on multiples of 0.5 mGal: 0.349 (threshold 0.40)
  - worst 200-value whole-mGal block: 0.41 (threshold 0.50)
- **No hidden interleaving:** the smallest ratio of lag-k to lag-1 mean |difference| over all cruises is 1.22.
- **No duplication:** no 48-value window (range >= 2 mGal) is shared between cruises.
- **Cadence:** 139 of 151 cruises (96.7% of values) sample every minute or faster. 12 older cruises sample every 2-15 minutes. I checked the raw rows of L876NP and S175EG: they are genuine sparse originals, and their large steps are real seamount and shelf crossings. The README's "mostly 1-5 min" is conservative.
- **Artifacts:** spikes and tares beyond ±400 mGal are 206 values in 24 runs (L981AA, the start of L880AR, linear-interpolated spikes in U371CB, P172WF), 0.01% of values. They are documented as archived and not filtered. Some cruises carry short linear-interpolation stretches (2-6% of values), which is how the archive distributes them.
- **Rights:** I read the fetched ISO G00129 record myself. 23 accepted manifests use the same 17 U.S.C. 105 basis. The kept platform/institution pairs are all federal-attributed in the survey table, chartered hulls included.
- **Novelty:** `novelty.py --terms` matched only this candidate. The breadth-key search found 0 matches for type, instrument and archive. `--url` crashes on an unrelated malformed manifest URL, so I grepped manually for `mgg/trk`, `mgd77` and `m77t`: no other recipe.
- **Strict v2 (driver):** OK. No redundant series, sibling clones, fill warnings or interleave warnings.
- **Minor stale text:** the README Risks section says "about 4.2 MB"; the realized output is 4.01 MB. This does not block acceptance.
