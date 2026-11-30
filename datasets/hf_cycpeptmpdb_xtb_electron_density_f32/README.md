# CycPeptMPDB cyclic-peptide GFN2-xTB electron-density volumes (float32)

This recipe collects quantum-chemical valence electron densities rho(r), in
e/Bohr^3. Each one is sampled on a regular 0.3 Bohr Cartesian grid around one
cyclic-peptide conformer. The values are stored natively as little-endian
float32 inside NumPy NPZ files.

## Source and provenance

- Hugging Face dataset `yjs666/CycPeptMPDB-4D-Electron-Density`, uploaded by
  user `yjs666`. It is pinned at revision
  `5be9883603f2fad7264db71fecca7418ec8e465d` (created 2026-10-08, last
  modified 2026-10-09). The repository holds 5,137 NPZ files, 5,137 QC JSON
  files, 5,137 XYZ files and `metadata.csv`, about 39.9 GB in total.
- The uploader's card is written in Chinese. It says the following:
  - The peptides are the 5,137 structurally unique peptides of CycPeptMPDB,
    deduplicated by Structurally Unique ID. Each one has a single fixed
    water-MD representative conformer.
  - The calculation is a GFN2-xTB 6.7.1 gas-phase single point with acc=0.1,
    an electronic temperature of 300 K, no ALPB solvation and no geometry
    optimisation.
  - The density is reconstructed from the wavefunction, without going through
    xTB's native CUBE output.
  - The grid spacing is 0.3 Bohr. Each face gets 6 Bohr of padding, raised by
    1.2 Bohr per failure up to 12 Bohr.
  - The arrays are in C order with z varying fastest.
  - The uploader's QC checks: finite and non-negative values, an electron
    integral within 0.01% relative error, edge values at most 1e-6 and
    edge/peak at most 1e-6.
- Peptide identities come from CycPeptMPDB. Cite: Li J., Yanagisawa K.,
  Sugita M., Fujie T., Ohue M., Akiyama Y., *CycPeptMPDB: A Comprehensive
  Database of Membrane Permeability of Cyclic Peptides*, J. Chem. Inf. Model.
  2023, 63(7), 2240-2250, doi:10.1021/acs.jcim.2c01573. The database is at
  http://cycpeptmpdb.com.

## License

The card front matter declares `license: cc-by-4.0`, and the HF API tags show
`license:cc-by-4.0` with `gated: false`. The densities are the uploader's own
computations. The CycPeptMPDB article is CC BY 4.0 and the database is "freely
accessible". No separate database terms were found, and only computed
densities are emitted here. Attribute both the HF uploader and the
CycPeptMPDB authors.

Residual risk: this is a single-uploader dataset, and the license rests on the
card tag alone.

## Selection (bounded subset)

All 5,137 metadata rows pass the homogeneity filter. The filter requires
GFN2-xTB, version 6.7.1, accuracy 0.1, charge 0, unpaired electrons 0,
float32, 0.3 Bohr spacing, 6.0 Bohr padding, a water conformer and a gas
density.

The recipe takes **every 64th row starting at row 0** (rows 0, 64, ..., 5056),
which gives 80 conformers spread over the whole metadata order. Selection
depends only on row position, never on file size. The resulting list is pinned
in `scripts/selection.tsv` with each file's size and SHA-256. That hash equals
both the metadata `npz_sha256` column and the HF LFS oid. `download.sh`
re-derives the rule from `metadata.csv` and refuses a mismatch. `discover.sh`
documents how the list was resolved.

- Download: `metadata.csv` (2,639,909 B) plus 80 NPZ files (614,213,776 B),
  for 616,853,685 B in total.
- Primary output: 80 volumes, 163,552,200 float32 values, 654,208,800 bytes.
  Per-volume value counts are 1,356,531 at the minimum and 2,958,000 at the
  maximum. The two middle volumes hold 1,978,704 and 1,995,840 values, so the
  median the gate reports is 1,987,272. (`build.sh` logs the upper-middle value,
  1,995,840.) These figures come from the NPY headers via range requests;
  `build.sh` and `verify.sh` confirm them.

