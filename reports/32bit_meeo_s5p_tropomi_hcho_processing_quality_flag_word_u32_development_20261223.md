# Sentinel-5P TROPOMI L2 HCHO processing quality flag word uint32: development report

## Outcome

Accepted `meeo_s5p_tropomi_hcho_processing_quality_flag_word_u32`.

Each sample is one complete orbit swath of `PRODUCT/SUPPORT_DATA/DETAILED_RESULTS/processing_quality_flags`, taken from a Copernicus Sentinel-5P TROPOMI Level-2 formaldehyde granule (`L2__HCHO__`, DLR processor 02.04.01, product version 2.1). It is the per-pixel packed retrieval-quality word:
- the low byte is the enumerated outcome code: 0 is success, other values are error or filter codes such as 0x24, 0x27, 0x2A and 0x2F;
- bits 8..30 are single-bit warnings: sun glint, snow/ice, cloud, low cloud fraction, high SZA, cloud retrieval, cloud inhomogeneity, and others.

Words are kept whole in the native uint32 layout `[scanline][ground_pixel]`.

How this differs from neighbouring families:
- **OLCI LQSF u32 and GOES-18 AICE PQI u32:** these are 32-bit Earth-observation QA words, but they come from different instruments and processors with different bit tables. TROPOMI's word is distinctive in OR-ing an enumerated error code in the low byte with high warning bits. Its swath structure is also its own: polar high-SZA error bands at both ends of each orbit, a constant ground-pixel-0 code, and scene-driven warnings in the middle.
- **SPHEREx FLAGS, JWST DQ and HMI info_map u32:** these are astronomical and solar detector or inversion masks.

Strict v2 measured **STRONG**: best_bf 18.98 with top operation `zl.divide_by_gcd`, gap_pct −39.94. The nearest family is `local:macrostrat_units:macrostrat_unit_t_interval_age_f32` at fdist 0.402 (d_bf 0.047, c_top3 0.050, gap −28.3, not a clone). There are no redundant series, sibling clones, fill warnings or interleave warnings, and the mode share is 0.373.

Novelty is labelled `new_content_same_modality`. Sentinel-5P/TROPOMI is a new source for the corpus, but 32-bit satellite or survey QA flag words already exist in five accepted families.

## Source and rights

- **Source:** the AWS Open Data bucket `meeo-s5p` (eu-central-1, managed by MEEO), accessed with anonymous unsigned HTTPS. Keys follow the pattern `{RPRO|OFFL}/L2__HCHO__/YYYY/MM/DD/S5P_*_020401_*.nc`.
- **Pinning:** `scripts/ranges.tsv` holds 48 granules and 576 ranges:
  - 384 HDF5 metadata page runs (8,847,360 B), covering both the name index and the creation-order link index;
  - 192 stored chunks, 4 per granule (18,064,329 B);
  - total 26,911,689 B.

  Each range carries its key, object size, S3 ETag, offset, length and SHA-256. The table's own SHA-256 (`a72263c8…10c5`) and byte total are pinned in `s5p_pqf.py`.
- **Download:** `curl -r` with `If-Match` on the pinned ETag and stall-based retries, up to 6 validation passes, then `check-downloads` re-parses every granule from its local ranges alone. The full objects (0.73–0.76 GB each, about 36 GB in total) are never fetched.
- **License:** the Copernicus Sentinel Data legal notice, fetched by download.sh. It grants "free, full and open access to Copernicus Sentinel Data" and lists "(a) reproduction; (b) distribution; (c) communication to the public; (d) adaptation, modification and combination with other data and information" (Reg. (EU) 377/2014, Delegated Reg. 1159/2013).
  - The AWS registry `sentinel5p.yaml`, also fetched and checked, names that notice as its License and lists `arn:aws:s3:::meeo-s5p/OFFL/` and `/RPRO/`.
  - The accepted recipes `mpc_sentinel3_olci_lfr_lqsf_flag_word_u32` and `earthsearch_s2c1_l2a_*` cite the same notice.
  - The manifest citation keeps the attribution "Contains modified Copernicus Sentinel data 2019-2023".

## Shape and conversion

- **Natural record:** one orbit granule. Shape (1, 4172|4173, 450) is squeezed to `[rows][450]`. That is 1,877,400 or 1,877,850 words, about 7.5 MB.
- **Decode:** the accepted pure-stdlib `h5lite.py`, copied byte-identical apart from its docstring, reads through a sparse view of the pinned ranges; any read outside them is fatal.
  1. Walk root → PRODUCT → SUPPORT_DATA → DETAILED_RESULTS → processing_quality_flags.
  2. Zlib-inflate each of the 4 chunks, chunk dims (1, ceil(rows/2), 225).
  3. Reverse the 4-byte shuffle.
  4. Assemble in C order, dropping the padded edge row of 4173-row orbits.
  5. Write the words unchanged as little-endian.

  There is no masking, remapping, cropping or tiling.
- **Structural checks (download, build and verify):**
  - uint32 LE datatype; filters shuffle(4)+deflate(9) with no fletcher32;
  - 4 chunks, filter mask 0, full key coverage;
  - `_FillValue` 0xFFFFFFFF;
  - root `processor_version` 02.04.01, title, and an `id` equal to the granule name;
  - a 113-entry flag table identical across granules.
