# NOAA NDBC stdmet dominant wave period (DPD) uint16 development

## Outcome

Accepted `noaa_ndbc_stdmet_dominant_wave_period_centisec_u16` from the NOAA NDBC
historical standard meteorological (stdmet) archive.

This is the first family in the local or downstream corpus that carries ocean wave
period. Three accepted NDBC families are nearby: `noaa_ndbc_stdmet_historical`
(f64; WDIR WSPD GST WVHT PRES ATMP WTMP for 39 stations, 2019-2023, no DPD),
`noaa_ndbc_wave_spectral_density_f64` (swden) and
`noaa_ndbc_swdir_wave_direction_alpha1_u16` (swdir). This recipe fetches only
2010-2018 station-year files, so no source file is shared with any local recipe.
That follows the accepted `goldencheetah_hf_opendata_cycling_power_w_u16`
precedent: the same archive, a different quantity, and a disjoint subset.

## Source and rights

- Source: https://www.ndbc.noaa.gov/data/historical/stdmet/, which contains `<station>h<year>.txt.gz` files.
- Pinned scope: all 1,487 listed files matching `^[0-9]{2}0[0-9]{2}h201[0-8].txt.gz`. These are 5-digit NDBC WMO-block ids whose third digit is 0, out of 2,236 five-digit station-years for 2010-2018.
- Download: 286,562,875 bytes. Exact sizes are pinned in `scripts/pinned_files_stdmet.tsv`, sha256 is pinned for the 10 probe files, and `SHA256SUMS` is recorded for all files.
- License: U.S. Government public domain. NDBC is part of NWS. The NWS disclaimer (https://www.weather.gov/disclaimer) says: "The information on National Weather Service (NWS) Web pages are in the public domain, unless specifically noted otherwise, and may be used without charge for any lawful purpose...". The accepted NDBC stdmet, swdir and adcp recipes use the same basis.

## Shape and conversion

Each natural record is one station-year stdmet file. A sample is that file's DPD
column (dominant wave period in seconds, the reciprocal of the peak band of the
onboard 47-band nondirectional spectrum), kept in native row order.

- **Column:** DPD is located by name in the `#YY` header, and the `#yr` units line is skipped.
- **Missing values:** the exact token `99.00` is the missing code and is dropped.
- **Lattice:** every other token must be one of the 47 two-decimal, round-half-up reciprocals of the swden band centres (2.06 ... 23.53, 26.67, 30.77, 50.00). One foreign token excludes the whole file. Such files come from CDIP or partner processing on other band sets.
- **Stored value:** the token without its decimal point, which equals round(x*100), packed as `<H`.
- **Other whole-file exclusions:** header or row-shape faults, fewer than 1,000 values, or fewer than 8 distinct values.
- **Exclusions realized:** 304 off_lattice files across 66 stations (CDIP and partner waveriders such as 4409x, 41052/41053, 42099 and 4502x, plus 17 near misses), and 273 short_record files (254 of them have no DPD at all).

## Accepted output

- Pinned source files: 1,487
- Primary samples: 910 (116 stations; 92-107 per year, 2010-2018)
- Primary values: 6,330,626
- Primary bytes: 12,661,252
- Sample size: minimum 1,074 values, median 8,142, maximum 17,508
- Distinct values per sample: 17-43, median 30. 44 of the 47 levels are realized globally (206..2353).
- Rows dropped as `99.00`: 4,075,462
- Cadence of kept samples:
  - Row step: 60 min for 766, 10 min for 109, 30 min for 35.
  - DPD step: 60 min for 889, 30 min for 21.
- Aggregate decoded SHA-256 (all samples concatenated in index order): `8f2c49ae264ac71dfeb67658f0bfcc3deba67afddad3e8931f9d386fe97a58eb`
- Strict v2: STRONG.
  - Nearest family: `nasa_pds_cassini_caps_els_raw_counts_u16`, with fdist 0.4225 and d_bf 0.44.
  - best_bf 5.02 with `zl.tokenize_numeric_sorted`.
  - gap_pct -0.53%.
  - No redundant series, sibling clones, fill warnings or interleave warnings.

## Judge checks

- **Gate:** `gate.py` passes with no warnings.
- **Verify:** I ran `verify.sh` myself. It reported 910 samples, 6,330,626 values, 304 off_lattice and 273 short_record exclusions, 47 lattice levels, and global min/max 206/2353.
- **Build is local:** `build.sh` and `dpd_build.py` contain no network calls, and no script holds credentials.
- **Bytes, all 910 samples (stdlib `struct`):**
  - Every value is a lattice member.
  - The global histogram peaks at 8.33-9.09 s, with plausible tails from 2.06 s to 23.53 s.
  - Mode share per sample is at most 0.28.
  - The adjacent-repeat fraction has median 0.35.
  - No duplicate sample hashes.
  - Sample size equals 2 x value_count everywhere.
- **Independent decode:** I decoded 41001h2012, 46042h2016, 51004h2016 and 44013h2014 with float parsing and round(x*100). They match the stored samples exactly.
- **Width:** values are mostly above 255 and up to 2353, so u16 is the minimal native width for the published 0.01 s text. Values are not band-index remaps.
- **Lattice cross-check:** the off-lattice first-token tally (9.88, 3.00, 2.00, 3.12, 11.11, 2.50, ...) confirms that foreign band sets are caught. 9 quiet Gulf/Caribbean files have few levels unique to the 47-band set, but all their tokens are on the lattice.
- **Kept stations:** NDBC-numbered buoys (41/42/44/45/46/51xxx), plus 11 samples from the NDBC-hosted partner platforms 23020, 32012 and 43010, which use the same 47-band processing.
- **Rights:** I fetched the weather.gov disclaimer myself and confirmed the public-domain statement.
- **Novelty:**
  - `novelty.py --terms` matches nothing beyond this candidate.
  - `--type`, `--instrument` and `--archive` each return 0.
  - The vocabulary has no wave-period type; the nearest types are ocean_wave_spectrum, ocean_wave_direction_spectrum and ocean_wave_directional_spectrum_model.
  - `--url` crashes with `ValueError: Invalid IPv6 URL` while normalising a URL during the comparison against existing recipes. This is a tool bug outside this candidate. In its place I checked NDBC manifests in `datasets/` and `staging/`.
- **Minor note (not blocking):** 2007-2009 files use the same header format but are not taken. With 910 samples the family is well sized without them.
