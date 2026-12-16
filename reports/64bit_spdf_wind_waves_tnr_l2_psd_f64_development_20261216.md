# Wind/WAVES TNR Level-2 voltage power spectral density float64 development

## Outcome

Accepted `spdf_wind_waves_tnr_l2_psd_f64` after one repair cycle.

The family holds the calibrated antenna-voltage power spectral density (PSD_V2, V^2/Hz) of the Thermal Noise Receiver on NASA's Wind spacecraft at L1. Each spectrum has 96 log-spaced channels from 4.09 to 250.5 kHz. The material records the quasi-thermal plasma-noise line and type III / type II solar radio bursts. It is the corpus's first Wind/WAVES material and its first electric-antenna radio PSD. Plasma-wave PSD existed before only as the 32-bit EMFISIS search-coil recipe and the 8-bit Voyager PWS DN recipe.

The first review found the bytes sound but the width claim false. The recipe said "0 % float32-exact, so native width, not a widening", while every value is fl(double(float32) x 1e-12). The repair replaced the claim with an accurate disclosure and added a check over every value in both build and verify. The bytes did not change.

## Source and rights

- Source: NASA SPDF CDAWeb `WI_L2_WAV_TNR` daily CDFs (2025 NASA/GSFC reprocessing), read from the public NASA GSFC HelioCloud bucket `gov-nasa-hdrl-data1` (anonymous HTTPS, not requester-pays), prefix `spdf/cdaweb/data/wind/waves/tnr_l2/YYYY/`.
- Pinning: 33 objects in `sources.tsv`, each with size, single-part S3 ETag (MD5) and LastModified. The list's SHA-256 is pinned as `351aa2b1...2470`.
- Download: 211,662,755 bytes of CDFs, plus the license page.
- Versions: 25 v01, 7 v02, 1 v03. The version tracks the parent `.dat` file; every file carries the same two `MODS` entries of the 2025 GSFC code.
- License: CC0-1.0. The NASA Science Data license page says that, unless the file is marked with a restrictive notice, data from NASA-led missions "are licensed as Creative Commons Zero. There are no restrictions on the usage of these data." download.sh fetches and checks the page.
- In-file Rules_of_use: an acknowledgement and bibliography request (PI Karine Issautier), honoured by the manifest citation.
- Caveat: the CDAWeb NotesW.html caveats page timed out from every environment that tried it.

## Shape and conversion

- Natural record: the PSD_V2 zVariable of one UTC-day CDF, emitted whole as one sample (`kept_records x 96`, channel fastest, little-endian float64).
- Reader: a pure-stdlib CDF v3 walk (CDR -> GDR -> zVDR -> VXR -> GZIP CVVR), with exact-size inflate and a contiguity check against MaxRec.
- The stored IBMPC doubles are copied byte-for-byte.
- Day gates: every record has MODE 2 and ANT_A 1, at least 95 % of Epoch intervals fall within 4.405-4.425 s, and at least 95 % of records are valid.
- Record policy: a record is kept only if all 96 values are finite and in (0, 1].
- Excluded variables: BACKGROUND, the int16 MODE/ANT codes, Epoch and FREQUENCY.
- Width: every stored value equals fl(double(f) x 1e-12) for a float32 f. The GSFC writer scaled float32 values in µV^2/Hz into CDF_DOUBLE V^2/Hz. No stored value is float32-exact, so float64 is the publisher's storage and cannot be narrowed without the x1e12 rescale. This matches the precedents `dandi_ibl_bwm_spike_amplitudes_f64` and `openneuro_ds007738_wholehead_cw_fnirs_intensity_f64`. A 32-bit variant of this source would be width-only, not a new family.

## Accepted output

- Pinned days: 33 targets evenly spread over 1995-04-18 .. 2025-12-11, 29 distinct years. Three late-1997..1999 targets had only 7.4 s cadence days and were left out.
- Days skipped by the gates: 0.
- Records: 632,261 of 632,261 kept; 0 fill, zero, negative or out-of-range values.
- Primary samples: 33.
- Primary values: 60,697,056.
- Primary bytes: 485,576,448.
- Sample size: 13.77-15.00 MB (median 14.88 MB, 1,860,480 values).
- Distinct values per sample: 13,127-320,696. The most frequent value holds at most 0.254 % of a sample.
- Dynamic range per sample: 5.46-13.33 decades.
- Width counts:
  - float32-exact as stored: 0 of 60,697,056;
  - fl(float32(x*1e12))*1e-12 == x: 60,697,056 of 60,697,056.
- Strict v2: STRONG.
  - best_bf 7.78, top op `zl.tokenize_numeric_sorted`;
  - transformer gap -21.11 %;
  - nearest family `usgs_nwis_water_temperature_daily` at fdist 0.66;
  - no redundant, sibling, fill or interleave flags.

## Judge checks

- **Gate:** `gate.py` passes with no warnings.
- **verify.sh:** I reran it. It byte-matched all 33 samples against its independent per-record re-derivation and recounted both width counts over every value.
- **Independent decode:** a separate stdlib script, not using the recipe's `cdf3.py`, scanned the raw CDFs for CVVR records and gzip-inflated them. For 1995-04-18 (v01), 2012-10-22 (v03) and 2025-12-11 (v02) the PSD blocks concatenate to the sample byte-for-byte; the only extra block is the excluded 768-byte BACKGROUND variable.
- **Byte inspection (5 days, struct):**
  - channel medians fall smoothly from about 2e-13 to about 5e-16 V^2/Hz with a QTN bump, and the profile is stable across 30 years;
  - the float32 content has full mantissas (geometric trailing-zero counts);
  - per-channel lattices have 94-5,075 distinct values per day and 6,104-6,792 per channel across all days, so these are not widened codes;
  - 0 equal adjacent channels and 0 duplicate spectra within or across days.
- **Homogeneity:**
  - MODE {2}, ANT {0} and ANT_A {1} on every day, and ANT_B {3} on every record;
  - cadence fraction 0.9926-0.9994;
  - v02 and v03 days share the per-channel lattice with neighbouring v01 days (overlap 0.34-0.99, the same as v01-v01 pairs).
- **Rights:** I read the downloaded NASA license page and dumped Rules_of_use and Acknowledgement from 5 files; neither is restrictive. Seven accepted CDAWeb recipes use the same basis.
- **Credentials and network:** no credentials anywhere in the recipe, and no network code in the build or verify path.
- **Novelty:**
  - `novelty.py --terms` matched only this candidate;
  - `--url` crashes on a malformed URL elsewhere in the corpus, so I grepped manifests, the registry and the ledger by hand: no Wind/WAVES material;
  - `--type plasma_wave_spectral_density` returns only the 32-bit EMFISIS and 8-bit Voyager recipes;
  - `--instrument` returns 0.
