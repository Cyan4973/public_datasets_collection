# FS3D droplet impact onto a thin wall film: VoF liquid fraction (float64)

Native little-endian float64 **Volume-of-Fluid liquid volume fraction** `f` from
the FS3D direct numerical simulation of a hexadecane droplet impacting a thin
hexadecane wall film (ITLR, University of Stuttgart; DaRUS
[doi:10.18419/DARUS-3102](https://doi.org/10.18419/DARUS-3102), V1.0, CC BY 4.0).
The simulation is 1024^3; the published data is the 1024x1024 cell slice on the
x-minimum symmetry plane. One sample = one output timestep = the whole
`/funs` field of one `funsNNNN.hdf` file. All 86 published timesteps are
taken (t = 0 initial condition, then 9.0e-5 s ... 5.1e-4 s every ~5 us).

## Material

- `f = 0` ambient air, `f = 1` liquid; the PLIC reconstruction keeps the
  interface one to a few cells wide, so the field is large exact-0 and exact-1
  regions plus a thin band of full-precision fractional values (none of the
  probed fractional values is float32-exact).
- Geometry (C order `(1, 1024, 1024)`): row index = y (wall-normal; row 0 at
  the no-slip wall, the film occupies the lowest rows), column index = x
  (distance from the symmetry axis, column 0 on the symmetry plane). Gravity
  acts in -y. U0 = 278.14 cm/s, film thickness h0 = 0.061 cm.
- Realized build (all 86 fields, 90,177,536 values): 60,008,315 exact 0
  (66.54%), 29,984,622 exact 1 (33.25%), 184,599 fractional (0.205%); no
  -0.0, no value outside [0,1]. Per field: zero share 0.639-0.701, one share
  0.297-0.358, 2,021-2,413 fractional cells. The fractional values are
  essentially all distinct (distinct = fractional + 2 for t > 0; 1,369 distinct
  among 2,381 fractional cells in the t = 0 initial condition, which is
  geometrically initialised) and none tested in funs0000/0040/0085 is
  float32-exact. Shares are written per sample (index) and in aggregate
  (`filtered/<id>/build_summary.json`); verify prints them and warns if any
  single value reaches 80%.

## Sources (pinned)

| resource | how |
|---|---|
| `dataset.json` | Dataverse native API, checked for license CC BY 4.0, version 1.0, title, DOI, and every pinned file id/name/size/MD5 |
| `fs3d.xmf` (id 142464, 93,854 B, MD5 `0c81d989...`) | XDMF descriptor: 86 temporal grids T0..T85, `vof-function[-]` = `funsNNNN.hdf:/funs`, `1 1024 1024`, Float, Precision 8 |
| `funs0000.hdf` ... `funs0085.hdf` | 86 x 8,390,656 B; ids, sizes, Dataverse MD5s and XDMF times in `files.tsv` |

`files.tsv` was generated on 2026-12-21 from the `latestVersion.files` entries
whose name matches `funsNNNN.hdf` (sorted by name) of `dataset.json`, joined
with the `<Time>` value of the matching `fs3d.xmf` grid. `download.sh` repeats
that derivation against the live metadata on every run and stops on any
difference.

Not fetched: the 86 `velvNNNN.hdf` velocity files (separate 3-component
quantity) and `netz_xyz.hdf` (grid coordinates). The card noted "87 grids":
the 87th `<Grid>` element of `fs3d.xmf` is the enclosing TimeSeries
collection; there are exactly 86 timestep grids and 86 funs files, and no time
is missing.

## Decode

`scripts/fs3d_h5.py` is a fail-closed pure-stdlib HDF5 reader for exactly this
layout: superblock v0 with 8-byte offsets, root symbol-table group (object
header continued into a second block; one leaf B-tree node, local heap, one
SNOD with the single link `funs`), root attributes `info='vof-function'`,
`nr_cycle`, `t`, `gridsize=[1024,1024,1]`, and a v1 dataset header with a
dataspace (1,1024,1024), IEEE binary64 LE datatype, no filter pipeline and a
contiguous v3 layout at offset 2048, size 8,388,608, ending the file. Any other
structure is rejected. `scripts/fs3d_selftest.py` builds synthetic files in
this layout (valid small, valid full-size, and 11 mutations: big-endian, f32,
chunked, filter, extra link, bad EOF, bad signature, truncated, short layout,
wrong info attribute, wrong dims) and runs before build and verify.
The reader was also checked against the real 2 KiB headers of funs0000,
funs0050 and funs0085 (t = 0, 3.350105e-4, 5.100666e-4 s, matching
`fs3d.xmf`).

## Scripts

- `download.sh`: validates the metadata, fetches `fs3d.xmf` and the 86 funs
  files with `curl -fL -C -` (restarting from `api/access/datafile/<id>` every
  time because the S3 redirect is pre-signed), `--speed-limit 1024
  --speed-time 120`, no `--max-time`; checks size, MD5, HDF5 signature and the
  full structural walk plus `t` against `fs3d.xmf` before keeping each file.
  Expected transfer: 721,596,416 B of funs files + 93,854 B XDMF + ~166 KB JSON.
- `build.sh`: local only. Re-checks MD5, cross-checks `fs3d.xmf` against
  `files.tsv`, decodes, writes
  `samples/<id>/fs3d_symmetry_plane_vof_fraction_f64/funsNNNN.f64le.bin`,
  `index/<id>/samples.jsonl` and `filtered/<id>/build_summary.json`.
- `verify.sh`: independent walker (`scripts/fs3d_verify.py`, shares no code
  with the build) re-locates `/funs`, byte-compares every sample with the source
  payload, recomputes the statistics and checks them against the index and
  manifest totals, and rejects non-finite or out-of-range values, missing
  phases, degenerate interfaces (<100 fractional or <100 distinct values) and
  duplicate samples.

## Scope and caveats

- 86 samples x 1,048,576 values = 90,177,536 float64 values, 721,420,288 bytes.
- All samples come from **one** simulation run and are temporally correlated
  (consecutive outputs ~5 us apart). 86 is the whole published population.
  The precedent is a single-run snapshot series (hyburn).
- Most of each field is exactly 0.0 or 1.0, and the genuinely
  floating-point content is the thin interface band (about 0.1-0.2% of cells
  in the probe). This sharp-interface, piecewise-constant regime is the point
  of the family. It differs from the rejected two-level `pdebench_sod6` case
  because the interface values are full-precision and the geometry evolves.
  Still, the material is extremely compressible.
- Sibling FS3D records on DaRUS (e.g. DARUS-5365, about 97-99% zeros) are
  deliberately not mixed in.
