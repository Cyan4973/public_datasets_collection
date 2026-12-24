# Kuan/Phelps 2020 XNH whole Drosophila brain, 120 nm, whole XY slices, uint8

This recipe collects whole XY slices of the X-ray holographic nano-tomography
(XNH) reconstruction of a heavy-metal-stained adult *Drosophila* brain, imaged
at ESRF beamline ID16A and published by Kuan, Phelps et al. (Nature
Neuroscience 2020). BossDB hosts it as a Neuroglancer precomputed layer. Each
sample is one complete 3200 x 3200 slice of native uint8 reconstruction
values, x fastest then y, at the native 120 nm isotropic scale. 3200 x 3200 is
the reconstructed extent. The layer pads x and y with exact zeros up to its
3584 x 3584 chunk grid, and that pad is cropped away (see Decode).

## Source and version

- Layer: `precomputed://https://bossdb-open-data.s3.amazonaws.com/kuan_phelps2020/drosophila_brain_120nm/drBrain_120nm_rec`
  (project page https://bossdb.org/project/kuan_phelps2020, DOI 10.60533/BOSS-2020-LCIP).
- `info` is 1,942 B and SHA-256 pinned. It declares `data_type` uint8, one
  channel, `type` image. Scale 0 `120.0_120.0_120.0` has `encoding` raw, size
  [3584,3584,3200], 512x512x16 chunks and voxel_offset 0. The scale is
  unsharded, and chunk keys are absolute voxel ranges such as
  `1536-2048_1536-2048_1600-1616`.
- Populated range: the paginated listing of the mip-0 prefix has 8,575 keys.
  That is 175 complete z chunk rows of 7x7 chunks, z 0..2799; nothing is
  stored beyond z 2800 despite the declared 3200. Mip-0 objects date from
  2022-01-31. BossDB's later downsampling and the `_rechunked` copy (2025)
  do not rewrite mip 0.
- Selection (`discover.sh`): the outermost 8 chunk rows at each end of the
  populated depth (z < 128 and z >= 2672, top and bottom of the brain) are
  skipped. Then 20 rows are taken at row index `8 + round(i*158/19)`, which
  gives z0 = 128, 256, 400, 528, 656, 800, 928, 1056, 1200, 1328, 1456, 1584,
  1728, 1856, 1984, 2128, 2256, 2384, 2528, 2656. That is 980 chunk objects,
  1,519,227,659 stored bytes, each pinned by stored size and MD5 in
  `scripts/chunks.tsv`. The MD5 equals the single-part S3 ETag.
- Excluded: the downsampled 240/480/960/1920 nm scales, the rechunked copy,
  and the sibling kuan_phelps2020 XNH volumes (VNC/leg 50 nm, leg 75 nm,
  mouse cortex 30/40 nm). Those have other voxel sizes and contrast, and
  probes show a noisier regime there (H0 about 7.3-7.4 bits versus 6.2 here).

### Transfer encoding

The chunk objects are stored gzip-compressed (35 KB to 3.4 MB for 4 MiB of
voxels). Through an intercepting HTTP proxy, a plain GET that does not
advertise gzip came back decoded, with no `Content-Encoding` header (observed
2026-12-24). With `Accept-Encoding: gzip`, the stored gzip bytes come back
and their MD5 equals the ETag. `scripts/fetch_chunk.sh` therefore sends that
header explicitly and runs curl **without** `--compressed`. It resumes with
`-C -`, uses stall-based abort only (`--speed-limit 1024 --speed-time 120`,
no `--max-time`), and requires the pinned stored size and MD5. Any decoded or
truncated payload is refetched and then fails. As a fallback, if a proxy
still returns the decoded payload (exactly 4,194,304 bytes, no gzip magic), it
is kept as `<key>.raw` and accepted by decoded size, and a warning is logged.
Its stored MD5 cannot be checked. `download.sh` runs 4 fetches in parallel
(`JOBS`). It then decodes every chunk once (`xnh_slices.py validate`); each
must be exactly 512*512*16 = 4,194,304 bytes. The SHA-256 of each decoded
chunk goes to `downloads/<id>/chunk_decoded_sha256.tsv`, which `verify.sh`
re-checks. If every chunk fell back to decoded form, local download bytes
would be about 4.1 GB instead of 1.52 GB.

## License

The DataCite record for DOI 10.60533/BOSS-2020-LCIP
(https://api.datacite.org/dois/10.60533/boss-2020-lcip) is titled "Dense
neuronal reconstruction through X-ray holographic nano-tomography" and has url
https://bossdb.org/project/kuan_phelps2020. Its rightsList is "Creative Commons
Attribution 4.0 International", `rightsIdentifier` cc-by-4.0. `download.sh`
re-fetches the record and fails if the DOI, the project URL or the cc-by-4.0
identifier change. The bossdb-open-data bucket mixes licences by project.
Only this project's DOI record is relied on. Cite Kuan, Phelps et al., Nat.
Neurosci. 23, 1637-1643 (2020), doi:10.1038/s41593-020-0704-9, and BossDB.

## Decode

`scripts/xnh_slices.py` uses only the standard library.

1. Neuroglancer `raw` encoding is the Fortran-order array (x, y, z, c=1).
   Byte index = `x + 512*(y + 512*z)` inside a chunk.
2. For each selected row z0 and offset o in {0, 8}, plane o of each chunk
   (i, j) is copied row by row to plane offset `(512j + y)*3584 + 512i`.
3. Chunk-grid pad crop. In the build run, every voxel with x >= 3200 or
   y >= 3200 is exactly 0 in all 40 planes. That is 20.3% of each 3584^2
   plane, and 1 - (3200/3584)^2 = 0.203. Inside the 3200^2 block only about
   100-4,000 voxels per slice are 0, which is ordinary clipping. So this is
   ingest padding to the 512 grid, not reconstruction output. Build and verify
   both fail if any pad voxel is non-zero. The 3200 x 3200 top-left block is
   written with its values unchanged, 10,240,000 bytes, as `z<zzzz>.bin`.
   Verify also requires the last kept row and column to contain non-zero
   voxels, so the crop is tight. The near-constant region outside the circular
   reconstruction field of view (value 218, about 25% of each slice) is
   genuine reconstruction output and is kept.
4. `selftest`, run by `build.sh`, uses a synthetic 3x2 grid of 5x3x4 chunks
   with `f(x,y,z)` in absolute coordinates. It checks assembly at offsets
   0/1/3, an independent per-voxel path, that a C-order reading would differ,
   that non-gzip `.gz` payloads and short `.raw` payloads are rejected, and
   that the crop keeps the exact block while rejecting a non-zero voxel in the
   right margin, the bottom margin or the margin corner. During authoring, a
   harness also ran `validate`/`build`/`verify` end to end on a reduced
   geometry (8x6x16 chunks, 3x2 grid, 20 rows) and confirmed that a one-bit
   tamper of a sample or of a `.raw` fallback chunk is detected.

## Degeneracy rule (build and verify)

A slice is fatal if any one value fills at least 80% of it, if it has fewer
than 64 distinct values, or if its central 1024x1024 region is flat (one value
at 50% or more, or fewer than 64 distinct values). There is no silent
dropping. In the build, every slice has 256 distinct values. The most common
value is 218, the constant outside the circular field of view, at 24.6-25.6%.
Order-0 entropy is 5.31-5.91 bits. `filtered/<id>/build_stats.json`
records per-slice min/max/distinct/top-fraction/H0/mean.

## Verify

`verify.sh` re-checks the info SHA-256, all 980 chunk MD5s (or the decoded
size of any `.raw` fallback) and the decoded-chunk SHA-256 table. It re-derives
every slice independently: `zlib` with gzip wbits, a memoryview strided copy,
and a byte comparison. It spot-checks 64 voxels per chunk against the
Fortran-order formula. It also checks index fields, SHA-256, min/max, that all
slices are distinct, the degeneracy rule, and the manifest's `sample_count`
(40) and `total_size_bytes` (409,600,000). It also checks the all-zero pad
and that the crop is tight.

## Scope and caveats

- 40 slices from 20 rows spanning the inner populated depth (z 128..2671). The two slices of
  a row are 8 voxels (960 nm) apart. They are correlated, but neurites at this
  resolution change visibly across 1 um. The download is about 1.52 GB stored
  for 0.41 GB kept, because one 16-deep chunk row has to be fetched to obtain
  any slice in it.
- The 8-bit values are the authors' export as ingested by BossDB. Any
  windowing to 8 bits happened upstream.
- Novelty: there is no XNH or nano-tomography source in the local corpus,
  registry, ledger or downstream (term-only `novelty.py` run; the `--url`
  mode crashes on an unrelated malformed recipe URL). The same host is used
  only by the two MICrONS segmentation-label recipes (u32/u64, other objects).
  The nearest 8-bit families by modality are `zenodo_esrf_mxene_aerogel_microct_slices_u8`
  and `empiar_13192_sbfsem_vessel_slices_u8`. Probe statistics suggest a
  smoother, more compressible signal than either. Build-phase `zlsim.py gate`
  (Strict v2) verdict: OK, not redundant, with no fill, sibling or interleave
  warnings. The nearest family is DEA fractional cover NPV u8 at fdist 0.279,
  over the 0.15 threshold, and neither the mxene nor the SBF-SEM family is
  among the 10 nearest. own best_bf 2.24, production gap -6.3%.
