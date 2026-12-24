# AM Bench 2022 DREAM.3D grain FeatureIds int32 development

## Outcome

`nist_ambench2022_dream3d_ebsd_grain_feature_id_i32` is accepted. It holds the DREAM.3D grain-segmentation label rasters (`CellData/FeatureIds`) of the two AM Bench 2022 laser-powder-bed-fusion nickel superalloy 3D EBSD reconstructions (IN625 and IN718), one whole section plane per sample.

This family is distinct from the accepted sibling recipes from the same records:
- `nist_ambench2022_in718_ebsd_euler_angles_f32` emits Bunge Euler angles from per-section `.ctf` text.
- `nist_ambench2022_in625_ebsd_dictionary_osm_u8` emits OSM maps from per-section `.ctf` text.

Neither reads the `.dream3d` reconstructions, and neither emits a grain segmentation. In the corpus vocabulary the material is a 32-bit segmentation label map, which is a known modality (connectome, nucleus and FreeSurfer labels). The content is new: orientation-based grain segmentation of a metal polycrystal. It is therefore labelled `new_content_same_modality`.

## Source and rights

| volume | record | file | size | sha256 (RMM) |
|---|---|---|---|---|
| in625 | ark:/88434/mds2-2765 v1.1.1 | `Serial Sectioning/Reconstructed Data/AlignedEBSDStack 1um OrientationAnalysis_2deg.dream3d` | 17,380,486,886 B | `78d54569…d6d72f` |
| in718 | ark:/88434/mds2-2767 v1.2.1 | `Reconstructed Data with Analysis/9 - EBSD_1um_OrientationAnalysis_2deg.dream3d` | 13,799,285,245 B | `55fd4a44…560f8a` |

- **License:** both RMM records declare `https://www.nist.gov/open/license` with `accessLevel` public. The license page says NIST works are not subject to US copyright and grants worldwide rights to copy, modify and distribute, with attribution to NIST and a change notice on modified works.
- **Per-run checks:** `download.sh` re-checks the record id, title, license, accessLevel, and the listed size and sha256 of each pinned file on every run.
- **Integrity:** data.nist.gov returns a 302 to `nist-oar-cache.s3.amazonaws.com`, which serves Range requests. Every range must be a 206 with the exact `Content-Range` total and the per-run ETag. The S3 ETag is not pinned across runs. Integrity instead rests on four things: the RMM size and sha256, the 37 sha256-pinned metadata ranges, the HDF5 checksums verified by a strict walk, and semantic checks on each plane.

## Shape and conversion

- **Source layout:** FeatureIds is `H5T_STD_I32LE` (signed), CONTIGUOUS, with no filter pipeline.
  - IN625: dims `[510, 900, 900, 1]` at byte 7,022,778,391.
  - IN718: dims `[525, 849, 734, 1]` at byte 5,561,894,271.
  - Geometry SPACING is (1, 1, 1.8) and (1, 1, 2.12) um.
- **Natural record:** one reconstructed serial-sectioning plane, i.e. one z index. It is the contiguous C-order range `[addr + z·ny·nx·4, +ny·nx·4)`, copied byte for byte: no relabeling, compaction or width change.
- **Values:** 0 is DREAM.3D's "no feature" label (unindexed voxels or the canvas outside the specimen). Values 1..N-1 are randomized grain IDs over the whole volume.
- **Selection:** planes z = 0, 10, 20, … of each volume (104 fetched). Planes with 80% or more zeros are skipped by a fixed rule; only IN718 z = 0 (99.46% zeros) is dropped.
- **Excluded:** the 2 um resampled files, the duplicate IN625 copy, and every other cell array or feature table.

## Accepted output

| | IN625 | IN718 | total |
|---|---|---|---|
| samples | 51 | 52 | 103 |
| plane shape (y×x) | 900×900 | 849×734 | — |
| bytes | 165,240,000 | 129,618,528 | 294,858,528 |
| zero fraction | 0.308–0.528 | 0.070–0.779 | median 0.407 |
| distinct IDs / plane | 2,448–6,231 | 963–11,009 | — |
| max ID | 324,614 | 620,392 | — |
| mean x-run (voxels) | 10.1–23.9 | 6.3–43.4 | — |
| share > 65,535 | 0.36–0.57 | 0.21–0.84 | — |

- Primary values: 73,714,632 (median sample 623,166 values).
- Fetched plane bytes: 297,351,192 (104 planes), plus about 7.6 KB of pinned metadata ranges and about 8.4 MB of RMM JSON.
- SHA-256 over the concatenated per-sample sha256 values, in index order: `797ba6f45c16406f47ef6df3278dd3ac797797818489e53ca812f91facee825f`.
- Strict v2: STRONG. Nearest family is `hf_acmetrace_kalos_dcgm_fb_used_mib_u32` (fdist 0.655, d_bf 0.21, c_top3 0.45); best_bf 47.7 via `zl.field_lz`; gap_pct -2.29. There are no redundant-series, sibling-clone, fill or interleave flags.

## Judge checks

- **Gate:** `gate.py` passes with no warnings.
- **Verify:** I ran `verify.sh` myself and it reports `verify=ok samples=103 total_bytes=294858528`. The verifier uses its own OHDR/OCHK parser and struct decoding, not the build code.
- **Build is local-only:** `build.sh` invokes only the selftest and `build_featureids.py` on local pieces. The only network path is the authoring-only `discover` subcommand, which is never called. No credentials appear in any script.
- **Copied helpers:** `h5range.py` is identical to the accepted mdCATH copy. `selftest_h5range.py` differs only by `sys.dont_write_bytecode`.
- **Bytes:** I decoded six planes with `struct` and scanned all 103.
  - IDs are always within `[0, tuple count − 1]`.
  - Non-zero medians sit at about half the max, which shows randomized labels.
  - 0.886–0.978 of voxels equal the voxel one row below, which confirms nx = 900 and nx = 734 and C-order plane extraction.
  - Planes 10 apart share 0.001–0.62 of non-zero labels and 0.16–0.81 of all voxels, so they are correlated but not duplicates.
  - The zero background is a canvas around the specimen plus unindexed voxels. It is the source's documented label, with a maximum of 0.779, below the fill threshold.
- **Width:** int32 is native. Up to 84% of voxels per plane exceed u16, so the width is not hollow. The top byte is always 0, but there is no narrower standard width.
- **Rights:** confirmed from the local RMM JSON (license, accessLevel, file size and sha256) and from the nist.gov/open/license page.
- **Novelty:** `novelty.py --url` crashes inside the tool (Invalid IPv6 URL), so I grepped manifests. mds2-2765/2767 appear only in the two sibling `.ctf` recipes. `--terms` found no DREAM.3D or FeatureIds family locally or downstream, and `--type polycrystal_grain_id_map` found 0 matches. The `segmentation_label_map` type already has 32-bit members, hence `new_content_same_modality`.
- **Caveats:**
  - There are only two specimens; that is the whole AM Bench 2022 serial-sectioning EBSD scope, covered across z.
  - Plane payloads cannot be hashed against the whole-file sha256.
  - The ETag is consistent within a run but not pinned across runs.

  None of these blocks acceptance.
