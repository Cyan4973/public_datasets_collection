# JEFF-4.0 thermal scattering law S(alpha,beta) float64 development

## Outcome

Accepted `nea_jeff40_tsl_incoherent_inelastic_sab_f64` from the official OECD NEA Data Bank publication of the JEFF-4.0 thermal scattering law (TSL) sub-library.

The quantity is new to the corpus. Local nuclear-data families already cover:
- pointwise reaction cross sections sigma(E) (`openmc_fendl32_neutron_reaction_xs_f64`)
- windowed-multipole curve-fit coefficients (`github_mit_wmp_endfb71_multipole_curvefit_f64`)
- level densities (`iaea_ripl4_bskg3_comb_spin_parity_level_density_f64`)

None of them carries a thermal scattering law. The new quantity is the dimensionless double-differential scattering kernel S(alpha,beta) of a bound atom in a moderator, fuel, reflector or crystal. Its structure is a 2-D grid with a detailed-balance decay along beta.

## Source and rights

- Record: https://data.oecd-nea.org/records/scmva-nqh68 (DOI 10.82555/scmva-nqh68)
  - title: "JEFF-4.0 Evaluated Data: thermal scattering law data"
  - published 2025-06-18
  - publisher: OECD Nuclear Energy Agency
  - creator: Joint Evaluated Fission and Fusion Project
- File: `JEFF40-Evaluations-TSL.zip`, the record's only file
  - 1,517,384,729 bytes
  - published MD5 `13d22cd59f83368885ab2d86300b470a`
  - SHA-256 `a42660bfc0b56966ee17b4ee605744410d0fa740c88f3e6906c0aa91cb951b5a`
- License: CC-BY-4.0. The record's `metadata.rights` is exactly `[cc-by-4.0]` and access is public/open, so the grant covers the exact zip. `download.sh` re-asserts the rights, file key, size and md5 on every run.
- Composition: the sub-library mixes JEFF-project evaluations, adopted ENDF/B-VIII.1 evaluations and NJOY+NCrystal v1.3 (HighNESS/ESS) evaluations. All are redistributed by the NEA under the record's license and credited in the README.
- JEFF-3.3 is not used.

## Shape and conversion

Each natural record is one top-level `tsl_<element>_<material>.jeff` ENDF-6 evaluation file. A sample is the MF7/MT4 TAB1 S_i values at the file's first tabulated temperature T0:
- one TAB1 record per beta, in file order
- alpha ascending within each beta
- `NB x NP` values per sample

Each 11-character ENDF decimal field is converted once with `float()` to IEEE-754 binary64 and written little-endian. There is no float32 step, interpolation, rescaling or exponentiation. Dropped: the alpha and beta grids, B(n), the LIST records of other temperatures, the effective temperatures and MT2 elastic data.

The zip is streamed with `zipfile` and never extracted. The 4 subdirectories (`tsl_UO2`, `tsl_PuO2`, `tsl_ThO2`, `tsl_Zy4`) are excluded: their 770 files are per-isotope, per-temperature and burnup splits of four materials, which would count one phonon spectrum many times.

Exclusions, applied in order and listed in `ingest_stats.json`:
- LLN=1 tables, which store ln S: `tsl_H_ortho-H`, `tsl_H_para-H`, `tsl_D_ortho-D`, `tsl_D_para-D`
- the byte-identical duplicate `tsl_O_Al2O3` (same table as `tsl_Al_Al2O3`)
- no file lacked MT4, and no file was LASYM≠0 with LLN=0

## Accepted output

| Item | Value |
|---|---|
| Top-level members considered | 128 |
| Primary samples | 123 |
| Primary values | 26,167,363 |
| Primary bytes | 209,338,904 |
| Smallest sample | 5,600 values (`tsl_H_CH4-solid`) |
| Median sample | 297,570 values |
| Largest sample | 555,770 values |
| Exact zeros | 15.66% |
| Negatives | 0 |
| Blank fields | 0 |
| Value range | 0, and non-zero ~1e-300 … 1.32205e12 (`tsl_Be_FLiBe`, alpha=1.46e-12, beta=0) |
| Aggregate SHA-256 | `9b275efff0980d2d77f3e39318e395ce9c3ef368da986c3d6e8875c065246a7e` |

First temperatures, by number of samples:

| T0 | Samples |
|---|---|
| 20 K | 77 |
| 293.6 K | 22 |
| 77 K | 7 |
| 296 K | 6 |
| 773 K | 3 |
| 283.6 K | 2 |
| 273.15 K | 2 |
| 293, 1200, 100 and 22 K | 1 each |

Strict v2 (driver): verdict **STRONG**.
- best_bf 2.64, top operation `zl.delta_int`
- production gap −30.9%
- nearest family `arpae_perform_ercot_dayahead_wind_quantile_forecasts_f64` at fdist 0.684 (d_bf 0.55, c_top3 0.55)
- mode share 0.28
- no redundant series, sibling clones, fill warnings or interleave warnings

## Judge checks

- **Gate:** `gate.py` PASS with no warnings.
- **verify.sh:** I ran it myself: `verify_ok`. All 123 samples were re-derived by the independent token reader, and the exclusions, floors, cap and manifest totals matched. `selftest.py` passes (failures=0).
- **Pins:** zip sha256 and member-list sha256 both recomputed and matching. The download log shows record_ok, zip_ok (1029/898/128) and the same sha256.
- **Build locality:** build/verify scripts contain no network calls; build reads only the local zip.
- **Third parser:** I wrote my own (token walk over all MF7/MT4 lines, separate exponent splitter). It reproduces 8 members byte for byte: CH4-solid, Graphite, Be-FLiBe, H-Mesitylene, Zr-ZrH2, Si, H-ZrH1.5, Zr-ZrH1.5.
- **Width honesty:** 13.44% of all values are non-zero but below the float32 normal range, and only 0.12% of non-zero values are float32-exact. Float64 is the native width.
- **Physics sanity:**
  - FLiBe peaks at S≈1/alpha at alpha≈1e-12, beta=0 (diffusive liquid).
  - Graphite S is about 0.19·alpha at small alpha (solid).
  - beta is ascending everywhere except one repeated knot (7.65757 at index 200) in both ZrH1.5 files, kept as tabulated.
- **Near-duplicates:** I screened all 1,301 same-shape pairs on a 4,000-point subsample. The closest non-zero pair (Cu vs Pd) differs by a median |ln ratio| of 0.164. High equal-value fractions come only from shared zeros.
- **Rights:** opened the record JSON (rights, access, single file). The NJOY+NCrystal GitHub repo has no license file of its own, but the redistributing NEA record is CC-BY-4.0.
- **Novelty:**
  - `novelty.py --terms`: only self-matches.
  - `--type/--instrument/--archive`: 0/0/0.
  - `--url` crashes on an existing bracketed-netloc URL (tool bug), so I grepped the manifests, registry and ledger for the host instead: none.
  - The FENDL-3.2 recipe carries no thermal scattering data.
- **Residual notes, not blocking:**
  - T0 differs across files (mostly 20 K for NCrystal, room temperature elsewhere). It is the same quantity, unit, lattice and generation process at a different physical condition, which mainly shifts the depth of the underflow tail.
  - The 4 subdirectory materials (UO2, PuO2, ThO2, Zy4) are left out by a documented rule.
