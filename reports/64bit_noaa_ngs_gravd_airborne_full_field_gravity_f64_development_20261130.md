# NOAA NGS GRAV-D airborne full-field gravity float64 development

## Outcome

Accepted `noaa_ngs_gravd_airborne_full_field_gravity_f64`. This is the corpus's first airborne-gravimetry family, at any width, locally or downstream. Each sample holds NGS's official BETA full-field airborne gravity product along one contiguous 1 Hz segment of a survey flight line, as native little-endian float64.

The nearest existing material is different in kind:
- `nasa_pds_gravity_harmonics_f64`: spherical-harmonic model coefficients, not measurements.
- Geomagnetic observatory series: a different physical field.
- NOAA CO-OPS, CORS and ILRS f64 decimal families: same representation, different modality.

zlsim measured breadth OK (nearest `loc_numeric_shelf_id_u64` at 0.1068).

## Source and rights

- Source: `https://geodesy.noaa.gov/pub/grav-d/<BLOCK>/NGS_GRAVD_Block_<BLOCK>_BETA<n>.zip`, the latest BETA release of each of 53 blocks.
  - BETA2 for AS01, AS03, CS01-CS04, EN01, EN02, EN04-EN06, EN09, ES04, PN01, TS01.
  - BETA1 for the others.
- Pinned download: 198,595,865 bytes.
- `sources.tsv` pins, for each zip: size, SHA-256, and the main member's name, CRC32 and compressed/uncompressed sizes. NGS publishes no checksums; `download.sh` rejects any mismatch.
- License: U.S. Government Public Domain (NOAA/NGS federal work, 17 U.S.C. 105).
  - The in-zip FGDC/ISO metadata of 52 of 53 blocks states `Access_Constraints: None`. The use constraint asks users to read the metadata and acknowledge the Originator.
  - NOAA InPort record 39698 ("Airborne Gravity Data - GRAV-D", owner NGS) also states Access Constraints: None and covers the block releases. AS07 ships no metadata file and relies on this collection-level record.
  - Archived at NCEI under doi:10.25921/cjc9-bh63.

## Shape and conversion

- Input: only the main `*_Gravity_Data_(BETA<n>|v1).txt` member. Per the block ReadMe this is "NGS' official ... full-field airborne gravity product", not mean-removed, not altitude-corrected, not leveled.
- Not used: the Supplement members (cross lines and transit flights that NGS excludes from its geoids), PDF, KML and image zips.
- Emitted field: column 6 (full-field gravity, mGal), parsed with `float()` and written as `<d`. Latitude, longitude, height, time and the undocumented 7th column (CS03, EN08, EN10, ES03) are not emitted.
- Lattice:
  - Old-layout blocks (46, seconds-of-day time) print 6 decimals whose last 4 digits are zero.
  - New-layout blocks (7: AS07, ES04, ES06, ES09, PN02, PS01, PS04; YYYYMMDDhhmmssSSS time) print 2 decimals.
  - Both sit on the 0.01 mGal lattice, and any finer digit is fatal.
- Width: float32 cannot hold an 8-significant-digit value near 980,000 (spacing 0.0625). float64 is the natural parse, following the CO-OPS and ILRS decimal precedent.
- Natural record: one contiguous 1 Hz segment of a flight line. A segment closes on a line-id change, a step other than +1 s (midnight wrap handled), or a missing or sentinel value outside [960000, 990000]. There is no interpolation, and segments under 1,000 epochs are dropped.
- Excluded blocks (each dropped whole):
  - 20 Hz: AS08, AS09, CS09, CS10, ES10, MS05.
  - Mixed 1 Hz/20 Hz: AS06, ES07, MS01, PN03.
  - Finer 0.0001 mGal lattice: CS08.

## Accepted output

- Blocks: 53, each with at least 7 kept samples (7-87 per block, median 42)
- Source data rows: 8,015,269; values kept: 7,946,652 (99.1%)
- Breaks: 176 gaps, 0 missing/sentinel rows, 0 duplicate or backward timestamps
- Epochs dropped in short segments: 68,617
- Primary samples: 2,285
  - 2,173 whole lines (segment 0), 112 later segments of gapped lines
  - from 2,211 of 2,221 line ids
- Primary values: 7,946,652
- Primary bytes: 63,573,216
- Minimum sample: 1,001 values
- Median sample: 3,541 values
- Maximum sample: 7,895 values
- Value range: 974,837.64 to 981,517.06 mGal
- Per-sample range: median 172 mGal (min 7.8, max 3,726)
- Aggregate SHA-256 of the samples concatenated in index order: `dd7154a3170ab3d47e8ee94ba23d46b52ab4408d11014a765599e06a4b99a725`

## Judge checks

- `tools/autocollect/gate.py`: PASS, no warnings.
- `verify.sh` (my own run): exit 0, `verify ok: blocks=53 samples=2285 values=7946652 bytes=63573216 median_values=3541`.
- Current download logic: the driver's download log predates the MS01 drop (`zips=54`). I ran the current `gravd.py check-downloads` and `listing-check` offline from `/tmp` against the local zips and stored listings:
  - check-downloads: `zips=53`, every pinned sha256 matches, `metadata_access_constraints_none=52`.
  - listing-check: ok.
  - A one-byte range GET on the TS01 zip returned HTTP 206.
- `build.sh` and `verify.sh` contain no network or credential code.
- Bytes, checked with `struct`:
  - Exponent 1042 throughout.
  - 8 random samples are exact multiples of 0.01, with median |step| 0.02-0.12 mGal and 1,914-3,887 distinct values each.
  - Mode share at most 0.5%.
  - No exact-duplicate samples and no shared fixed-offset windows across samples.
- Large-range outliers: AS04173 (3,726 mGal) and AS04166, plus CN01101 (31.95 mGal single step). For AS04173 I traced the source rows: the swings sit in the first and last ~120 s of the line at constant altitude (7,305-7,370 m). They are line-end edge effects in the published product, not a recipe artefact, and they are reproduced faithfully. They affect 3 of 2,285 samples.
- Rights: I read the AS04 in-zip FGDC metadata (Access_Constraints: None) and InPort item 39698.
- Novelty: `novelty.py --url/--terms` matches only this staging recipe (other "airborne" hits are lidar families). `--type/--instrument/--archive`: 0/0/0. The downstream corpus has no gravimetry family.
- Cosmetic nits, no effect on output:
  - The `download.sh` header comment still says "54 pinned" (sources.tsv pins 53).
  - The builder summary's "about 2/3 old layout" is really 46 of 53 blocks.
