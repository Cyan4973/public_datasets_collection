# capella_sm_vv_slc_cint16_real_component_i16

The real (in-phase, I) component of the native CInt16 pixels of 18 whole
Capella Space X-band **Stripmap VV single-look-complex (SLC)** images from the
Capella Open Data bucket (CC BY 4.0, AWS Open Data). Each sample is one
whole image, emitted as row-major little-endian int16.

## Source

- Registry: <https://registry.opendata.aws/capella_opendata/>. The licence
  comes from the registry YAML
  <https://raw.githubusercontent.com/awslabs/open-data-registry/main/datasets/capella_opendata.yaml>:
  `License: [CC BY 4.0]`, `ARN: arn:aws:s3:::capella-open-data/data/`,
  `RequesterPays: False`. The same evidence backs the accepted
  `capella_cphd_pvp_arp_state_vectors_f64`.
- Objects: `https://capella-open-data.s3.amazonaws.com/data/YYYY/M/D/<name>/<name>.tif`,
  name `CAPELLA_Cnn_SM_SLC_VV_<start>_<stop>`. All are fetched anonymously.

## Selection (`discover.sh`, `scripts/discover.py`; metadata only)

The bucket listing (2026-12-20, 12,243 keys under `data/`) has 118 SM VV SLC
GeoTIFFs. For each one, `discover.sh` fetched the 8-byte header plus the IFD
region and parsed the TIFF tags and the Capella JSON (tag 270). A file is
eligible when all of these hold:

- the single IFD is at the file tail;
- BitsPerSample 32, SampleFormat 5 (complex int = GDAL CInt16), SamplesPerPixel 1;
- Deflate (259=8), no predictor, chunky, 512x512 tiles;
- the JSON says `product_type` SLC, `collect.mode` stripmap, polarisation V/V,
  `image.data_type` CInt16, `rows`/`columns` = TIFF height/width;
- processor `software_version` is 2.61.x-2.64.x.

96 files are eligible. 22 are excluded: 21 come from processors 2.41.0-2.60.3
(19 of them use the older layout with the IFD at the head), and 1 comes from
2.65.0. Eligible files are ordered by I-plane bytes (width·height·2), smallest
first, and taken whole while the cumulative size stays ≤ 985,000,000 bytes.
That gives **18 images**:

- satellites C09 ×6, C10 ×5, C13 ×3, C14 ×3, C15 ×1;
- collects 2024-09-22 to 2024-12-09;
- 1871×5026 to 5754×8410 pixels (9.4 M to 52.9 M values);
- 1,484,903,935 download bytes and 982,266,746 primary bytes.

`discovery_probes.tsv` records every candidate and its status. `sources.tsv`
pins the selected files: size, S3 multipart ETag, IFD offset, dimensions,
processor version, scale factor and URL.

## Conversion

Each tile is decoded in TileOffsets order:

1. zlib-inflate the tile to 512·512·4 bytes;
2. read it as little-endian int16 pairs (I, Q);
3. keep I;
4. crop the edge-tile padding;
5. write the image rows top to bottom.

No scaling or offset is applied. Capella's per-image `scale_factor`
(2.2e-5 to 1.6e-2) maps the DN amplitude to calibrated beta-nought amplitude.
It differs between images, is kept only in the index and in
`filtered/<id>/image_metadata.jsonl`, and is not applied.

**Q is not emitted.** It is the symmetric sibling component: same
processing, same zero-mean speckle distribution. Emitting only I keeps one
homogeneous scalar stream per series and avoids a sibling clone.

Missing values: Capella SLC declares no no-data value. Zero pixels are kept.
The index reports the exact-zero I fraction and the joint I=Q=0 fraction for
each image (realized build: I zeros 0.01-1.5%, joint I=Q=0 0-0.7%). In the
four images with the most zeros, no row is more than 50% zero, and the first
and last 16 rows have about the same zero rate as the middle rows. So the
zeros are low-amplitude quantisation, not no-data borders. Build and verify
reject an image whose I plane is constant or more than 25% zeros.

## Scripts

- `download.sh` does a liveness check, then a resumable curl of each pinned
  object (`-C -`, stall detection, `.part` then rename). `scripts/recipe.py
  validate` then checks the exact size and the S3 multipart ETag (8 MiB parts,
  recomputed locally). It also checks the TIFF layout and the JSON regime
  against `sources.tsv`, and requires that the first tile row inflates to
  non-constant pixels.
- `build.sh` runs a decoder self-test on synthetic CInt16 TIFFs: IFD at head
  and at tail, edge padding filled with non-zero junk that must be cropped.
  It then decodes every image (`scripts/capella_slc.py`) and writes the
  samples, `index/<id>/samples.jsonl` and `filtered/<id>/`.
- `verify.sh` (`scripts/verify.py`) re-derives every I plane with its own
  minimal TIFF reader (whole-tile stride-2 slices placed into a full-image
  buffer) and byte-compares it (sha256) with the sample. It also re-checks
  min/max, the zero fraction, distinct values, the index fields, the
  manifest totals, the 1 GB cap and the floors.

## Notes and caveats

- Strict v2 (`tools/autocollect/strict_v2.py gate`, full 18-image build,
  2026-12-20): verdict OK, no redundant series, no fill or interleave
  warnings. Own best ratio 1.573 (top op `zl.tokenize_numeric_sorted`).
  Nearest by features: `aind_bci_2p_scanimage_trials_i16` (fdist 0.228),
  `hf_openhrf_ulmshare_mouse_brain_iq_i16` (fdist 0.257). The OOD ULM
  plane-wave IQ i16 family is compression-equivalent (d_bf 0.002) but its
  feature distance is 0.294, above the clone threshold of 0.15.
  This SAR speckle field and ultrasound IQ samples are both zero-mean,
  speckle-like int16, so the compression closeness is expected.
- Per-image dynamic range varies widely: realized I std is 121 to 3101
  (median about 260), and bright point targets reach close to ±32767. This is
  Capella's per-image quantisation choice and is kept as native.
- The nearest existing SAR SLC family is `umbra_spotlight_sicd_complex_slc_f32`
  (another vendor, float32 SICD, interleaved I/Q). No local 16-bit SLC exists.
  `sentinel1_wave_slc_cint16` is blocked in the registry (no anonymous binary
  access).
