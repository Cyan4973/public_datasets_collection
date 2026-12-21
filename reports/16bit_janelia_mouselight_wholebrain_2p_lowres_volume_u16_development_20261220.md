# Janelia MouseLight whole-brain serial two-photon low-resolution volume uint16 development

## Outcome

Accepted `janelia_mouselight_wholebrain_2p_lowres_volume_u16`. Each sample is one brain's complete channel-0 low-resolution whole-brain fluorescence volume from the Janelia MouseLight serial two-photon tomography pipeline: `images/<date>/default.0.tif`, the coarsest (level 0) Horta 2-D octree rendering.

This family is distinct from the accepted `janelia_mouselight_neuron_trees_32bit`. That recipe comes from the same bucket but holds traced SWC neuron coordinates. This recipe holds the voxel intensities of the imagery itself. No accepted local or downstream family contains MouseLight imagery or any whole-organ light-microscopy volume.

## Source and rights

- Source: AWS Open Data bucket `janelia-mouselight-imagery` (us-east-1), read anonymously over HTTPS.
- Bucket README: `default.0.tif` is "a TIFF format file containing single channel of entire image in low resolution used for 2-D viewer".
- License: CC BY 4.0. The awslabs open-data-registry `datasets/janelia-mouselight.yaml` declares `License: "[Creative Commons Attribution 4.0 International](...)"` for the resource `arn:aws:s3:::janelia-mouselight-imagery` ("Imagery and Metadata"). `download.sh` re-fetches the YAML and fails if the ARN or that license line disappears.
- Pinning: the 10 objects are pinned in `sources.tsv` by key, byte size, S3 ETag (multipart MD5, recomputed locally at an 8 MiB part size) and TIFF geometry. Source bytes total 699,636,864.

## Shape and conversion

- One natural record is one brain's whole `default.0.tif`: a multi-page, uncompressed, little-endian, 16-bit grayscale TIFF with one page per z-section.
- Strips are concatenated in StripOffsets order and pages in IFD-chain order, giving a z/y/x volume. Values are copied unchanged.
- Every page is asserted to have:
  - II byte order and BitsPerSample 16;
  - SamplesPerPixel 1 and Compression 1;
  - PlanarConfiguration 1, Predictor 1 and SampleFormat 1;
  - no tiles and constant width and height;
  - exact strip byte counts and consistent PageNumber.
- The value 0 is the renderer's native padding outside the imaged tissue. It is kept, and the per-volume zero fraction is recorded in the index.
- Era restriction (homogeneity):
  - Kept: the 17 brains dated 2018-04-03 to 2021-06-06 that share one writer layout (strip data before each IFD, PlanarConfiguration 1, PageNumber), a PMT baseline (nonzero p01) of about 10.8k to 12.9k, and saturation at 65,520.
  - Excluded: the older PlanarConfiguration-2 writer, a Deflate file, a 10-bit file, the 32k and 21k baseline-offset brains, the later 65,532-saturation digitiser, and one byte-identical duplicate (2020-07-25 = 2020-11-26).
  - Selected: 10 of the 17, at even date-rank positions `round(i*16/9)`. All 17 would be about 1.26 GB, above the cap.
- `default.1.tif`, the second fluorophore channel, is never fetched.

## Accepted output

- Primary series: `mouselight_ch0_lowres_volume_u16` (uint16, little-endian, native_numeric).
- Samples: 10 brains: 2018-04-03, 2018-12-01, 2019-08-08, 2019-09-06, 2019-10-31, 2020-01-13, 2020-02-24, 2020-04-15, 2020-11-26 and 2021-06-06.
- Primary values: 349,614,080
- Primary bytes: 699,228,160
- Minimum sample: 24,514,560 values (2019-10-31, 160x336x456)
- Median sample: 33,933,312 values
- Maximum sample: 54,104,064 values (2020-11-26, 168x592x544)
- Shapes: 128 to 200 pages, 336 to 592 rows, 456 to 544 columns, recorded per sample as `shape_zyx`.
- Per-volume statistics:
  - zero fraction 0.372 to 0.554;
  - nonzero p01 10,835 to 12,812;
  - nonzero p50 11,626 to 23,162;
  - nonzero p99 12,679 to 37,451;
  - 12,414 to 53,512 distinct values;
  - max 65,520, except 2018-04-03 at 65,535.
- Strict v2: STRONG. Nearest family is local `bia_sbiad2418_falcon_flim_lifetime_u16` at fdist 0.547, then TCIA lung PET u16 at 0.563 and TCIA RT dose u16 at 0.58. best_bf is 2.385 with top op `zl.sparse_num`; gap_pct is +0.21. No redundant series, no sibling clones, no interleave warnings.

## Judge checks

- **Gate:** I ran `tools/autocollect/gate.py`. PASS with no warnings; the primary totals match the manifest.
- **Verify:** I ran `verify.sh` myself. It passed in 16.8 s: selftest ok, every page byte-compared against a separate IFD reader, and index statistics and SHA-256 recomputed. `build.sh` reads only `.data/downloads`. The build log shows all 10 ETags reproduced with an 8 MiB part size.
- **Bytes:** I read each sample's middle page with stdlib `array`.
  - Zero share is 0.14 to 0.46.
  - No nonzero value lies below 8,000; nonzero minima are 10,664 to 12,531, so padding and tissue are cleanly separated.
  - The low 3 bits are uniform: averaged values, not shifted codes.
  - Saturation is at 65,520.
  - An ASCII thumbnail shows brain anatomy, with zeros outside the tissue.
  - Page MD5s show no duplicate page within a volume and none shared across brains.
- **TIFF tags:** I dumped the raw tags of all 10 sources. There is no ImageDescription, SMin/SMax or calibration tag. Nine files carry harmless WhitePoint and PrimaryChromaticities tags. 2018-04-03 lacks them, a minor writer-version difference that matches its documented saturation at 65,535 (266 of 24.8M voxels). Its baseline and pixel layout match the era.
- **Fill warning:** I reproduced it. The gate's four centred 65,536-value windows per file contain 0.61 to 0.91 zeros, because they fall near the narrow front and back of the brain; the maximum over the gate's six files is 0.85, on 2020-01-13. Whole-volume zero fraction is at most 0.554. The padding is the native out-of-tissue value (only tissue-bearing tiles are acquired and rendered) and is spatially contiguous. Justified and kept.
- **Rights:** I read the fetched registry YAML. CC BY 4.0 is declared for the exact bucket ARN that holds the imagery. No credentials appear in any script, and the data is mouse tissue, so there is no personal data.
- **Novelty:** `novelty.py --url` (bucket and mouselight) finds no imagery matches; only the SWC tracing families match. `--type serial_two_photon_tomography_volume --archive janelia-mouselight-imagery` returns 0. The nearest vocabulary types are fluorescence_microscopy_image (BBBC, 2-D widefield) and twophoton_movie (AIND, in-vivo raw). Both are the same broad fluorescence modality, so this is labelled new_source rather than new_modality.
- **Homogeneity and volume:** one channel, one product level, one writer and digitiser era, with a baseline band enforced in both build and verify. The 10 whole-brain natural samples total 699 MB with an extraction ratio of about 1.0. The selection is bounded by the 1 GB cap, out of the 17 homogeneous brains available.
