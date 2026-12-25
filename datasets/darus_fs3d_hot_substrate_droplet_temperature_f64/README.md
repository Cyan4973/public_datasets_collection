# FS3D droplet impact on a hot substrate: temperature across the solid-fluid interface (float64)

Native little-endian float64 **temperature T [K]** from the FS3D direct
numerical simulation of a 2.3 mm water droplet (We = 20, Re = 1817) impacting
and spreading on a hot silicon substrate (ITLR, University of Stuttgart;
DaRUS [doi:10.18419/DARUS-6475](https://doi.org/10.18419/DARUS-6475), V1.0,
CC BY 4.0). The grid is 512^3 uniform cells (9 um, 0.46 cm cube). The solid
substrate is resolved inside the domain and fills the lowest 192 wall-normal
cell layers.

One sample = one converged-solution snapshot `tempNNNN.hdf` (NNNN = 0001..0010,
t = 0.50 ms ... 5.00 ms), restricted to a fixed window of **16 whole
wall-normal cell layers, i = 184..199** (8 solid + 8 fluid, 512x512 each),
stored as a C-order `(16, 512, 512)` float64 array of 33,554,432 bytes.

## Why this window

Each source file is 1 GiB (one 512^3 float64 field), so a whole field per
sample would exceed the byte budget. The recipe takes one bounded window per
snapshot, chosen for physical content. It does not tile the field: no other
part of these files is collected.

Probed with small ranged reads (rows of 256 values) on 2026-12-24:

- t = 0 (`temp0000`): layers i <= 191 are exactly 333.15 K (substrate) and
  layers i >= 192 exactly 293.15 K (air and droplet), uniform in j and k. So
  C-order axis 0 (FS3D z) is wall-normal and the interface lies between 191 and 192.
  `temp0000` is therefore a two-level initial condition and is **excluded**.
- t = 0.5 ms (`temp0001`) already shows the droplet in contact: at
  i = 192, values range 298.3-332.3 K near the j = k = 0 corner and
  331.9 K elsewhere. The substrate under the droplet cools (i = 191:
  330.7-333.14 K) and the gas thermal layer reaches 315 K at i = 199.
- t = 2.5 ms and 5.0 ms show the same structure, with a wider footprint and a
  thicker thermal layer. Far above (i >= 350) the gas stays at 293.15 K, and
  deep in the solid the values stay at 333.15 K minus a few uK.

The window i = 184..199 thus holds the substrate cooling under the droplet,
the droplet lamella (293-298 K), and the heated gas boundary layer, in every
snapshot. The scout's own plane probes assumed a contiguous payload at offset
5104. That was wrong (see Decode), so its "z = 0..8 / z = 64" observations
were actually reads inside the first chunk, and they were not used here.

## Sources (pinned)

| resource | how |
|---|---|
| `dataset.json` | Dataverse native API, checked for license CC BY 4.0, version 1.0, title, DOI, the 11 temperature file names, and every pinned file id/name/size/MD5 |
| `fs3d.xmf` (id 659907, 18,495 B, MD5 `a6962887...`) | fetched whole and MD5-checked; 10 temporal grids T0..T9 with `temperature[K]` = `tempNNNN.hdf:/funs`, `512 512 512`, Float, Precision 8 |
| `temp0001.hdf` ... `temp0010.hdf` | byte ranges only; ids, sizes (1,073,746,928 B each), Dataverse MD5s and XDMF times in `files.tsv` |

`files.tsv` was generated on 2026-12-24 from the `latestVersion.files` entries
named `tempNNNN.hdf` (NNNN != 0000) of `dataset.json`, joined with the `<Time>`
of the matching `fs3d.xmf` grid. `temp0010.hdf` is in the deposit but not in
`fs3d.xmf` (its xdmf time is `-`), so its time comes from its HDF5 root
attribute `t` (5.000425e-3 s), which continues the 0.5 ms cadence.

Not fetched: `temp0000.hdf`, the `pres`, `funs` (VOF), `fun3` (solid
indicator) and `velv` fields, `netz_xyz.hdf` and the five dynamic-wetting
`.his` files.

## Decode

The probe found that each `tempNNNN.hdf` is HDF5 with superblock v0 and a
single root dataset `/funs` of shape (512, 512, 512), IEEE binary64 LE. Its
storage is **chunked**, not contiguous: layout message v3 class 2, chunk shape
(512, 256, 256), and a single-leaf v1 chunk B-tree at offset 1640 with 4
unfiltered chunks of 268,435,456 bytes (filter mask 0) at 4776,
268,440,232, 536,875,688 and 805,311,144. The data ends at EOF-328, and the
root group's SNOD sits after it, so the metadata is spread over the file head
and its tail. Root attributes: `info = 'temperature [K] parallel'`,
`nr_cycle`, `t`, `gridsize = [512, 512, 512]`.

Each chunk covers the whole axis 0, so layers [184, 200) of a chunk form one
contiguous run of 16 x 256 x 256 values (8 MiB) at
`chunk_address + 184 x 512 KiB`. The recipe:

1. fetches `[0, 8192)` and `[EOF-4096, EOF)` of each file;
2. walks the metadata from those two ranges with `scripts/fs3d_h5.py`, which is
   fail-closed: unsupported structure, filters, partial or filtered chunks,
   chunks not tiling the dataspace, or metadata overlapping chunk storage are
   all rejected. The walk yields the four window ranges from the layout
   message and the B-tree;
3. fetches those 4 x 8 MiB ranges, and the build re-interleaves them into C
   order: row (i, jl) of chunk (0, j0, k0) goes to output row (i, j0 + jl),
   columns k0..k0+255. Values are copied bit for bit.

`scripts/fs3d_selftest.py` writes synthetic HDF5 files with this exact
structure (head metadata, chunk B-tree, back-to-back chunks, trailing SNOD,
plus a variant with chunks stored out of key order). It checks that both readers
parse them from head and tail segments alone and that both reassemble a window
exactly. It also checks rejection of 12 mutations (big-endian, f32, contiguous,
filter pipeline, filter mask, short chunk, missing chunk, chunk overlapping
metadata, multi-level B-tree, extra link, bad EOF, bad signature) and a wrong
`info` attribute. The self-test runs before build and verify. Both readers were
run on the real head and tail of all 10 snapshots: all produce the same chunk
addresses and agree with `fs3d.xmf` times.

## Scripts

- `download.sh` validates the metadata and fetches `fs3d.xmf`. Then, for each
  snapshot, it fetches the head and tail, derives the window ranges, and
  fetches them. Every request restarts from `api/access/datafile/<id>` with
  `curl -L` (the S3 redirect is pre-signed and expires). Ranges resume
  manually: each retry asks only for the missing suffix and appends bytes only
  on HTTP 206, `--max-filesize` refuses a whole-file 200, and transfers are
  stall-bounded (`--speed-limit 1024 --speed-time 120`, no `--max-time`). Each
  fetched piece is rejected if any value is non-finite or outside
  [283.15, 343.15] K, or if the piece is constant.
  Expected transfer: 10 x 33,566,720 B of ranges + 18,495 B XDMF + ~51 KB JSON
  = about 335.74 MB.
- `build.sh` works on local files only. It re-walks the HDF5 metadata,
  cross-checks `t` against `fs3d.xmf`, reassembles and writes
  `samples/<id>/fs3d_hot_substrate_interface_temperature_f64/tempNNNN_i184-199.f64le.bin`,
  `index/<id>/samples.jsonl` and `filtered/<id>/build_summary.json`.
- `verify.sh` runs an independent walker and reassembler
  (`scripts/fs3d_verify.py`, which shares no code with the build). It
  byte-compares every sample with the re-derived source window, recomputes the
  statistics against the index and manifest, and rejects non-finite or
  out-of-envelope values, a single value at >= 80% of a sample, fewer than
  10,000 distinct values, constant planes, and duplicate samples.

## Scope and caveats

- 10 samples x 4,194,304 values = 41,943,040 float64 values, 335,544,320 bytes.
- **Bounded window**: each sample is 16 of 512 wall-normal layers of one
  snapshot (3.1% of the field). The window is fixed for all snapshots and was
  chosen where the physics is. The omitted layers trend toward the uniform
  initial values (deep substrate near 333.15 K, upper gas at 293.15 K).
- **Only 10 samples**, all from one simulation run, temporally correlated
  (0.5 ms apart). This is the whole published time series apart from the
  initial condition.
- The window mixes solid (silicon) and fluid (water/air) cell layers. Both are
  the same solver quantity, T on the same grid. The solid layers vary smoothly
  (conduction), while the fluid layers have sharp gradients at the droplet edge.
- Whole-file Dataverse MD5s cannot be checked on byte ranges. Integrity rests
  on exact-length 206 responses, the fail-closed metadata walk, physical-range
  checks, and sha256 values recorded in the index.
- Many cells far from the droplet carry values close to a round level
  (e.g. 333.14xxx K), with the variation in the low mantissa bits. That
  is genuine solver output, not fill.
