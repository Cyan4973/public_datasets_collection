# CycPeptMPDB GFN2-xTB electron-density float32 development

## Outcome

Accepted `hf_cycpeptmpdb_xtb_electron_density_f32`. It is the corpus's first quantum-chemical electron-density family at any width. The only related history is at 64 bits:
- `dtu_deepdft_qm9_vasp_chgcar_density_f64` was rejected on byte-level breadth.
- `materialsproject_chgcar_total_density_f64` was screened out on rights.

This recipe holds native float32 GFN2-xTB valence densities from a different method (tight-binding, wavefunction-reconstructed) and a different molecular population. zlsim measured breadth as OK: the nearest family is `cmip6_cesm2_historical_daily_precip_f32`, at distance 0.0941 with loss 0.0255.

## Source and rights

- Source: Hugging Face dataset `yjs666/CycPeptMPDB-4D-Electron-Density`, pinned at revision `5be9883603f2fad7264db71fecca7418ec8e465d` (created 2026-10-08, last modified 2026-10-09). It holds 5,137 NPZ, 5,137 QC JSON and 5,137 XYZ files plus `metadata.csv`.
- `metadata.csv`: 2,639,909 B, SHA-256 `ba3f8b03…f748a`.
- Per-NPZ size and SHA-256 are pinned in `scripts/selection.tsv`. Each hash equals the metadata `npz_sha256` column and the HF LFS oid.
- License: CC BY 4.0.
  - The dataset card front matter at the pinned revision reads `license: cc-by-4.0`.
  - The HF API reports the tag `license:cc-by-4.0`, `gated: false`, `private: false`.
  - The densities are the uploader's own computations.
  - The CycPeptMPDB homepage carries no restrictive terms, and its JCIM article (doi:10.1021/acs.jcim.2c01573) is CC BY 4.0.
  - The manifest attributes both the uploader and the CycPeptMPDB authors.
- Residual risk: a single uploader, and the license rests on the card tag alone, which is the standard HF licensing mechanism.

## Shape and conversion

Each natural record is one conformer's complete `density.npy` volume. It is `<f4`, C-order with z fastest, and its shape varies per molecule (for example 115×126×124).

All 5,137 metadata rows share one regime:
- GFN2-xTB 6.7.1, acc 0.1, 300 K electronic temperature
- gas-phase single point on the water-MD conformer, no geometry optimisation
- neutral, closed-shell
- 0.3 Bohr grid spacing, 6.0 Bohr padding

The recipe takes every 64th row from row 0, so 80 volumes. Selection depends only on row position, not file size.

Conversion is native:
1. Stdlib `zipfile` inflates the NPZ. The member set must be exact and every CRC must pass.
2. The NPY header must read `<f4`, not Fortran order, 3-D, with a shape equal to `grid_shape.npy`. `grid_vectors` must be diag(0.3).
3. The payload is written unchanged.

`origin`, `grid_vectors` and the atom arrays go into the index only. No tiling, no rescaling.

## Accepted output

- Primary samples: 80 (one series, `cycpept_xtb_gas_valence_density_f32`)
- Primary values: 163,552,200
- Primary bytes: 654,208,800
- Values per volume: minimum 1,356,531, median 1,987,272, maximum 2,958,000
- Download: 616,853,685 B (metadata plus 80 NPZ files totalling 614,213,776 B)
- Value range: min 0.0 in every volume; per-volume max 1.1986 to 1.2501 e/Bohr³
- Exact zeros: 5,990,101 (3.66%); 0.22% to 8.58% per volume. These are float32 underflow at the box faces.
- Distinct values: 88.8% to 99.4% of cells per volume
- Electron integrals: 259.999 to 420.002. They count valence electrons and match the metadata `electron_integral` exactly.
- Aggregate decoded SHA-256 of all samples in index order: `4ee53557045f619cbde392f9b7a01b8055c9e94280b61417a0929331588d5022`

## Judge checks

- **Gate.** `gate.py`: PASS with no warnings (80 samples, median 1,987,272, widths [32]).
- **Verify.** The judge's own `verify.sh` run succeeded in 71 s: `verify_ok samples=80 bytes=654208800 values=163552200 zero_fraction=0.03663`. It re-inflates each source member and compares it byte for byte with the sample. It also recomputes the statistics and the integral, checks for duplicates, and checks the manifest totals.
- **Local-only scripts.** `build.sh` and `verify.sh` read only `.data/downloads` and the pinned selection. The download log shows 80 files fetched, each passing `npz_check=ok`. No credentials appear in any script.
- **Value distributions.** The judge read 4 complete volumes with `array`/`struct` (rows 0, 20, 40 and 79):
  - No sign bits are set.
  - The decade histogram is smooth from 1e-45 to 1e0, with 54-60% of cells below 1e-10 and 2.6-4.5% subnormal.
  - The most common values are 0, then 1.4e-45, then 2.8e-45, which is the underflow signature and not fill.
  - Neighbouring-cell |Δlog| averages about 0.36 along every axis.
- **Zero placement.** In 2 volumes the zeros sit at distance 0-11 cells from a box face and thin out monotonically with depth. All 80 shapes are distinct and no sample hash repeats.
- **Metadata homogeneity.** Every regime column in `metadata.csv` is single-valued across all 5,137 rows.
- **Rights.** The judge fetched the card at the pinned revision and the HF revision API, and checked the CycPeptMPDB homepage (no license or terms text).
- **Novelty.** `novelty.py --url/--terms` finds nothing locally or downstream beyond the 64-bit CHGCAR history above. `--type/--instrument/--archive` return 0/0/0. The label is `new_quantity`: a new physical quantity in the known modality of simulated gridded 3-D scalar fields.
- **Minor note, not blocking.** The manifest `missing_value_policy` gives zeros as "~2-5% of cells". The realized range is 0.22% to 8.58%, and the README's realized-statistics table states it correctly.
