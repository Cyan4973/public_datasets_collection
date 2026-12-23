# Materials Cloud TuTraSt methane-zeolite interaction energy grids (float64)

Source: Materials Cloud Archive record
[bj9ac-bn156](https://archive.materialscloud.org/records/bj9ac-bn156),
doi:10.24435/materialscloud:2019.0011/v1. It is the data behind figure 7 of Mace,
Barthel and Smit, *J. Chem. Theory Comput.* 2019 (doi:10.1021/acs.jctc.8b01255),
and is licensed **CC BY 4.0** (record `metadata.rights = cc-by-4.0`, re-checked by
`download.sh`).

## Material

For each of 115 all-silica IZA zeolite frameworks, the archive has a Gaussian-cube file
`TuTraST_zeolite_methane/<CODE>/<CODE>.cube`. It holds the classical force-field
interaction energy of one methane probe with the rigid framework at every node of a
regular 3-D grid over the unit cell, in kcal/mol (README: "{name}.cube contains the
energetic grid data [kcal/mol]"). TuTraSt reads these grids to find adsorption basins and
transition states.

- Values run from about -10 kcal/mol (adsorption wells, a few to tens of percent of
  nodes) up to about 1e29 inside framework atoms (Lennard-Jones overlap). Most nodes
  are repulsive (> 1e3).
- The text is Fortran E-format with 6 significant digits (`-0.458166E+01`), so many
  values repeat exactly: crystal symmetry and plateaus give 7-98 % distinct values per
  framework (median 58 %).
- Grid sizes range from 101,439 nodes (OSO) to 11,239,424 nodes (MWF); 1.5-171 MB of
  text per file, median 410,688 nodes.

One sample is one framework's whole grid. The values are stored unchanged as
little-endian IEEE float64 (Python `float()` of each token), in the cube's outer-a /
middle-b / inner-c order. Large grids are not tiled. The largest sample (MWF) is 89,915,392
bytes. The realized total is 560,805,904 bytes (70,100,738 values) from 114 samples.

Excluded: `EWS.cube` is a 2,141-byte placeholder with 0 atoms and a constant 5x5x5 grid.
The exclusion policy (natoms == 0, < 1,000 values or distinct values, or top value
>= 80 %) drops it, and the build fails unless the excluded set is exactly `{EWS}`. The
cif/msd/out/png/`_TS.dat`/`*.dat` files and the `__MACOSX/` entries are ignored.

### Binary32-exact share

Per framework 16-39 % of values (median 32 %) are exactly representable in binary32. The 6-digit decimal text
causes this: values of magnitude about 1e3 to 1e8 are integers below 2^24·10^k with
small k, and a few values are dyadic. The source was not binary32 widened to float64.
Most values (wells such as -4.58166 and walls such as 2.93846e18) are not binary32-exact.

## Scripts

- `download.sh` validates the live record (id, DOI, title, published, cc-by-4.0) and the
  pinned file sizes and MD5s. It fetches `README.txt` and the 301,767,510-byte zip
  (MD5 `d63ad75faf11376781bcdc3468b924b9`) with resumable curl
  (`-C - --speed-limit 1024 --speed-time 120`, `.part` then rename). It then runs
  `zipfile.testzip()` (all CRCs) and checks the pinned set of 115 cube members and the
  ATN cube header.
- `build.sh` runs the synthetic parser self-test, then
  `scripts/tutrast_cube.py build`. The build stream-parses each member line by line and
  enforces the cube row layout: each (a, b) row of n_c values starts on a new line and
  ends at a line boundary. Every token is checked against a Fortran E-format regex, and
  the value count must equal n_a·n_b·n_c. It writes `<CODE>.bin`,
  `index/<id>/samples.jsonl` and `filtered/<id>/ingest_stats.json`.
- `verify.sh` re-checks the zip MD5 and re-parses every member with an independent
  bulk tokenizer. It byte-compares each sample and recomputes every index row (min/max
  from the stored float64, distinct count, fractions, sha256) from the stored bytes. It
  then checks the exclusion set, the floors, the 1e9-byte cap and the manifest totals.

All scripts honour `DATA_DIR` (default `.data`) and log to `$DATA_DIR/logs/<id>/`.
Python is pure standard library and runs with `-I`.

## Caveats

- This is computed data (a force-field energy field), not a measurement.
- Grid spacing and framework density differ between zeolites, so the share of
  repulsive nodes and the size of the wells vary. All grids are the same quantity,
  unit, code and text precision.
