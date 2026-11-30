# DDACS DP600 deep-drawing blank shell-element stress histories (float64)

Source: *Deep Drawing and Cutting Simulations (DDACS) Dataset*, Baum & Heinzelmann,
University of Stuttgart DaRUS, doi:[10.18419/DARUS-4801](https://doi.org/10.18419/DARUS-4801),
version 3.0, **CC BY 4.0** (dataset-level Dataverse license, all 23 files).
Code and docs: <https://github.com/BaumSebastian/DDACS>.

## What is collected

About 32,000 LS-DYNA simulations of deep drawing (OP10) and cutting (OP20) a
DP600 dual-phase steel blank into a modified quadratic cup (210 mm long, 30 mm
draw depth). Three base geometries (concave, convex, rectangular), each at 2
geometry corners (curvature radius, bottom radius, wall angle), times the full
product of material scaling (9), sheet thickness (6), friction (11) and
blank-holder force (9). One simulation is one `<index>.h5` file (~19.8 MB),
STORED inside 18 ZIP64 "corner packages" of 18.6-44.3 GB.

One sample = one simulation's `/OP10/blank/element_shell_stress` with the
all-zero initial state removed:

| axis | size | meaning |
|---|---|---|
| timestep | 3 | intermediate forming, end of stroke, after springback (source t=1..3) |
| element | 11,025 | quadrilateral shell elements of the blank |
| layer | 3 | mid-surface, lower and upper points of a 7-point through-thickness rule |
| component | 6 | sxx, syy, szz, sxy, syz, szx |

595,350 little-endian float64 values (4,762,800 bytes) per sample, 96 samples,
457,228,800 bytes in total. Values span about -820 to +820 (MPa in the
mm-tonne-s LS-DYNA unit system; the Croissant metadata says "Pa").

## Selection

`selection.tsv` pins 96 simulations: rddac rows excluded, 16 per geometry
corner at even index strides (`scripts/select_sims.py`). This covers all 3
geometries, all 6 corners, all 18 corner zips and every level of the 4 swept
material/process parameters. `download.sh` re-derives the selection from the
pinned parameter table and the live central directories and stops on any
difference. `discover.sh` documents how the table was produced. It is a
metadata-only helper and not part of the acquisition path.

## Pipeline

* `download.sh`: Dataverse JSON (license, title, pinned file ids, sizes and
  md5s), process parameters (`?format=original`) and Croissant `metadata.json`
  (sha256-pinned), one 512 KiB tail range per corner zip (ZIP64 EOCD + central
  directory), then one range per member (local header + STORED data). The
  local header's own name/extra lengths are parsed, and size and CRC32 are
  checked against the central directory. Only the `.h5` is kept. Every request
  starts from `api/access/datafile/<id>`, because the signed S3 redirect
  expires. Ranges resume by appending and are bounded by stalls
  (`--speed-limit/--speed-time`), with `--max-filesize` as a guard against
  servers that ignore the Range header. About 1.92 GB in total.
* `build.sh`: synthetic self-test, then the pure-stdlib HDF5 decoder
  (`scripts/ddacs_h5.py`: superblock v0, symbol-table groups, v1 object
  headers, v1 chunk B-tree, inflate then unshuffle, partial edge chunks along
  11025 = 7 x 1379 + 1372). It requires shape (4,11025,3,6) and LE binary64,
  requires the t=0 slab to be exactly zero, drops that slab, and writes the
  rest bit-for-bit.
* `verify.sh`: re-decodes and byte-compares every sample, then checks the
  index rows, sha256, stored-dtype min/max, finiteness, distinct-value floors
  and duplicates. It also cross-checks the springback state against the
  separately chunked `/OP10/blank/element_shell_stress_all_ipt` dataset:
  layers 0/1/2 must equal integration points 3/0/6 bit-for-bit. This was
  confirmed on the preview file 258864.h5 and on corner member 203316.h5.

## Caveats

* t=0 (undeformed blank, 25% of the source array) is exactly zero in every
  file and is dropped consistently. After that, the zero fraction is ~0.
* The springback state (3rd timestep) carries about 5-6 significant decimal
  digits stored as binary64, while the two forming states use the full
  mantissa. This is upstream content, kept as-is within the natural record.
* OP20 (cutting) and all other fields (strain, plastic strain, thickness,
  forces, nodal kinematics) are deliberately excluded to keep one quantity.
