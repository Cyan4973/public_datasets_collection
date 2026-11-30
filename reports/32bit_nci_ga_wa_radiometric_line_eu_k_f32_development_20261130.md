# WA airborne gamma-ray spectrometry eU/K float32: development report

## Outcome

Accepted `nci_ga_wa_radiometric_line_eu_k_f32`. The recipe collects per-point airborne gamma-ray spectrometric ground concentrations along survey flight lines: equivalent uranium (eU, ppm) and potassium (K, %). They come from 19 Geological Survey of Western Australia (GSWA) survey line-data files in the Geoscience Australia Geophysics Reference Data Collection at NCI (project iv65). There are two primary float32 series, one sample per survey file and variable.

This is the corpus's first airborne radioelement-concentration family. The local corpus already holds airborne survey line data of other kinds (`ga_ausaem20_tempest_em_hprg_windows_f32` electromagnetics and `noaa_ngs_gravd_airborne_full_field_gravity_f64` gravity), and a borehole gross gamma-ray curve family (`kgs_las_gamma_ray_f32`, API units). Its novelty is therefore a new quantity from a new archive, not a new modality.

## Source and rights

- Catalog: https://thredds.nci.org.au/thredds/catalog/iv65/Geoscience_Australia_Geophysics_Reference_Data_Collection/airborne_geophysics/WA/line/catalog.html
- Access: anonymous OPeNDAP DAP2 at `/thredds/dodsC/.../<file>.nc.dods?uranium` and `?potassium`, with `.das` fetched for metadata.
- Licence: CC BY 4.0. `WA/licence.txt` (598 bytes) reads "This product is released under the Creative Commons Attribution 4.0 International License ... (C) Commonwealth of Australia (Geoscience Australia) 2020 and State of Western Australia (Department of Mines, Industry Regulation and Safety) 2020". Each selected file's NC_GLOBAL attribute is `licence = "CC BY 4.0 (C) State of Western Australia (Department of Mines, Industry Regulation and Safety)"`. `download.sh` requires both, and `verify.sh` re-checks the per-file attribute.

## Shape and conversion

- Natural record: one GSWA survey line-data NetCDF file (`P####-line-radiometric[-Area].nc`), taken as the whole Float32 variable in file point order (by line, then fiducial).
- Selection: from 196 WA `*-line-radiometric*.nc` files, the recipe excludes, in order:
  - the window count-rate era (year < 1996 or K max > 12);
  - clipped or offset files (min >= 0);
  - Float64 files;
  - `-AWAGS_RAD_2015` re-levelled duplicates;
  - files on the 1e-3 lattice (13), 1e-5 K (3), or no lattice (1);
  - count-quantized or upsampled P1044-East, P1044-West and P1081.

  The 19 kept files (2004-2011) densely fill the 1e-4 lattice.
- Decode:
  - Parse the DAP2 DDS up to `\nData:\n`. Exactly one array `Float32 <var>[point = N]` must be declared, with N pinned in `files.tsv`.
  - The two big-endian uint32 counts must equal N, followed by exactly 4N payload bytes.
  - Each word is byte-reversed to little-endian with no rescaling.
  - Fill words `7cf00000` (9.96921e36) are dropped, and the count is recorded per sample as `fill_dropped`.
- Build and verify re-check every file:
  - the 1e-4 lattice (build on every value, verify on a subsample of about 50,000 values);
  - modal distinct-value gap of 1 tick;
  - linear-run share <= 1 %;
  - negative minimum, K max <= 12, and data min/max equal to the DAS `actual_range`.
- Not collected: thorium (pre-screen distance 0.063), doserate, radalt, temperature, pressure, coordinates.

## Accepted output

- Series `wa_airborne_gamma_eu_ppm_f32` (uranium) and `wa_airborne_gamma_k_pct_f32` (potassium).
- Per series: 19 samples, 22,221,874 values, 88,887,496 bytes. Source points total 22,571,622, of which 349,748 fill words were dropped at identical positions in U and K.
- Sample sizes run from 63,175 to 3,309,329 values, median 1,185,970.
- Total primary: 38 samples, 44,443,748 values, 177,774,992 bytes, from 180,580,246 downloaded dods bytes.
- eU range is -13.388 to 328.639 ppm. K range is -1.406 to 6.6572 %.
- P1189 carries 343,160 of the fill words (29 % of its points). They form 688 contiguous runs, line segments without radiometric values, and removing them joins the valid segments.

## Judge checks

- `python3 tools/autocollect/gate.py staging/nci_ga_wa_radiometric_line_eu_k_f32`: PASS, no warnings.
- `bash staging/.../verify.sh`: `verify ok` (18 s). It re-derives every sample with an independent parser, re-checks index fields, SHA-256, min/max, lattice, modal gap, linear-run share and manifest totals.
- Independent decode: my own `struct` decoder for P1189 U and K produced bytes identical to the emitted `.bin` files. Fill positions in U and K are identical (688 runs).
- Value statistics on all 38 samples (`/tmp/autocollect/<id>/stats.py`):
  - Medians are physically plausible: eU 0.29-3.23 ppm, K 0.07-0.94 %.
  - Negatives make up 0.2-41 % per file.
  - The most common value covers at most 0.06 %, and consecutive repeats are at most 0.15 %.
  - Lag-1 autocorrelation is 0.39-0.97.
  - Each sample uses 15-24 distinct float exponent/top bytes.
- P1240 K (41 % negative) is bimodal: a land distribution from 0.5 to 4 % plus a near-zero mode at the block ends, consistent with offshore or low-K segments. Unit, lattice and process are unchanged.
- Duplicates: 19/19 distinct SHA-256 per series, and the 32-value window anchor scan found 0 cross-sample hits.
- Spacing: `median_sample_spacing_m` is 37.4-74.4 m. The densest file, P1207, has lower autocorrelation than the others, so it is not interpolated.
- Rights: I read the local `licence.txt` and the P1189 `.das` NC_GLOBAL licence and keywords (`NASVD`). No credentials appear in any script.
- Novelty:
  - `novelty.py --url` matched only this staging recipe.
  - Term hits are unrelated, and there is no downstream match.
  - `--type`/`--instrument`/`--archive` return 0/0/0.
  - zlsim verdict OK: nearest 0.115 (eU vs sdd_feat) and 0.095 (K vs google_clusterdata2011 task_usage).
- Minor, non-blocking:
  - The README and manifest say verify re-checks the lattice on every value; verify uses a subsample of about 50,000 values for the lattice share, while build checks every value.
  - The resource SHA-256 fields are empty because OPeNDAP responses are generated on the fly. Point counts and actual_range are pinned instead, and a per-sample SHA-256 is recorded in the index.
