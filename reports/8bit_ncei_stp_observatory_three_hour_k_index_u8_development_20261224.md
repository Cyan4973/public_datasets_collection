# NOAA NCEI observatory three-hour K index uint8 development

## Outcome

Accepted `ncei_stp_observatory_three_hour_k_index_u8`. It collects the native single-digit (0-9) three-hour-range K index of individual geomagnetic observatories, exactly as each observatory reported it. The source is the NOAA NCEI (formerly NGDC / WDC-A for Solar-Terrestrial Physics) `RELATED_INDICES/K_INDICES` archive.

This is the first geomagnetic activity index in the local or downstream corpus. The existing geomagnetic families are field-component magnetometer series: USGS minute f32, EarthScope MT i32 and GRACE-FO FGM f64. The K index is a different quantity: a quasi-logarithmic ordinal code for the 3-hour disturbance range relative to a quiet-day curve, eight values per UT day. The only related ledger entry is `gfz_kp_hp30_geomagnetic_index_thirds_codes_u8`, which was screened out. It was a single global planetary series stored as a local x3 remap; this recipe has 20 independent observatories with native digits.

## Source and rights

- Source: `https://www.ngdc.noaa.gov/stp/space-weather/geomagnetic-data/INDICES/RELATED_INDICES/K_INDICES/`, an Apache listing of 38 file entries.
- Used: 24 files, 6,109,146 bytes, pinned by name, size and SHA-256 in `scripts/pinned_files.tsv`.
  - 19 multi-year observatory files: Barrow, Boulder, Canberra, College, Fredericksburg, Gnangara, Guam, Hermanus, Honolulu, Kakioka, Kanoya, Kerguelen, Lunping, Mawson, Newport, Port Moresby, San Juan, Sitka, Tucson.
  - 5 yearly Nagycenk files, 1994-1998.
- Not used: 13 short 2002 monthly snippets in other layouts (chambon*, lovo*, kakioka200201, kanoya, memambetsu), each under 1,000 values.
- Layout reference: the pinned `indices.doc` gives `OBS YYMMDD K1 K2 K3 K4 K5 K6 K7 K8 SUM AK`.
- Rights: the NCEI ISO 19115-2 record `gov.noaa.ngdc.stp.indices:G00590` ("K Indices of Magnetic Activity Relative to an assumed Quiet-day for each 3-Hour Period") states "Use Constraints: None" and "Access Constraints: No Constraints". Its distribution link is the legacy FTP path of this same directory. `download.sh` re-checks both strings on every run. This is the same basis as the accepted `ncei_idd_ionosonde_hourly_critical_frequency_u8`.

## Shape and conversion

Each natural record is one archived observatory file, and each sample is the K1..K8 digits of every complete day in stored (time) order.

**Spaced files.** K is read only from fixed columns 12, 14, ..., 26, and the separator columns must be blank, so the derived SUM and AK columns can never leak in.

- Line lengths other than 10 (a label-only day) or 34 characters are fatal, as is non-blank text beyond column 34.
- Days with any blank K slot are dropped whole: 2,304 blank days and 1,085 partial days.
- 365 exact repeated lines are dropped. Mawson's file contains its 1975 block twice, verbatim.
- 2 misaligned `****` rows (Kakioka, Kanoya) and 1 corrupted OBS code (Port Moresby) are dropped.
- All drops are counted per sample in the index.

**Packed Nagycenk files.** Every line must match `YYMMDD  KKKKKKKK  SS`, with exactly one line per day of the calendar year.

**Output.** Each digit is written as `ord(c) - 48` into one uint8, with no remap, scaling or fill. Build and verify both fail on any value above 9 and on degenerate series.

## Accepted output

- Primary series: `k_index_u8` (role primary, native_numeric, uint8)
- Samples: 24 (20 observatories)
- Values / bytes: 1,378,752, from 172,344 complete days
- Minimum sample: 2,920 values (Nagycenk yearly files)
- Median sample: 50,840 values
- Maximum sample: 126,528 values (Honolulu 1947-1990)
- Aggregate histogram for K = 0..9: 147,522 / 318,785 / 386,228 / 293,710 / 135,233 / 63,563 / 24,384 / 7,535 / 1,422 / 370
- Aggregate H0: 2.51 bits; per sample 2.19 (Lunping) to 2.77 (College, Mawson)
- Aggregate SHA-256 of the samples concatenated in index order: `12d64940a2a95ad2d9aa726e2f33872bca955819992397c59f68eede8e177fc1`
- Strict v2: OK
  - best_bf 3.744, top operation `zl.delta_int`, gap -3.74%, mode share 0.32.
  - Nearest family: `cern_opendata_atlas_jetset_track_silicon_hit_counts_u8` (fdist 0.1005, d_bf 0.085, c_top3 0.21), not a clone.
  - No redundant series, sibling-clone, fill or interleave warnings.

## Judge checks

- **Gate:** `gate.py` PASS with no warnings. I re-ran `verify.sh`: VERIFY OK, a byte-exact independent regex re-derivation matching sha256, histograms, drop counts and manifest totals.
- **build.sh:** reads only pinned local files.
- **Bytes**, inspected for all 24 samples with stdlib Python:
  - Values are 0..9 and every sample is a whole number of days.
  - The average K per 3-h slot follows station local time. College peaks at 09-15 UT, about local magnetic midnight in Alaska; Mawson peaks at 21-03 UT.
  - Lag-1 autocorrelation is about 0.65, and lag-216 (27-day solar rotation) is 0.10-0.40.
  - Nagycenk means fall to 1.55 at the 1996-97 solar minimum.
- **Column alignment:** the source SUM column agrees with the parsed K sum on more than 99% of days in 18 of 19 spaced files. San Juan's 355 mismatches come from a SUM column stored in thirds (3x) during its first year; AK is consistent with the K digits.
- **Duplicates:** comparing all station pairs by date, the highest share of identical days is 0.141 (Kakioka vs Kanoya, two nearby JMA stations), so no sample is a near-duplicate. The Mawson 1975 block (730 lines) is a verbatim double, and dropping the 365 repeats is correct.
- **Rights:** I read the downloaded G00590 XML myself. The constraint strings are present, and the record's distribution URL is this directory.
- **Novelty:**
  - Terms, type, instrument and archive searches find no K or Kp index locally or downstream.
  - `novelty.py --url` crashed with `ValueError: Invalid IPv6 URL` on some existing corpus URL, a tooling defect to fix separately. I grepped every manifest for the `ngdc.noaa.gov` host instead, and none uses `geomagnetic-data/INDICES`.
- **Volume:** small (1.38 MB), but it is the whole long-span population of the source, multi-entity, and well above the floors. It is in line with accepted u8 families such as `mendeley_tumosan_81110_...` (1.78 MB) and `movebank_jfpetrel_intigeo_wet_count_u8` (1.44 MB). The Nagycenk yearly files stay separate natural records and are not concatenated.
