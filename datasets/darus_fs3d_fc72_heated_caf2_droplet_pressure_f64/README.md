# FS3D FC-72 droplet impact on a heated CaF2 substrate: 3-D fluid pressure field (float64)

Native little-endian float64 **pressure p [g/(cm s^2)]** from the FS3D direct
numerical simulation (VOF/PLIC, conjugate heat transfer) of a 1.02 mm FC-72
(perfluorohexane) droplet impacting at 0.26 m/s (We = 14, Re = 955) on a
super-hydrophobic (contact angle 180°) CaF2 substrate held at 342 K. The
source is ITLR, University of Stuttgart: DaRUS
[doi:10.18419/DARUS-5363](https://doi.org/10.18419/DARUS-5363), V1.0
(released 2025-12-01), **CC BY 4.0**. It is a quarter-droplet domain of
128 × 128 × 256 uniform cells (9.375 µm), with the solid resolved inside the
domain.

One sample is one converged-solution snapshot `presNNNN.hdf`. The selection
is every second snapshot, NNNN = 0002, 0004, …, 0050 (t = 0.8 ms … 20.0 ms),
restricted to the **whole fluid region**: wall-normal cell layers
z = 80..255, stored as a C-order `(176, 128, 128)` float64 array of
23,068,672 bytes.

## Solid/fluid split (checked on the bytes)

The /funs field has shape (256, 128, 128) = (z, y, x). The `gridsize`
attribute is `[128, 128, 256]` (x, y, z), and the XDMF topology is
257 × 129 × 129 nodes with `zval` of 257 nodes. Full-file probes of pres0002,
pres0010, pres0026 and pres0050 (2026-12-25 and 2026-12-29) gave:

- z cells **0..79 are exactly 0.0** in every plane. This is the CaF2 solid:
  `netz_xyz.hdf` zval node 80 is z = 0.075 cm, and the solver does not define
  pressure in the solid.
- z cells **80..255 contain no exact zero**, and each 128 × 128 plane has
  16,384 distinct values.

So the split is 80/176, **not** the 128/128 the scout card guessed. The scout
saw zeros only in its sampled windows. The excluded block is one contiguous
leading block in C order, and dropping it at the solid-fluid boundary leaves
no padding in the series. build and verify re-assert this for every sample:
the solid must be bitwise +0.0, the first fluid plane must be zero-free, and
the fluid block may hold at most 1 % exact zeros. Any other outcome is fatal.

Physical content of the fluid block: the hydrostatic gas column (≈ 0.2 over
the 0.165 cm fluid height) with small dynamic perturbations, the droplet's
Laplace overpressure (≈ 300–650), sharp jumps across the interface, and
transient impact and recoil peaks. Observed sample ranges: pres0002
−0.33 … 2,896; pres0010 −295 … 637; pres0026 −309 … 551; pres0050
−0.033 … 381. By 20 ms the droplet has rebounded off the 180° surface, and
the near-wall layers are gas again.

## Sources (pinned)

| resource | how |
|---|---|
| `dataset.json` | Dataverse native API. Checked: license CC BY 4.0, version 1.0, title, DOI, the full `pres0000..pres0050.hdf` list, and every pinned file id/name/size/MD5 |
| `fs3d.xmf` (id 448048, 151,267 B, MD5 `dc521755…`) | fetched whole and MD5-checked. 51 temporal grids T0..T50 with `pressure[g/cm s^2]` = `presNNNN.hdf:/funs`, `256 128 128`, Float, Precision 8 |
| `pres0002.hdf` … `pres0050.hdf` (even) | **whole files** (33,559,536 B each), with ids, Dataverse MD5s and XDMF times in `files.tsv` |

`files.tsv` comes from `scripts/make_files_tsv.py`, run on the dataset JSON
and fs3d.xmf fetched on 2026-12-29. It matches ids by filename (no hard-coded
ids) and takes times from the XDMF grid that references each file. The HDF5
root attribute `t` of every file must equal that time.

Why whole files instead of byte ranges: each file is only 33.6 MB, and the
fluid block is 69 % of it. Fetching whole files (839 MB in total) makes the
**Dataverse MD5 check real** for every source file, and lets build and verify
confirm the excluded solid block on the actual bytes.

Not fetched: pres0000 (the initial condition at the moment of impact), the
odd snapshots, the `fun`, `funs` (VOF), `temp` and `velv` fields,
`netz_xyz.hdf`, images and videos. Taking all 50 post-initial snapshots would
be 1.15 GB of samples, which is above the 1 GB cap. The every-second stride
gives 25 snapshots evenly spread over the full 20 ms.

## Decode

Each `presNNNN.hdf` is HDF5 with superblock v0 and a single root dataset
`/funs` of shape (256, 128, 128), IEEE binary64 LE. Its storage is
**chunked**: layout message v3 class 2, chunk shape (64, 64, 128), and a
single-leaf v1 chunk B-tree at 1640 with 8 unfiltered chunks of 4,194,304
bytes (mask 0) stored back to back from offset 4776. The root group's SNOD
sits after the data, at EOF−328. Root attributes:
`info = 'pressure [g/cm s^2] parallel'`, `nr_cycle`, `t`,
`gridsize = [128, 128, 256]`. The scout card assumed a contiguous payload at
offset 5104, which was wrong.

`scripts/fs3d_h5.py` is adapted from the accepted
`darus_fs3d_hot_substrate_droplet_temperature_f64` reader. It walks the
metadata fail-closed: unsupported structure, filters, partial or filtered
chunks, chunks that do not tile the dataspace, or metadata overlapping chunk
storage are all rejected. It then reassembles the field: chunk row (il, jl)
of chunk (i0, j0, k0) becomes field row (i0+il, j0+jl), columns
k0..k0+127. The sample is the field from z = 80 onward, with values copied bit
for bit.

`scripts/fs3d_verify.py` is independent: it shares no code with the build.
It runs its own HDF5 walk and its own output-row-driven gather of the fluid
block straight from the chunks.

`scripts/fs3d_selftest.py` writes synthetic HDF5 files with this exact
structure: chunks tiling all three axes, a trailing SNOD, a variant with
chunks stored out of key order, and a zero "solid" block whose boundary does
not fall on a chunk boundary (as z = 80 falls inside the 64..127 chunk row).
It checks that both readers reassemble exactly and that both reject 12
structural mutations, a wrong `info` attribute, a nonzero solid value and a
zero in the first fluid plane. It runs before build and verify. On the real
files, both readers give byte-identical fluid blocks. These blocks are also
byte-identical to the scout's separately cut probe samples for
0002/0010/0026/0050.

## Scripts

- `download.sh` validates the metadata, then fetches `fs3d.xmf` and the 25
  whole files with `curl -fL -C - --retry 10 --speed-limit 1024
  --speed-time 120` (no `--max-time`) into `.part` files. Each file is
  MD5-checked against the Dataverse pin; on a mismatch it restarts from
  scratch, up to 8 attempts. Each file is then semantically checked with
  `fs3d_h5.py check` (structure, pressure attribute, time vs XDMF,
  solid/fluid split, finite values within |p| ≤ 5e4).
  Expected transfer: 25 × 33,559,536 B + 151,267 B + ~183 KB JSON
  ≈ 839.3 MB.
- `build.sh` uses local files only. It runs the self-test, then the build.
  Output: `samples/<id>/fs3d_fc72_caf2_fluid_pressure_f64/presNNNN_fluid_z080-255.f64le.bin`,
  `index/<id>/samples.jsonl` and `filtered/<id>/build_summary.json`.
- `verify.sh` runs the self-test, then the independent verifier. It checks
  MD5 and structure, re-checks the solid block, byte-compares every sample,
  recomputes the statistics against the index and manifest, and rejects
  non-finite or out-of-envelope values, a value at ≥ 80 % of a sample, fewer
  than 100,000 distinct values, constant planes and duplicates.

## Scope and caveats

- 25 samples × 2,883,584 values = 72,089,600 float64 values, 576,716,800
  bytes.
- All samples come from **one simulation run**. They are temporally
  correlated (0.8 ms apart), but the flow regime changes over the run:
  impact, spreading, recoil, rebound.
- Every value in each probed sample is distinct; no value is float32-exact.
  This is a smooth, full-mantissa solver field, so generic compressors gain
  little (scout: zlib ≈ 1.1×, xz ≈ 1.25×).
- This is the third local FS3D family. The other two are the VOF fraction
  (DARUS-3102, a different case) and the temperature (DARUS-6475, a water
  droplet on silicon by the same group). This deposit and the pressure
  quantity are both new to the corpus.
- Early Strict v2 probe by the scout, on the exact bytes this recipe
  produces for 0002/0010/0026/0050: verdict OK, nearest fdist 0.26 (de440s
  SPK coefficients), gap −4.6 %, no fill warning.
- Strict v2 (`zlsim.py gate`) on the full 25-sample build (2026-12-29):
  verdict OK, own held-out ratio 1.646 (top op `zl.delta_int`), nearest
  fdist 0.131 (DANDI 001851 fly body orientation, its compressor reaches
  only 1.594 on these bytes, gap −16.7 %), smallest compression gap −3.5 %,
  no fill, interleave or sibling-clone warning. Neither other FS3D family
  appears among the nearest neighbours.
- Verify confirms all 25 samples have 2,883,584 distinct values each, so the
  most common value covers 0 % of a sample.
