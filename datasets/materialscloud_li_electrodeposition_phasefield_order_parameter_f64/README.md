# Materials Cloud Li electrodeposition phase-field order parameter (float64)

Native float64 phase-field **order parameter xi** fields from Jeon, Yoon, Vegge
and Chang, *Phase-field investigation of lithium electrodeposition under
different applied overpotentials and operating temperatures*, Materials Cloud
Archive 2022.19, doi:10.24435/materialscloud:pb-vt (record `wdb6d-y2096`,
CC BY 4.0).

xi = 1 in the Li-metal anode and 0 in the 1M LiPF6 EC:DMC electrolyte. The
two meet at a diffuse interface whose tails decay exponentially over more than
100 decades (probe values go down to ~1e-109). Only about 17% of the values
are exactly representable in float32. One sample is the full 40,401-node field
of one run (temperature, overpotential) at one saved time step.

## Scope

| file | overpotential groups | order snapshots (incl. t=0) | kept |
|------|----------------------|-----------------------------|------|
| 333K.h5 (471,700,297 B) | 0.30..0.44 V: 126, 115, 93, 76, 63, 50, 36, 28 | 587 | 579 |
| 328K.h5 (549,365,352 B) | 0.30..0.44 V: 149, 128, 106, 88, 77, 55, 45, 33 | 681 | 673 |

The expected output is 1,252 samples × 40,401 values × 8 B = 404,656,416 bytes.
The download is 1.02 GB. Excluded:

- the other 12 temperatures (268–323 K, 0.63–5.2 GB each). Two temperatures
  already give ~405 MB, well above the ~100 MB per-family downstream
  selection.
- the `chem` and `pot` fields, which are normalized smooth potentials and a
  different quantity.
- `coordinates`, the node-to-position map.

## Selection policy (same code in build and verify)

- **t = 0.0 is dropped.** Every run starts from the same 21-level step profile
  (85% exact zeros). It is an initial condition, not solver output, and keeping
  it would add 16 near-binary duplicates.
- A snapshot is dropped if one value covers ≥ 80% of its nodes. The probe
  found none: the decoded first, middle and last snapshots of every group
  peak at 35%.
- A snapshot that is byte-identical to an earlier kept one is dropped (none
  expected).
- Any NaN or infinity is fatal.

Drop counts are recorded in `filtered/<id>/ingest_stats.json`.

## Decode

`scripts/h5lite.py` is a fail-closed, pure-stdlib reader for the HDF5 subset
these files use:

- superblock v0
- v1 group B-trees, SNOD symbol nodes and local heaps
- v1 object headers with continuation blocks
- dataspace, datatype and layout v3 (chunked) messages
- v1 chunk B-trees
- a deflate-only filter pipeline

Every order dataset must be `(40401,)` IEEE binary64 little-endian, in
1263-element chunks (32 per field), with filters exactly `[deflate]` and all
chunk filter masks 0. Anything else fails the build, including shuffle,
fletcher32, big-endian data and v2 headers. Padding in the final chunk is
truncated. Time keys such as `1.03` and `125.01` are sorted numerically.

`scripts/selftest_h5lite.py` runs before every build and verify. It
hand-assembles an HDF5 file with two-level group and chunk B-trees, a
continuation block, a padded edge chunk, subnormal and 1e-109 values, and
datasets that must be rejected (shuffle, fletcher32, a non-zero chunk mask,
big-endian). The reader was also checked against the scout's independent
decode of `323K.h5:/0.30/order/100.0`: 33,480 distinct values, 609 exact ones
and a float32-exact share of 0.171, all matching.

## Files

- `download.sh` validates the live record: id, DOI, title, published state,
  `cc-by-4.0` rights, and the pinned sizes and MD5s. It then fetches
  README.md, 333K.h5 and 328K.h5 with resumable curl (`-C -`,
  `--speed-limit/--speed-time`, `.part` files), checks size, MD5 and the
  HDF5 v0 superblock EOF, and logs the SHA-256 of each file.
- `build.sh` / `verify.sh` call `scripts/phasefield_order.py build|verify`.
  Verify re-decodes every snapshot, byte-compares every sample, re-derives
  every index row and the ingest stats, and checks the manifest's
  `sample_count` and `total_size_bytes`. It rejects constant samples, samples
  with fewer than 1000 distinct values or a single value at ≥ 80%,
  duplicates, and totals over 1e9 bytes.
- `probe.py` is author-phase only and is not used by build or verify. It
  walked the remote metadata with 8 KB range requests (about 8 MB per file)
  to count snapshots and sample the fill.

## Sample layout

`samples/<id>/li_phasefield_order_parameter_f64/<T>_ovp<ovp>_step<NNNN>_t<time>.bin`
holds 323,208 bytes of raw little-endian float64 in source node order.
