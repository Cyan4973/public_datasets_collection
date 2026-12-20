# Capella Stripmap VV SLC real-component int16 development

## Outcome

Accepted `capella_sm_vv_slc_cint16_real_component_i16` from the Capella Space Open Data bucket on AWS.

This family is distinct from the two related local recipes:

- `capella_cphd_pvp_arp_state_vectors_f64` comes from the same bucket, but it holds per-pulse float64 antenna state vectors from CPHD files, not image pixels.
- `umbra_spotlight_sicd_complex_slc_f32` is SAR single-look-complex imagery from another vendor (Umbra SICD), stored as interleaved float32.

This recipe keeps the native 16-bit integer quantisation of Capella's focused SLC product. It emits one homogeneous component (I, the real part).

Novelty label: `new_content_same_modality`. SAR SLC already exists at 32 bits, and the bucket is already used. Strict v2 measured the series as OK.

## Source and rights

- **Source:** `https://capella-open-data.s3.amazonaws.com/data/YYYY/M/D/<name>/<name>.tif`, where `<name>` is `CAPELLA_Cnn_SM_SLC_VV_<start>_<stop>`. Downloads are anonymous HTTPS, and the bucket is not requester-pays.
- **Download:** 18 pinned objects, 1,484,903,935 bytes.
  - Each is checked for exact size and a locally recomputed S3 multipart ETag (8 MiB parts).
  - Each is also checked for TIFF layout (BitsPerSample 32, SampleFormat 5, Deflate without predictor, 512×512 tiles, single IFD at the pinned tail offset).
  - Each is checked against the Capella JSON regime: SLC, stripmap, VV, CInt16, processor 2.61–2.64, platform matching the file name.
- **Licence:** CC BY 4.0.
  - The AWS open-data-registry `capella_opendata.yaml` states `License: [CC BY 4.0]` for `arn:aws:s3:::capella-open-data/data/`.
  - The STAC SLC collection (`capella-open-data-by-product-type/capella-open-data-slc/collection.json`) carries a `rel=license` link to CC BY 4.0.
  - Caveat: each product's embedded JSON has generic Capella copyright and data-licensing boilerplate. This is the same evidence basis as the accepted CPHD recipe.

## Shape and conversion

**Natural record.** Each natural record is one whole SLC collect.

**Selection.** It is metadata-only: `discover.sh` and `discover.py` read the header and IFD of each of the 118 SM VV SLC keys in the listing.

- 96 files are eligible.
- 22 are excluded: 21 come from older processors (2.41–2.60, mostly with the IFD at the head of the file) and 1 comes from 2.65.0.
- Eligible files are ordered by I-plane size, smallest first, and taken whole while the cumulative total stays at or below 985,000,000 bytes. That gives 18 files.
- The 19th file would bring the total to 1.089 GB.

**Conversion.** For each tile, the recipe:

1. inflates it to 512·512 little-endian (int16 I, int16 Q) pairs;
2. keeps I;
3. crops the edge-tile padding;
4. writes rows top to bottom.

No scaling, offset or byte swap is applied. The per-image `scale_factor` (2.2e-5 to 1.6e-2) is kept as auxiliary metadata only. Q is omitted as the statistically symmetric sibling.

**Missing values.** Capella SLC declares no no-data value. Zeros are kept. An image is rejected if its I plane is constant or more than 25% zeros.

## Accepted output

| Item | Value |
|---|---|
| Primary samples | 18 (C09 ×6, C10 ×5, C13 ×3, C14 ×3, C15 ×1) |
| Primary values | 491,133,373 |
| Primary bytes | 982,266,746 |
| Minimum sample | 9,403,646 values (1871×5026) |
| Median sample | 20,087,916 values |
| Maximum sample | 52,892,884 values (5738×9218) |
| Per-image I std | 121–3101 (median 262) |
| Per-image I range | up to −32697..32715 |
| Exact-zero I fraction | 0.014%–1.47% per image |
| Joint I=Q=0 fraction | 0–0.72% per image |
| Strict v2 verdict | OK |
| Own best ratio | 1.573 (`zl.tokenize_numeric_sorted`) |
| Nearest family | `aind_bci_2p_scanimage_trials_i16`, fdist 0.228 |
| Breadth warnings | no redundant series, no sibling clones, no fill or interleave warnings |

## Judge checks

1. **Gate:** `gate.py` passed with no warnings.
2. **Verify:** I ran `verify.sh` myself; exit 0. It re-derived all 18 I planes with its independent TIFF reader and matched every sha256. `build.sh` uses only `sources.tsv` and local downloads, with no network calls or credentials in the build or verify path.
3. **Independent tile decode:** I decoded the top-left, middle and bottom-right tiles of every TIFF with my own stdlib reader. The sample rows equal the first int16 word (I) of each pixel and never Q, at the correct cropped offsets. The padding in the source is zeros.
4. **Value statistics:**
   - Values are zero-mean, heavy-tailed speckle. In image 01, the 0.1% and 99.9% quantiles are −773 and 772, and |v|>255 holds for 15% of values. In C10 20241114, |v|>255 holds for 93%.
   - Bright targets approach the int16 limits, so the width is honest.
   - Neighbour correlations are +0.19 at one column apart, −0.18 at two and +0.17 at three, the native SLC spectral offset. An interleaved I/Q stream would show about 0 one apart and a strongly positive value two apart.
5. **Zero structure:** there are no all-zero rows.
   - 8 of the 18 images end in 3–11 all-zero far-range columns, plus up to about 17 partly-zero columns. These are a native swath edge, sometimes next to a bright edge artifact.
   - They make up 0.047% of all values. They are kept, consistent with the documented missing-value policy.
   - The README's "not no-data borders" wording is slightly imprecise about these columns, but this does not affect the bytes.
6. **Rights:** I fetched the registry YAML and the STAC SLC collection myself; both point to CC BY 4.0 for the bucket objects.
7. **Novelty:** `novelty.py` (URLs, terms, `--type`/`--instrument`/`--archive`, vocabulary) finds only the Umbra f32 SLC family and the Capella CPHD PVP family. `sentinel1_wave_slc_cint16` is blocked. The 16-bit SAR family `sentinel1_grd_measurement_u16` holds detected amplitude, a different quantity.
8. **Strict v2:** the OOD ULM ultrasound IQ i16 family compresses almost identically (d_bf 0.0023, c_top3 0.0097), but its feature distance of 0.294 is above the 0.15 threshold, so it is not a clone.
9. **Homogeneity and volume:**
   - It is one vendor, mode, polarisation, product, component and processor family. The scale factor varies per scene, not per version.
   - 18 whole images is the maximum under the 1 GB cap, out of a population of 96 eligible images (47.5 GB of I plane). Tiling is out of scope (collect, don't prepare).