- **Content rule (discover, build and verify):**
  - at least 20 distinct words;
  - modal share at most 0.70;
  - fill at most 10%;
  - at least 5% of non-fill words with bits 16–31 set;
  - every low byte a declared code;
  - bit 31 never set.

  The rule never binds on modal share, which is at most 0.23.
- **Selection:**
  - Slot i takes month i of 2019-08..2023-07 and lists day 15: RPRO up to 2022-07, OFFL after.
  - Only filenames with the processor field `020401` and a matching stream are kept.
  - Candidates are sorted by sensing start and the slot takes position (5i + j) mod n, which spreads start times over the day.
  - Six candidates were skipped for off-nominal scanline counts (3735, 3736, 4174).
  - The 7 km era (before 2019-08-06, about 3245 scanlines) and every other processor version are excluded.

## Accepted output

- **Series:** `s5p_tropomi_hcho_processing_quality_flags_u32`, uint32, little-endian, native_numeric, primary.
- **Samples:** 48 (36 RPRO, 12 OFFL; 29 × 4172 rows, 19 × 4173 rows). Orbits 09515–29814, with sensing-start hours spread over 00–23 UTC.
- **Totals:** 90,123,750 values and 360,495,000 B. The aggregate SHA-256 over samples in index order is `849f38ae1c6e3a10215fad5fe54f76dd2525e6e65c5b2f7e041c91b9bb8d1517`.
- **Values:**
  - Distinct words per sample: 142–234; 359 across all samples.
  - Modal share: 0.130–0.231. The modal word is 0x8000 in 29 samples, 0x80000 in 18 and 0x10008000 in 1.
  - Fill: 0 in every sample.
  - Highest bit set: 29 in every sample.
  - Upper-16-bit share of words: 0.667–0.848.
  - Overall top words: 0x8000 15.7%, 0x80000 14.6%, 0x10008000 9.4%, 0x800C000 6.5%, 0x0800002F 6.0%, 0x8008000 5.4%, 0x0 5.3%, 0x2000402F 4.8%.
  - Low byte: 0 in 81.4% of words, 0x2F 14.2%, 0x24 4.1%, 0x2A 0.2%.

## Judge checks

- **Gate:** `gate.py` PASS with no warnings.
- **verify.sh:** I re-ran it myself: `verify ok: 48 samples, 360495000 bytes, 0 fill words`, 7.4 s. It decodes along a separate path: a sparse temporary file read through mmap with the real `struct`, the creation-order link index, streaming inflate, and a forward-shuffle comparison.
- **Independent decode:** in `/tmp/autocollect/<id>/` I decoded samples 0, 13, 31 and 47 from the pinned chunk ranges with zlib and my own per-element unshuffle, trying every chunk-placement permutation, without h5lite. All four matched the stored files exactly, with chunks in address order. For 4173-row orbits, the padded row of the second row-chunk inflates to 225 × 0xFFFFFFFF and is correctly excluded.
- **Morphology:**
  - Row bands show about 400 high-SZA scanlines at each end of every orbit with no successes: 0x2F and 0x24 codes with bit 27 or 29 set. This explains the near-constant 0.815 success share.
  - Ground pixel 0 is always code 0x2A.
  - The middle band is scene-driven: cloud (bit 15), low cloud fraction (19), snow/ice (14), sun glint (11), cloud retrieval and inhomogeneity (28/29).
  - Horizontal and vertical neighbour equality are 0.76–0.84.
  - Seam equality at column 224|225 and at the row-chunk boundary matches the interior, so there is no misassembly.
- **Repetition:** same-pixel word equality on every 16th row across all 1,128 pairs is 0.15–0.50 (median 0.30), and all 48 SHA-256 values are unique. No near-duplicates.
- **Width:** natively an HDF5 uint32 CF flag variable, not widened. Bits 26–29 are heavily used, so the family is not hollow.
- **Flag word as primary:** this is a judgment call under protocol rule 5. As with the OLCI LQSF, GOES-18 PQI, SPHEREx FLAGS, HMI info_map and JWST DQ u32 acceptances, the variable is the processor's published, machine-facing per-pixel quality product and the only series emitted. It has rich spatial and code structure.
- **Rights:** I extracted the text of the downloaded legal-notice PDF and confirmed the grant (a)–(e). I confirmed the License line and the OFFL/RPRO ARNs in the downloaded yaml. Grepping the scripts for credentials found only HDF5 signature constants.
- **Novelty:** I ran `--terms`, `--type/--instrument/--archive` (0/0/0) and `--vocabulary`. `--url` crashes on the known IPv6 urlparse bug, so I grepped the manifests instead: no meeo-s5p, sentinel5p or tropomi references in `datasets/` or other staging recipes, and nothing in the registry or downstream. The only ledger hit is the screened-out TROPOMI CH4 f32 candidate.
- **Documentation notes, not blocking:**
  - The builder summary says "130–234 distinct words". The realized range is 142–234, as the manifest correctly states; 0.130 is the minimum modal share.
  - The card's OFFL range (2022-12..2023-11) was a probe estimate. The recipe's bucket survey resolved 020401 OFFL as 2022-08..2023-07, and the realized output follows the recipe.