## Conversion

1. `zipfile` opens the NPZ. The member set must be exactly `density.npy`,
   `origin.npy`, `grid_shape.npy`, `grid_vectors.npy`, `atomic_numbers.npy`
   and `atomic_positions.npy`, and every CRC must pass.
2. The NPY header of `density.npy` is parsed and must read `descr '<f4'`,
   `fortran_order False` with a 3-D shape. That shape must equal
   `grid_shape.npy`, and `grid_vectors.npy` must be diag(0.3, 0.3, 0.3).
3. The float32 payload is written **unchanged** to
   `samples/<id>/cycpept_xtb_gas_valence_density_f32/<sample_id>.bin`, one
   untiled volume per conformer. The shape, origin and atom count go into the
   index row.
4. Checks on each volume:
   - every value is finite and none is negative
   - the peak lies in (0.1, 100)
   - at most 20% of cells are exactly zero
   - at least 25% of cells hold distinct values
   - `fsum(rho) * |det(grid_vectors)|` equals the metadata `electron_integral`
     to within 1e-9 relative

   On the probe conformer this integral reproduced the metadata value
   283.99910273004895 exactly.

`verify.sh` re-inflates each source member and compares the bytes with the
sample. It then recomputes min, max, zero count, distinct count and the
integral, checks that no volume is a duplicate, and checks the manifest
`sample_count` and `total_size_bytes`.

Origin, grid vectors and atom arrays are **not** emitted as series. They are
metadata at most and do not count toward any floor.

## Value characteristics

On the probe conformer (`cyclic_peptide_1048_water__gas`, shape 115×126×124):

| Statistic | Value |
|---|---|
| Minimum | 0.0 |
| Maximum | 1.2125 |
| Exact zeros | 2.2% (box-edge float32 underflow) |
| Distinct values | 1,734,898 of 1,796,760 |
| Magnitude span | about 45 decades |

The card estimated the zero share at ~5% on another conformer. Per-volume zero
fractions and min/max are logged by `build.sh` and recorded in
`samples.jsonl`.

Realized over all 80 volumes (build of 2026-11-30):

| Statistic | Value |
|---|---|
| Minimum | 0.0 in every volume |
| Per-volume maximum | 1.1986 to 1.2501 |
| Exact zeros | 3.66% overall, 0.22% to 8.58% per volume |
| Distinct values per volume | 88.8% to 99.4% of cells |
| Electron integral | 259.999 to 420.002 |

The peak is nearly the same in every volume, about 1.2 e/Bohr³. GFN2-xTB is a
valence-only, minimal-basis method, so there are no core-electron cusps. The
peaks sit at the heavy atoms (O/N/C) and saturate at much the same height
whatever the molecule size. The integrals come out near even numbers because
they count valence electrons, not total electrons.

## Novelty

No electron-density family exists in the local recipes, the registry or the
downstream corpus (`novelty.py`). Related history:

- `dtu_deepdft_qm9_vasp_chgcar_density_f64` was rejected at 64 bits. It held
  VASP PAW CHGCAR text densities (rho·V).
- Materials Project CHGCAR was screened out on rights.

This candidate uses a different method (tight-binding xTB), is native float32
and has deep exponential tails. It is still a smooth density volume, though,
so it may land near existing smooth 3-D float32 families. Only the zlsim gate
can tell.

## Running

```bash
bash staging/hf_cycpeptmpdb_xtb_electron_density_f32/download.sh   # ~617 MB, resumable
bash staging/hf_cycpeptmpdb_xtb_electron_density_f32/build.sh
bash staging/hf_cycpeptmpdb_xtb_electron_density_f32/verify.sh
```

All scripts honour `DATA_DIR` (default `.data`, relative to the repository root
or absolute) and log to `$DATA_DIR/logs/hf_cycpeptmpdb_xtb_electron_density_f32/`.
The code uses pure standard-library Python and assumes a little-endian host.
