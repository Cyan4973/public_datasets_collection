# AM Bench 2022 DREAM.3D grain segmentation FeatureIds (int32 section planes)

Grain-ID maps from the 3D EBSD serial-sectioning reconstructions of the
AM Bench 2022 laser-powder-bed-fusion nickel superalloys, published by NIST:

| volume | record | file | FeatureIds dims [z, y, x, c] | z spacing | grains (tuples) |
|---|---|---|---|---|---|
| `in625` | [mds2-2765](https://doi.org/10.18434/mds2-2765) v1.1.1 | `Serial Sectioning/Reconstructed Data/AlignedEBSDStack 1um OrientationAnalysis_2deg.dream3d` (17,380,486,886 B) | [510, 900, 900, 1] | 1.8 um | 324,615 |
| `in718` | [mds2-2767](https://doi.org/10.18434/mds2-2767) v1.2.1 | `Reconstructed Data with Analysis/9 - EBSD_1um_OrientationAnalysis_2deg.dream3d` (13,799,285,245 B) | [525, 849, 734, 1] | 2.12 um | 620,398 |

Each section was polished, mapped by SEM-EBSD at 1 um, aligned into a volume,
and segmented in DREAM.3D into grains with a 2 degree misorientation
tolerance. `CellData/FeatureIds` holds one int32 per voxel: 0 = unindexed,
masked or outside the specimen; 1..N-1 = grain ID, numbered over the whole
volume (so IDs reach ~324k / ~620k and use about 19-20 bits).

One series, `feature_ids_i32`. One sample = one whole reconstructed section
plane (one z index of the DREAM.3D ImageGeometry), row-major (y, x),
little-endian int32, copied byte for byte from the file. IN625 planes are
900 x 900 (810,000 values, 3,240,000 B), IN718 planes are 849 x 734
(623,166 values, 2,492,664 B). Different plane shapes, same quantity, unit,
voxel lattice (1 um in-plane) and segmentation process.

## Selection

- Planes z = 0, 10, 20, ... of each volume: 51 (IN625) + 53 (IN718) = 104
  planes fetched, 297,351,192 bytes.
- Fixed missing-value rule: a plane whose zero-voxel fraction is >= 0.80 is
  skipped (specimen ends). In the realized build only IN718 z = 0 (99.46%
  zeros, 83 distinct IDs) is skipped, giving 103 samples (51 IN625 + 52 IN718),
  294,858,528 bytes, as the manifest states. Kept planes keep every voxel,
  including the zero background: zero fraction 0.070-0.779 across samples
  (median 0.407); the highest is IN718 z = 520 (0.779, 963 distinct IDs),
  just under the threshold.
- Excluded: the 2 um resampled OrientationAnalysis files, the identical second
  copy of the IN625 file under `Reconstructed Data with Analysis`, the 1 um
  files without analysis, and every other cell array (Phases, EulerAngles,
  KAM, misorientations, IPF colours, SampleVoxels) and feature table.

## How it is fetched (no whole-file download)

`data.nist.gov/od/ds/...` answers with a 302 to
`nist-oar-cache.s3.amazonaws.com`, which serves HTTP Range requests (206).
`download.sh`:

1. runs the parser self-tests (`scripts/selftest_h5range.py`, synthetic HDF5
   with dense links, fractal heaps, v2 B-trees, checksums);
2. fetches both RMM records and checks id, title, license
   (`https://www.nist.gov/open/license`), accessLevel `public`, and the listed
   size and sha256 of each pinned file;
3. probes each file with a one-byte range GET (`-L`) and records its ETag; every
   later range must be 206 with `Content-Range: bytes S-E/<pinned size>` and
   that same ETag;
4. fetches the pinned metadata ranges of `meta_ranges.tsv` (about 3.8 KB per
   file, sha256 per range) and re-walks the HDF5 structure strictly from them:
   superblock v2 -> `/DataContainers/<container>/CellData` (dense link
   storage: Link Info -> fractal heap -> v2 name-index B-tree) -> `FeatureIds`
   object header. It must be int32 LE signed (`100800000400000000002000`),
   CONTIGUOUS layout, no filter pipeline, pinned dims and data address
   (IN625 7,022,778,391; IN718 5,561,894,271), `DataArray<int32_t>`;
   `CellFeatureData` TupleDimensions must be 324,615 / 620,398;
   `_SIMPL_GEOMETRY` DIMENSIONS (900,900,510) / (734,849,525) and SPACING
   (1,1,1.8) / (1,1,2.12). Every HDF5 lookup3 checksum is verified;
5. fetches each plane as one range `[addr + z*ny*nx*4, addr + (z+1)*ny*nx*4)`
   and rejects wrong lengths, negative IDs, IDs >= the tuple count and
   constant planes; writes `plane_receipt.tsv` (sha256 + ETag per plane).

The metadata ranges and pins were resolved once with
`python3 -I scripts/dream3d_featureids.py discover` (authoring only, curl
ranges, ~94-107 KB per file of 16 KB-aligned reads). The FeatureIds header
addresses are 4,957,277,519 (IN625) and 3,926,082,649 (IN718).

The S3 ETag is not pinned across runs (the `nist-oar-cache` objects are cache
copies whose ETag can change); integrity rests on the sha256-pinned metadata,
the HDF5 checksums, the exact Content-Range total, the per-run ETag
consistency and the semantic plane checks. Plane payloads cannot be
sha256-checked against the RMM whole-file hash because only ranges are fetched.

## Build and verify

- `build.sh` (local files only) re-walks the metadata, checks each plane
  against the receipt, applies the 80% zero rule, copies kept planes to
  `samples/<id>/feature_ids_i32/<volume>_z<NNN>.bin`, and writes
  `index/<id>/samples.jsonl` (min/max from the stored int32, zero fraction,
  distinct IDs, mean run length, share above 65,535, sha256, source byte
  range) plus `filtered/<id>/plane_stats.json` for all 104 planes.
- `verify.sh` does not reuse the build code or `h5range.py`: it parses the
  FeatureIds object header with its own minimal OHDR/OCHK parser, recomputes
  the plane plan from the decoded dims/address, decodes every plane with
  `struct`, re-applies the skip rule and ID domain, checks every sample is
  byte-identical to its plane and every index field, rejects samples with
  fewer than 100 distinct IDs or one ID covering >= 80%, and checks the
  manifest totals.

## Notes and caveats

- Grain IDs are labels, not magnitudes, like the accepted 32-bit
  segmentation label-map families (connectomics / nucleus labels). Their
  statistics differ: short runs (8-22 voxels), 2.5k-8k grains per plane,
  19-20-bit IDs, 34-51% zero background.
- Only two specimens (one per alloy); samples are planes of these two volumes.
  Planes 10 apart (18-21 um) still share columnar grains, so neighbouring
  samples are correlated but not duplicates.
- The IDs are emitted exactly as stored; no relabeling or compaction.
- License: NIST open license (17 U.S.C. §105, US Government work); the same
  records already back `nist_ambench2022_in718_ebsd_euler_angles_f32` and
  `nist_ambench2022_in625_ebsd_dictionary_osm_u8`, which read different files
  (per-section `.ctf` maps and raw-pattern HDF5), not the DREAM.3D
  reconstructions.

`scripts/h5range.py` and `scripts/selftest_h5range.py` are copied from
`datasets/hf_mdcath_md_trajectory_dssp_secondary_structure_codes_u8/scripts/`
with `sys.dont_write_bytecode` added.
