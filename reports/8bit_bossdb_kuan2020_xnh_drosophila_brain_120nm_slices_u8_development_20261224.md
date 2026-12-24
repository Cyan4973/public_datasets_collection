# BossDB Kuan/Phelps 2020 XNH whole Drosophila brain, 120 nm, uint8 slices: development

## Outcome

Accepted `bossdb_kuan2020_xnh_drosophila_brain_120nm_slices_u8`. It holds whole XY slices of the X-ray holographic nano-tomography (XNH) reconstruction of a heavy-metal-stained adult *Drosophila* brain. The volume was imaged at ESRF ID16A and published by Kuan, Phelps et al. (Nature Neuroscience 23, 1637-1643, 2020). The values are native uint8 at 120 nm isotropic voxels.

This is the corpus's first XNH (phase-contrast nano-tomography) source. The only other 8-bit reconstructed-CT family, `zenodo_esrf_mxene_aerogel_microct_slices_u8`, is absorption micro-CT of a material sample and has Strict v2 verdict WEAK. This family measures OK: nearest family at fdist 0.279, production gap -6.3%.

## Source and rights

- Layer: `precomputed://https://bossdb-open-data.s3.amazonaws.com/kuan_phelps2020/drosophila_brain_120nm/drBrain_120nm_rec`
  - `info` is 1,942 B, SHA-256 `07ef2442dcc6e84c04b655df60468ea4f65387f82e4a49c594ca5e78a6ee846c`.
  - It declares uint8, 1 channel, scale 0 `120.0_120.0_120.0`, encoding raw, size 3584x3584x3200 and chunks of 512x512x16.
- Populated depth: 175 complete chunk rows (z 0..2799) out of 8,575 listed keys.
- Chunks: 980 objects (20 rows x 7x7), 1,519,227,659 stored bytes, each pinned by key, stored size and MD5 (single-part ETag). All 980 arrived as stored gzip and were MD5-checked; there was no decoded fallback.
- License: CC BY 4.0. The DataCite record of DOI 10.60533/BOSS-2020-LCIP has rightsIdentifier `cc-by-4.0` (legalcode URI) and url https://bossdb.org/project/kuan_phelps2020. The volume sits under the bucket's `kuan_phelps2020/` project prefix. The bucket mixes licences by project, so only the project DOI is relied on, and `download.sh` re-checks it.

## Shape and conversion

- Natural record: one reconstructed XY tomographic slice.
- Conversion:
  1. Gunzip each chunk to 4,194,304 bytes.
  2. Read it in Neuroglancer Fortran order (`x + 512*(y + 512*z)`).
  3. Tile the 7x7 chunk planes of one z into a 3584x3584 plane, y outer and x inner.
  4. Crop to the 3200x3200 reconstructed extent and write the values unmodified as uint8, x fastest.
- The crop removes the layer's padding up to the 512 chunk grid. Every voxel with x >= 3200 or y >= 3200 is exactly 0; build and verify fail otherwise. Verify also requires the last kept row and column to be non-zero.
- Selection: 20 rows at row index `8 + round(i*158/19)` over the inner rows 8..166, taking offsets 0 and 8 of each row. That gives z0 = 128 … 2656 and slices z = 128 … 2664.
- The near-constant value 218 outside the circular reconstruction field of view is genuine reconstruction output and is kept.

## Accepted output

- Primary series: `xnh_drosophila_brain_120nm_slice_u8`, uint8, native_numeric
- Samples: 40 (all 3200x3200)
- Primary values and bytes: 409,600,000
- Median sample: 10,240,000 values
- Distinct values: 256 in every slice; min 0, max 255
- Order-0 entropy: 5.31-5.91 bits per slice
- Top value: 218 at 24.6-25.6% (outside the field of view only)
- Download: 1.52 GB stored gzip, 3.7:1 versus kept, because a 16-deep chunk row is the minimum fetch unit
- Strict v2: OK. Nearest `dea_ls_fc_npv_non_green_vegetation_percent_u8` at fdist 0.279, best_bf 2.24, gap -6.34%. No redundant, sibling, fill or interleave flags.

## Judge checks

- `gate.py`: PASS, no warnings.
- `verify.sh`: run by me, `verify_ok samples=40 bytes=409600000` in 53 s. It covers:
  - chunk MD5s and the decoded-chunk SHA-256 table
  - independent zlib re-derivation compared byte for byte
  - the zero-pad and tight-crop checks
  - index SHA-256 and min/max, uniqueness, and degeneracy
- Download log: `chunks_ok n=980 stored_gzip_md5_checked=980 decoded_fallback=0`. Build log: selftest OK, `build_ok samples=40 bytes=409600000`.
- Bytes, inspected with stdlib Python:
  - Downsampled previews of z128, z1456 and z2664 show a coherent circular tomographic field of view with brain tissue in resin, and a full-resolution centre crop shows neuropil texture.
  - Across the 512-voxel chunk seams (x and y), the mean absolute difference equals the within-chunk neighbour difference, so the Fortran-order assembly is correct.
  - The 218 constant occupies only the corner blocks outside the circle.
  - z0 vs z0+8 differ by a mean of 9.5-17.8 grey levels with 3-7% equal voxels, about the same as an 8-pixel lateral shift, so they are not near-duplicates.
- Rights: I fetched the DataCite JSON myself (CC BY 4.0, project URL, Kuan et al. creators). The anonymous bucket listing shows `drosophila_brain_120nm/` under `kuan_phelps2020/`. The AWS registry confirms licences are per project. No credential patterns appear in any script.
- Novelty:
  - `novelty.py --url` crashes on an unrelated malformed recipe URL (tooling bug), so I re-ran it from a /tmp copy that skips URLs it cannot parse.
  - Same host only for the two MICrONS segmentation recipes. Term hits only on the unrelated optical-hologram families.
  - No registry or downstream XNH entry.
  - `--type ct_reconstructed_slice` lists only `tcia_nsclc_radiomics_ct_i16` and the WEAK mxene micro-CT family. The instrument line and archive are new.
- Homogeneity: one specimen, one acquisition, one reconstruction, one scale and one export mapping. The outside-FOV level of 218 is identical in all slices.
