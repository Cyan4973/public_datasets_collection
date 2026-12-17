# MMS1 HPCA burst-mode H+ differential flux float64 development

## Outcome

Accepted `cdaweb_mms1_hpca_brst_hplus_flux_f64`. It holds native float64 H+ (proton) differential particle flux from the Hot Plasma Composition Analyzer on Magnetospheric Multiscale spacecraft 1, read from the Level-2 burst-mode ion product, software version v4.1.0.

The family is distinct from the accepted `spdf_mms1_fpi_des_fast_dist_f32`. That recipe holds FPI/DES electron phase-space density at 32 bits. This one holds mass-resolved ion flux from a different instrument: a top-hat electrostatic analyzer followed by a time-of-flight section. It is also distinct from `rbsp_ect_rept_l3_pitch_angle_electron_flux_f64`, which holds relativistic electron flux with no zero-heavy count lattice. This is the first 64-bit plasma velocity-distribution family.

## Source and rights

- Source: NASA SPDF/CDAWeb `mms/mms1/hpca/brst/l2/ion/2017/01/`, read from the public HelioCloud S3 bucket `gov-nasa-hdrl-data1` (anonymous HTTPS, not requester-pays).
- Selection:
  - January 2017 lists 1,277 keys: 1,276 v4.1.0 files and one v4.1.1 file, which is excluded. No burst start time appears in two versions.
  - The v4.1.0 bursts are sorted by start time and every 6th is kept (`i % 6 == 3`): 213 files, 247,148,198 bytes.
  - Each file is pinned in `sources.tsv` by key, size, S3 ETag (MD5) and flux record count. `sources.tsv` itself is pinned by SHA-256.
- License: CC0 1.0.
  - The DataCite record of this exact product, DOI 10.48322/ek80-vc69 (`MMS1_HPCA_BRST_L2_ION`), has rightsList `cc0-1.0` (SPDX).
  - The NASA Science Data license page licenses data from NASA-led missions as Creative Commons Zero.
  - `download.sh` re-fetches and checks both documents.
  - The in-file `Rules_of_use` is "PI determined", which is not a restrictive notice.

## Shape and conversion

Each natural record is one HPCA burst file. A sample is that file's complete `mms1_hpca_hplus_flux` zVariable, which is CDF_REAL8 [16 polar anodes][63 energy steps] per 0.625 s sweep. The file is row-major, so in C order each sample is `[sweep][anode][energy]` with energy varying fastest. The conversion inflates the gzip blocks and copies the stored little-endian IEEE-754 binary64 bytes unchanged.

Records are kept only in one instrument configuration:
- H+ data quality 2;
- science mode 2;
- sweep table 3;
- all three decimation factors 1.

The 63-step energy table, 1.355 eV to 37,593.1 eV, is pinned by SHA-256 and must match in every file. A record is dropped whole if it contains FILLVAL (-1e31), NaN, inf, a negative value or a value above VALIDMAX (1e9). No record was dropped for any of these reasons among the 38,616 records. Exact 0.0 means a bin with no counts and is kept.

A burst is skipped if more than 80% of its values are zero. This removed 40 near-empty bursts, with zero fractions 0.802 to 0.996. All skips are recorded in `ingest_stats.json`.

Excluded:
- phase-space density, a deterministic rescaling of the flux;
- He+, He++ and O+ flux and PSD;
- Epoch, angle and energy tables, magnetic-field averages and configuration variables.

## Accepted output

- Pinned source files: 213, totalling 247,148,198 bytes.
- Bursts emitted: 173. Skipped: 40, all for the zero rule.
- Primary bytes: 254,128,896.
- Primary values: 31,766,112, in 31,514 sweeps.
- Samples: 47 to 448 sweeps each (median 192), 379,008 to 3,612,672 bytes (median 1,548,288).
- Zero fraction: 0.604 overall, 0.25 to 0.80 per sample.
- Positive values: 28.75 to 1.68e7.
- Float32 exactness: none of the 12,568,146 nonzero values is float32-exact.
- Coverage: 30 distinct days of January 2017. Selected bursts are at least 440 s apart.
- Strict v2: STRONG.
  - Nearest family: `rbsp_ect_rept_l3_pitch_angle_electron_flux_f64`, at fdist 0.410, d_bf 0.469 and c_top3 0.556.
  - Best OpenZL ratio: 4.21 (`zl.sparse_num`). Transformer gap: -2.8%.
  - No redundant series, sibling clones, fill warnings or interleave warnings.

## Judge checks

- `gate.py staging/cdaweb_mms1_hpca_brst_hplus_flux_f64`: PASS, no warnings.
- `bash verify.sh`: re-run by me. It passed with 173 samples and 254,128,896 bytes, every one byte-compared against an independent CDF walk that does not import the build modules.
- Local-only builds: `build.sh` and `verify.sh` read only `.data/downloads`. The only network access is curl in `download.sh` and in the author-time `discover.sh`. No credentials appear in any script.
- Bytes, inspected with stdlib `array`/`struct` on 5 samples spread across the month:
  - There are no negatives, NaN or inf.
  - None of 357,903 nonzero values is float32-exact.
  - Within one (anode, energy) bin, the ratios to the bin's smallest value cluster near integers with offsets of 1e-4 to 1e-2. This is the expected counts-times-calibration structure, so the values are real doubles, not widened integers or float32.
  - With energy taken as the fastest axis, the energy spectra are smooth: zeros at low steps, a peak in the middle steps. The 16 anodes show similar fill. Both confirm the axis order.
  - Every record within a sample is distinct.
- Rights: I read the fetched DataCite JSON (titles and SPDX cc0-1.0 rightsList with the CC0 legalcode URI) and the NASA license page text. I also read the in-file global attributes of one burst file.
- Novelty: novelty.py, run from a scratch copy patched only to skip a malformed URL in another recipe that crashes the stock tool, finds no HPCA match in recipes, the registry, the ledger, the downstream corpus or the downstream registry. URL matches are only the shared SPDF/HDRL archive. The same-type family is the 32-bit FPI electron PSD; the same-archive 64-bit family is REPT electron flux.
- Caveats, all accepted as documented:
  - The data covers one month, one spacecraft and one instrument mode.
  - Selection is deterministic (every 6th burst) rather than by physical regime.
  - The 80% zero skip deliberately favours denser plasma intervals.
  - The global mode share of 0.79 is the genuine zero share from counting statistics, not fill.
