# Van Allen Probes RBSP-A REPT L3 pitch-angle electron flux float64 development

## Outcome

Accepted `rbsp_ect_rept_l3_pitch_angle_electron_flux_f64`: the native IEEE-754 float64 FEDU variable of the RBSP-ECT SOC Level-3 "sectors" release-03 product. FEDU is the unidirectional differential flux of relativistic radiation-belt electrons (cm-2 s-1 sr-1 MeV-1), measured by REPT on Van Allen Probe A. One sample is one UTC day of complete spin records, each a 17 pitch-angle x 12 energy grid stored energy-fastest.

This is the corpus's first energetic charged-particle flux family at any width. The nearest existing space-physics families measure other quantities: ICON IVM ion drift f64, STEREO-A MAG f32 and GOES-16 XRS photon flux f32. The driver's zlsim gate measured breadth OK; the nearest family is `zenodo_calochallenge_showers_f64` at distance 0.0878.

## Source and rights

- Source: NASA GSFC HelioCloud public bucket `gov-nasa-hdrl-data1`, prefix `spdf/cdaweb/data/rbsp/rbspa/l3/ect/rept/sectors/rel03/`. This is the SPDF/CDAWeb mirror, accessed by anonymous HTTPS and not requester-pays. The prefix holds 2,595 daily CDFs, 2012-09-01..2019-10-14.
- Selection: of the 2,473 daily keys dated 2013-01-01 or later, `discover.sh` takes indexes floor((2k+1)*2473/100) for k = 0..49, giving 50 days from 2013-01-25 to 2019-09-20.
  - `sources.tsv` (SHA-256 `837338beccf53277dcd4188b492be33992cd7bc0216a3ab046cb1e5c6c42cc30`) pins size, single-part ETag (MD5) and LastModified for each key.
  - Versions: 24 v5.0.0, 3 v5.0.1, 1 v5.0.2, 4 v5.2.0, 17 v5.3.0, 1 v5.4.0. All 50 report software 4.0.0 and run `REPT_L2_to_L3_v4`.
- License: CC0-1.0 under the NASA Science Data license page. It says data from NASA-led missions "are licensed as Creative Commons Zero. There are no restrictions on the usage of these data" unless the file is marked with a restrictive notice; `download.sh` re-checks the page live.
  - Every file carries `Project = LWS>Living With a Star` and an Acknowledgement citing NASA Prime Contract NAS5-01072.
  - data.gov lists the sibling REPT L2 rel03 series as `usa.gov/government-works`, public access.
  - Caveat: the in-file `Rules_of_use` only points to `http://www.rbsp-ect.lanl.gov/DataProductsUsage.php`. That page, the NMC mirror and `rbspgway.jhuapl.edu/data_policy` all returned 503 during review, and Wayback has no snapshot. The pointer is treated as a usage-guideline reference rather than a restrictive notice, as for the accepted ICON and STEREO recipes.

## Shape and conversion

- Decode: pure-stdlib CDF v3 reader (IBMPC little-endian, row-major). It walks CDR -> GDR -> zVDR chain -> FEDU (CDF_DOUBLE, dims [17,12], GZIP) -> recursive VXR tree -> about 190 CVVRs. Each CVVR inflates to exactly (last-first+1) x 204 doubles, and the record stream is truncated to MaxRec+1.
- Only the 16 KiB blocks the parser walks are range-fetched, each 206 response checked against the pinned size and ETag. One complete control file (2014-07-26) cross-checks the range path.
- Missing values: FILLVAL -1e31 marks pitch-angle bins the spin did not sample. Fill is always complete 12-energy rows at symmetric edge bins (0/16, 0-1/15-16, ...); there are no partial rows. Any spin containing fill is dropped whole, so every emitted record is a complete [17,12] grid and no value is substituted.
  - Six pinned days have fill in every spin and produce no sample: 2015-05-19, 2015-07-09, 2017-05-31, 2017-07-19, 2019-06-13 and 2019-08-01. They are recorded in `ingest_stats.json` and re-derived by `verify.sh`.
  - Kept spins come in long contiguous runs (median run 26-154 spins, max up to about 1,900 in the days inspected).
  - The policy favours full-pitch-coverage geometries and discards 35,594,244 real values. It was accepted because it yields a sentinel-free fixed grid of unmodified native values, and drop-the-fill policies have precedent (STEREO MAG, ICON IVM).
- Exact 0.0 means no counts in that spin and bin. Zeros are kept and no energy channel is cut.
- Excluded variables: FPDU, FEDU_0to180/180to360, the Unbinned grids, ephemeris and Epoch.

## Accepted output

- Pinned days: 50; samples: 44 (2013: 7, 2014: 8, 2015: 5, 2016: 7, 2017: 6, 2018: 7, 2019: 4)
- Spin records: 115,595 kept of 347,741 on emitted days (33.24%); 11,763,540 fill values and 35,594,244 real values were dropped with their spins
- Primary values: 23,581,380
- Primary bytes: 188,651,040
- Minimum sample: 30,600 values (2019-09-20, 150 of 8,103 spins)
- Median sample: 524,586 values
- Maximum sample: 960,636 values (2014-01-09, 4,709 of 7,897 spins)
- Value range: 0 to 6,701,860.67 (2015-10-15); zero fraction 42.5-78.2% per sample, 55.8% overall
- Transfer: 296,641,826 bytes (258,932,736 range runs + 37,709,090 control file), against 2,533,684,545 bytes for the 50 whole objects
- Concatenated sample SHA-256, in path order: `ad8e7649ece0e96350ceabb7bd6839e4a1185fc0d2aeeaff249fd372bfc7b0f8`

## Judge checks

- `python3 tools/autocollect/gate.py staging/rbsp_ect_rept_l3_pitch_angle_electron_flux_f64`: PASS, no warnings.
- `bash staging/.../verify.sh` (run by the judge): exit 0. The self-test passes, all 44 samples match an independent re-derivation byte for byte, every index field is recomputed, all 7 years are present, and the control whole-file decode equals the range decode.
- `build.sh` reads only cached block runs (SparseSource raises MissingRange instead of fetching). No credentials appear in any script.
- Struct sweep of all 44 samples: no NaN, inf, negative or fill values. 0 float32-exact and 0 integer-valued nonzeros in 6 inspected samples; low byte takes 256 distinct values. Per-channel medians and single-count floors fall steeply with energy, as expected for belt spectra.
- Full FEDU decode of 5 days (including skipped 2015-05-19 and 2019-06-13) confirmed the whole-row edge-bin fill structure and the run structure of kept spins.
- `novelty.py` (`--url`, `--terms`, `--type/--instrument/--archive`, `--vocabulary`) and a downstream directory scan found no energetic-particle-flux family at any width.
- Rights: the NASA license text was read from the cached page and the data.gov L2 entry was fetched. The LANL, NMC and JHUAPL policy pages were unreachable (503).
- Non-blocking documentation nits:
  - README "Value character" and manifest `semantic_meaning` say nonzero values reach about 1e6; the realized max is 6.7e6.
  - The probe figure of "70-85% distinct" is lower in the realized build: the minimum is 56.6%.
