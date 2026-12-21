# NOAA GFS-Wave (WAVEWATCH III) station 2-D wave spectra, float32: development report

## Outcome

Accepted `noaa_gfswave_ww3_station_2d_spectra_f32`. The recipe takes modelled 2-D directional wave variance density E(f,θ) from the operational NCEP GFS-Wave model (WAVEWATCH III multi-grid, GFSv16 package). The source is the per-station spectral point-output files on the NOAA NODD bucket `noaa-gfs-bdp-pds`.

The family differs from the existing ocean-wave material in the corpus:
- `noaa_ndbc_wave_spectral_density_f64` holds observed 1-D buoy spectra at 64 bits, as 2-decimal fixed-point text.
- `noaa_ndbc_swdir_wave_direction_alpha1_u16` holds a measured mean-direction parameter.
- `noaa_ndfd_conus_marine_wave_height_decimetre_u8` holds forecast significant-wave-height grids.

This recipe keeps the full modelled directional spectrum cube: frequency × direction × forecast hour.

## Source and rights

- Source: `https://noaa-gfs-bdp-pds.s3.amazonaws.com/gfs.YYYYMMDD/HH/wave/station/bulls.tHHz/gfswave.<station>.spec`
- Pinning: 61 objects, each exactly 7,753,730 bytes, with the S3 single-part ETag (MD5) pinned per file. Each file also must have:
  - a 985-byte header whose sha256 is `fec718980cfcd0e2b106f566fa975a7dae50f5f97bb99af5ce6344c0befcf40f`;
  - its first time line at the cycle time;
  - its station line naming the pinned station.
- Download size: 472,977,530 bytes (61 × 7,753,730).
- License: the NOAA NODD terms from the AWS Open Data Registry entry for `noaa-gfs-bdp-pds`. The text reads "open to the public and can be used as desired"; attribution is requested; endorsement may not be implied; modified data may not be presented as unaltered. The terms apply to the whole bucket. The data is also U.S. federal government work.

## Shape and conversion

Each natural record is one station-cycle `.spec` file, which holds 385 hourly spectra (forecast hours 0-384). Each spectrum is 36 direction rows of 50 frequencies (0.035-0.964 Hz), with frequency fastest.

The conversion:
- Each `0.dddE±xx` token is parsed with `float()` and rounded once to IEEE-754 float32, then written little-endian in native file order.
- Three significant digits survive float32 exactly. Verify checks this for every value.
- Not emitted: the tag line, the frequency and direction tables, the time lines and the station lines (lat, lon, depth, wind, current). The station line is skipped whole and never tokenized.
- Nothing is transposed, normalized or log-transformed.
- The 0-180 h coastal point files, the `.bull`/`.cbull` bulletins and GEFS-wave are not used.

Exact zeros (`0.000E+00`) are real values and are kept: 7,265 in total, mostly at the sheltered stations LAGOS and 42002. No file was degenerate, so none was excluded.

## Accepted output

- Source files validated: 61. Excluded: 0.
- Primary samples: 61, from 61 distinct stations, 55 distinct cycles and all four cycle hours, 2021-06-01..2025-12-15.
- Stations by basin:

  | Basin | Stations |
  |---|---|
  | NW Atlantic | 13 |
  | NE Pacific | 10 |
  | Central Pacific/Hawaii | 7 |
  | S Pacific | 6 |
  | Caribbean | 5 |
  | S Atlantic/Africa | 5 |
  | Gulf of Mexico | 4 |
  | W Pacific | 4 |
  | NE Atlantic/North Sea | 4 |
  | Indian Ocean | 3 |

- Values per sample: 693,000 (385 × 36 × 50), so 2,772,000 bytes per sample.
- Primary values: 42,273,000.
- Primary bytes: 169,092,000.
- Distinct values per sample: 15,000-25,193. Largest top-value share: 0.68%.
- Value range: 0 to 244 m²/Hz/rad. The largest value is at station 41048, 2025-08-15 12z. Positive values reach down to about 1e-37.
- Strict v2: verdict OK. Own best bf 3.05 (`zl.tokenize_numeric_sorted`); production gap −1.87%. Nearest family is `spdf_rbspa_emfisis_wfr_bfield_psd_f32` at fdist 0.286, d_bf 0.27, not a clone. No fill, sibling-clone or interleave warnings.

## Judge checks

- **Gate:** `tools/autocollect/gate.py` passed with no warnings.
- **Verify:** I ran `verify.sh` myself; it passed (61 samples, 42,273,000 values, 169,092,000 bytes). The verifier is an independent fixed-width byte-cursor parser. It checks byte equality, the 3-digit round trip of every value, the MD5 and sha256, index fields and manifest totals. `build.sh` reads only local files.
- **Raw text:** I read the source text directly. The header is `'WAVEWATCH III SPECTRA' 50 36 1`, the frequency and direction tables follow, the station line shows run-together lat/lon (`52.70-154.98`), and values sit 7 per line in 11-character fields.
- **Bytes:** I inspected 6 samples with `struct`.
  - There are no negative values.
  - The exponent byte takes 70-80 distinct values and the low byte all 256, so the width is honest. The decade span cannot fit in 16 bits without loss.
  - All 385 blocks are unique in each sample, and no two samples share a sha256.
- **Physics:** significant wave height Hs = 4·sqrt(∑E·df·dθ) is 0.43-6.26 m across all samples, which confirms m²/Hz/rad. The claimed axis order gives a smooth peaked 1-D spectrum; the transposed order is about 2× rougher.
- **Homogeneity across GFS v16.3.0 (2022-11-29):** the change notice URL returned 404. Empirically the 24 earlier and 37 later samples have the same distribution: median exponent byte 115.5 vs 115, sub-1e-10 fraction 0.121 vs 0.107, median distinct values 17.7k vs 17.3k. Format, header and grid are byte-identical.
- **Rights:** I fetched the open-data-registry YAML and confirmed that the License field applies to the whole bucket. No credentials or personal data.
- **Novelty:**
  - Term search finds only the NDBC 1-D spectra (f64) and the related NDBC/NDFD/CDIP wave families, all at other widths or other quantities.
  - The `--type`, `--instrument` and `--archive` searches each return 0 families.
  - `novelty.py --url` crashes with ValueError 'Invalid IPv6 URL' on an existing recipe URL (a tool bug). A manual grep of `datasets/`, the registry and the ledger finds no GFS, GFS-Wave or WW3 recipe.
- **Documentation nit, not blocking:** the manifest `semantic_meaning` says values are "positive" and span "roughly 1e-24 to 1e2". The realized output includes 7,265 kept exact zeros, which `missing_value_policy` documents, and positive values reach down to about 1e-37.
- **Builder summary nit:** the builder's per-sample distinct-value range (15,171-22,945) and top share (≤0.28%) are slightly off. The index gives 15,000-25,193 and 0.68%. The manifest totals are exact.
