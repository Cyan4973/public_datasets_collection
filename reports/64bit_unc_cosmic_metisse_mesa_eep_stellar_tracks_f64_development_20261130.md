# COSMIC-METISSE MESA EEP stellar-evolution tracks float64 development

## Outcome

Accepted `unc_cosmic_metisse_mesa_eep_stellar_tracks_f64` from the immutable UNC Dataverse deposit of Maclean et al. (2026).

The deposit holds MESA r24081 stellar-evolution tracks, resampled onto MIST-format equivalent evolutionary points (EEPs) for the COSMIC-METISSE binary population-synthesis code. This is the first stellar-evolution model output in the corpus at any width.

The nearest existing material is a different family of multivariate simulator-state tables (robomimic MuJoCo states, f64). zlsim measured the nearest distance at 0.063–0.099, giving the verdict OK.

## Source and rights

- Source: UNC Dataverse doi:10.15139/S3/XXQBXM, version 2.1, released 2026-07-11.
- File: `Standard.tar.gz`, datafile 7561809.
  - Compressed bytes: 894,820,552.
  - Published MD5: `cd9f76a6c70afd14eea061ea54605119`.
  - SHA-256: `4d3f464ee98329417e5079aea13144ce95128120f01e0061d75d53d3dfb91d8a`.
- License: CC0 1.0.
  - Set at dataset level (`latestVersion.license.rightsIdentifier = CC0-1.0`) and covers all five files.
  - No file is restricted.
  - The authors request citation, but it is not a license condition.
  - `download.sh` re-checks the license, file id, size and MD5 on every run.
- Only the Standard physics variant is used. The NewCBM, NewWinds and NewWindsAndNewCBM tarballs are never fetched.

## Shape and conversion

Each natural record is one `<mass*1e4>_history.data.eep` file: one star at one initial mass and one metallicity. Its table has `N_pts` EEP rows by 48 MESA history columns:
- star_age and star_mass
- mdot
- He and CO core masses and radii
- log L, LH, LHe and Lgrav
- log Teff, R and g
- wind velocity
- 12 surface abundances and 8 central abundances
- log central T and Rho
- degeneracy, omega and gamma
- convective core and envelope
- moment of inertia and binding energy
- dynamic, Kelvin-Helmholtz and mdot timescales

Values are printed as 17-significant-digit E-format doubles, so `float(token)` recovers the source double exactly. Each track becomes one row-major little-endian float64 file. The tarball is streamed (`tarfile` mode `r|gz`) and never extracted.

There are two series. Both use the same 48 columns but have different EEP grids and regimes:
- **Hydrogen:** ZAMS onward. EEPs run 1/202/353/454/(554)/605/631/707/808/(1409), so tracks have 454, 631, 707, 808 or 1409 rows.
- **Helium:** naked He stars. EEPs run 1/102/253/(854), so tracks have 253 or 854 rows.

The subset is deterministic: every other folder of the pinned, ascending list of 28 metallicities, giving Z = 1.4e-5 … 0.07. The build fails if the folder set changes.

Every track in a kept folder is taken whole. The 48 helium tracks with `N_pts = 1` are stubs below 1,000 values; they are skipped and listed in `ingest_stats.json`.

MESA's −99 log-of-zero sentinel and exact zeros are preserved as stored values.

## Accepted output

| series | samples | values | bytes |
|---|---:|---:|---:|
| `metisse_hydrogen_star_eep_track_f64` | 1,188 | 49,614,240 | 396,913,920 |
| `metisse_helium_star_eep_track_f64` | 531 | 10,746,816 | 85,974,528 |
| total | 1,719 | 60,361,056 | 482,888,448 |

**Samples**
- Median 38,784 values per sample.
- Minimum 12,144 values (253 × 48); maximum 67,632 (1409 × 48).

**Hydrogen**
- 85 masses at each of 12 metallicities and 84 at the other 2, spanning 0.0999–300.0 Msun.
- No tracks skipped.

**Helium**
- 33–39 masses per metallicity, spanning 0.352–150.0 Msun.
- 48 stubs skipped.

**Zeros and sentinels**
- Zero fraction: median 9.6% and max 17.9% (hydrogen); median 9.5% and max 14.5% (helium).

## Caveats

- **Interpolated rows.** MIST EEP resampling interpolates between sparse MESA models. As a result, 34–40% of hydrogen and 15–28% of helium consecutive row triples are exactly collinear across all 48 columns. This is the nature of the published EEP product that COSMIC-METISSE consumes, not a local transform.
- **Dead and sentinel columns.**
  - `center_omega` is always 0, because the models are non-rotating.
  - `log_abs_Lgrav` is always about −99.
  - Most stored sentinels are the interpolated value −98.999999999999986, not exact −99.
  - The index field `sentinel_minus99_fraction` (max 0.61%) counts exact −99 only, so the effective sentinel share is at least 2.08% per track (one column in 48). Neither figure dominates.
- **Correlated tracks.** Tracks of the same mass at neighbouring metallicities are strongly correlated, but no row repeats across samples.
- **Mixed column scales.** Columns mix linear quantities (ages up to 1e10 yr, binding energies around 1e50 erg) with log10 quantities. Each column keeps the same meaning and scale in every sample, matching the accepted mixed-column precedents (`cellpainting_cdrp_cellprofiler_well_profiles_f64`, `robomimic_v15_mujoco_sim_states_f64`).

## Judge checks

- **Gate:** `gate.py` PASS with no warnings.
- **verify.sh:** I re-ran it myself (exit 0, 94.6 s). It byte-compared all 1,719 samples against an independent gzip/ustar/pax reader and regex tokenizer.
- **Selftest:** `metisse_eep.py selftest` passes, including tamper detection.
- **Offline build:** `build.sh` and the Python script contain no network calls.
- **Raw tokens:** scanned 400 kept members, 7,400,928 tokens in all. Every token has a 17-digit mantissa and a 3-digit `E` exponent, so the missing-`E` fallback never fired.
- **Value ranges:** decoded 8 random tracks with `struct`. Ranges are physically plausible (see the bytes check).
- **Width honesty:** in 120 tracks, under 0.3% of nonzero values are float32-representable, so the f64 width is genuine.
- **Duplicates:** hashed all 1,257,522 rows. None is duplicated across samples, and no consecutive rows are identical.
- **License:** inspected `dataset.json` myself: CC0-1.0 at dataset level and all files unrestricted.
- **Novelty:** ran `novelty.py --url/--terms`, `--type/--instrument/--archive` and `--vocabulary`. There are no stellar-evolution or model-track families locally or downstream; the term hits are false positives.
