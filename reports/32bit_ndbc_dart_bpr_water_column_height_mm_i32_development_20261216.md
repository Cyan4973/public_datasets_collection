# NOAA NDBC DART BPR water-column height int32 development

## Outcome

`ndbc_dart_bpr_water_column_height_mm_i32` is accepted. It holds the 15-minute standard-mode (T=1) water-column heights from the DART bottom pressure recorders in the NOAA NDBC historical archive. Each sample is one station-year file, stored as exact 1 mm fixed-point little-endian int32.

This is the first DART/tsunameter family in the corpus. Seafloor bottom pressure was previously present only as the single-site, 20 Hz, psia, float64 OOI Axial BOTPT recipe. Coastal water-level families (CO-OPS, STOFS) are all float64. Strict v2 rates the series OK: nearest family `nasa_pds_mer_mb_edr_moessbauer_spectra_i32` at fdist 0.204, best_bf 6.47 via `zl.delta_int`, transformer gap +4.49%.

The recipe passed in the second cycle. Cycle 1 asked for four repairs, all now made:
- an off-year rule that removes a misfiled Dec 2007 block from 46407t2009;
- realized-scope text;
- README accuracy;
- partner-ownership license notes.

## Source and rights

- Source: https://www.ndbc.noaa.gov/data/historical/dart/, `<station>t<year>.txt.gz`. The 2026-12-16 listing had 1,175 files.
- Pinned: 1,149 files from 107 stations, 144,770,312 bytes. `sources.tsv` records the exact HEAD size and the ETag of each file. The 26 test-buoy files (`dartp`..`dartu`, ~11 m water column) are excluded.
- License: U.S. Government public domain. NDBC is an NWS office, and https://www.weather.gov/disclaimer says "The information on National Weather Service (NWS) Web pages are in the public domain, unless specifically noted otherwise". The accepted NDBC stdmet, spectral-density and swdir recipes use the same basis. The partner-owned stations (BoM, SHOA, NIOT, NZ, Galapagos) carry only "Owned and maintained by ..." on their NDBC pages, with no contrary notice; the manifest discloses this.

## Shape and conversion

- Natural record: one station-year file. Only rows with T=1 are kept, in file order.
- HEIGHT must match `^-?\d{1,5}\.\d{3}$`. Deleting the decimal point gives the exact integer in mm, with no float step.
- Rows dropped, in order:
  - sentinels `9999.000`/`99999.000`: 4,731,134
  - values outside 100-8000 m: 3,369
  - off-year rows (year field differs from the file year): 4,126, all in 46407t2009 (two copies of a 2007 block that duplicates 46407t2007)
  - duplicate timestamps, first valid value wins: 261,762, mostly verbatim re-sent month blocks
- T=2/T=3 event-mode rows excluded: 1,364,315.
- Files skipped:
  - 61 with fewer than 1,000 values
  - 6 with interleaved deployments (10 or more persistent >5 m level switches)
  - Every emitted file has 0-5 switches (905/164/7/3/2/1).
- Seven downloaded stations publish only sentinel T=1 rows and yield no sample.

## Accepted output

- Source files: 1,149. Emitted: 1,082. Skipped: 67.
- Stations realized: 100. Years: 2003-2025.
- Primary values: 27,543,791
- Primary bytes: 110,175,164
- Minimum / median / maximum sample: 1,161 / 28,606.5 / 35,136 values
- Global value range: 104,547 mm (a published spike in 55015t2011) to 6,194,762 mm (station 54401)
- 46407t2009 after the fix: 34,584 values, 1 level switch (a redeployment on 2009-05-28 after a 21 h gap), 0 backward timestamps

## Judge checks

- **Gate.** `gate.py` passes with no warnings.
- **Verify.** I ran `verify.sh` myself (89 s): verify_ok with byte-identical re-derivation by a separately written parser. It matches the index fields, including the off-year, backward and switch counts, finds strictly increasing timestamps in every sample, and agrees with the manifest totals.
- **Bytes.** I decoded 7 samples with `struct '<i'`. They are smooth tidal series on abyssal offsets.
  - All 27.5 M values lie between 2^16 and 2^24, so int32 is honest, not widened.
  - |delta| distribution: 1.1% are 0, 20% are 1-10 mm, 52% are 11-50 mm, 26% are 51-200 mm.
  - Mode share is at most 0.6% per sample.
- **Duplicates.** A content-anchored 32-value window scan over all samples found zero cross-file duplicates. The largest sample equals one leap year at 15-minute cadence.
- **Source rows.** I read the 46407t2009 source myself: 5,760 off-year rows, 4,126 of them valid, which accounts for the 4,126 count.
- **Rights.** I read the saved disclaimer copy for the public-domain sentence. No credentials or network code appear in build or verify.
- **Novelty.** `novelty.py --terms` and the type/instrument/archive query find only the 64-bit OOI BOTPT family. The URL mode crashes on an unrelated corpus URL, so I checked by grep instead, with the same result.
- **Minor, non-blocking.** The README and manifest describe depths as "about 1.5-5.9 km". 24 samples have medians above 5.9 km, up to 6.19 km at 54401. The text is approximate, not a scope claim.
