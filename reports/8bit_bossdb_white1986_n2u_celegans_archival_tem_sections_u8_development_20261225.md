# White et al. 1986 C. elegans N2U archival TEM sections uint8 development

## Outcome

Accepted `bossdb_white1986_n2u_celegans_archival_tem_sections_u8`. It holds whole digitized serial sections of the adult *C. elegans* hermaphrodite specimen N2U. This is the archival MRC LMB transmission electron micrograph series behind White, Southgate, Thomson & Brenner (1986), "The structure of the nervous system of the nematode *Caenorhabditis elegans*". BossDB hosts it as the Neuroglancer precomputed layer `white1986/n2u/em`.

The material is scanned photographic TEM print montages of ~50 nm stained resin sections. Paste-up seams, handwritten section labels and print paper are part of the record as digitized. The recipe differs from the existing 8-bit EM families, which are SEM backscatter (`empiar_13192_sbfsem_vessel_slices_u8`), SEM secondary electrons (`nist_mds2_4282_memory_chip_sem_etd_se_images_u8`) and XNH tomography (`bossdb_kuan2020_xnh_drosophila_brain_120nm_slices_u8`). It also differs from the 16/32-bit cryo-EM `tem_image` families. Novelty kind: new content in a known modality.

## Source and rights

- Layer: `https://bossdb-open-data.s3.amazonaws.com/white1986/n2u/em`. `info` is 1,135 B, SHA-256 `d0c62487ceba4aee60784f9d5565d8e8d082f5eaf64321511f465199b0e16c8f`. It declares uint8, one channel, image. Scale 0 `1_1_50` is raw, 12830x8346x303, with 2048x2048x1 chunks.
- Chunks: 490 objects (14 sections x the 7x5 grid), pinned by key, stored size and single-part ETag MD5 in `scripts/chunks.tsv` (ListObjectsV2 of 2026-12-25). Stored bytes: 627,669,068. No proxy-decoded `.raw` fallbacks were needed.
- Licence: CC BY 4.0. The DataCite record of DOI 10.60533/boss-1986-745j (publisher The Royal Society, resourceType Dataset, url https://bossdb.org/project/white1986) lists rightsIdentifier `cc-by-4.0` (SPDX). `download.sh` re-fetches the record and fails if the DOI, the project URL or the rights identifier change. This is the same evidence pattern as the accepted `bossdb_kuan2020` recipe.
- Not claimed: a physical pixel size (the layer's 1 nm is a placeholder) or a digitization path.

## Shape and conversion

- Natural record: one complete digitized section (one z plane at the native scale).
- Decode: each chunk is gunzipped. Key `x0-x1_y0-y1_z-(z+1)` gives w*h bytes in Fortran order (`x + w*y`). Chunks are placed into a zero 12830x8346 canvas, then cropped to the tight half-open bounding box of non-zero pixels. Values are written unmodified as uint8, y outer and x inner. Box and shape are recorded per sample in the index.
- The alignment canvas is exact 0, and grey levels 1..20 stay at or below 0.002% in every section. Zeros left inside the box are therefore rotated-edge alignment wedges: 0.0–11.4% per section, median about 2.4%. They are kept as stored and documented.
- Excluded: the BossDB-averaged scales 2_2_50 and 4_4_50, and the sparse tail z 182..302, where only a small fragment is stored.

## Accepted output

- Series: `n2u_tem_section_grey_u8` (primary, native_numeric, uint8)
- Sections: z = 1, 15, 29, 43, 56, 70, 84, 98, 112, 126, 139, 153, 167, 181 (z = 1 + round(i*180/13))
- Samples: 14
- Primary values = bytes: 881,156,544
- Minimum sample: 58,801,480 values. Median: 63,330,230. Maximum: 66,005,240.
- Shapes: 6967–7220 rows x 8366–9247 columns
- Per section: 228–251 distinct values, top value at most 11.4%, H0 6.90–7.42 bits, mean 131–180
- SHA-256 of the concatenated per-sample SHA-256 strings: `446398ef5754ab4ffedf9e528155499a3bfcd2ccc99378b2079bd59c8bf6d5d9`
- Strict v2: OK. Nearest is `bia_sbiad4278_remoscope_whole_blood_brightfield_u8` (fdist 0.162, d_bf 0.19, c_top3 0.33). best_bf 1.71 (top op `zl.sparse_num`), production gap -5.57%. No redundant series, sibling clones, fill warnings or interleave warnings.

## Judge checks

- `python3 tools/autocollect/gate.py staging/<id>`: PASS, no warnings.
- `bash staging/<id>/verify.sh`, run by the judge: exit 0 in 35 s. All 14 sections were re-derived byte for byte through the independent zlib + memoryview + regex-bbox path. Chunk MD5s, decoded SHA-256 table, index fields and manifest totals all match.
- `build.sh` reads only `.data/downloads/<id>/`. Network access is limited to `download.sh` and `fetch_chunk.sh` (curl, resumable, stall-bounded).
- Bytes, inspected with stdlib Python from `/tmp/autocollect/<id>/`:
  - Thumbnails of z 1/56/126/181 show coherent micrograph montages with no chunk-grid artefacts.
  - Mean |d| across every 2048 chunk seam matches positions 7 px away, and 0/14 spot pixels differ from raw Fortran-order chunk bytes.
  - No 2x pixel duplication and no 8x8 JPEG blocking.
  - The histogram has period-50 spikes (75/125/175/225 at about 2x their neighbours). This is an upstream tone-mapping artefact in the stored values, not a local transform.
- Rights: the judge fetched the DataCite JSON and confirmed CC BY 4.0, the Dataset type and the project URL. No credentials appear in any script; the material is nematode tissue.
- Novelty:
  - `novelty.py --terms` matches only this staging recipe and its ledger row.
  - `--type/--instrument/--archive` return 0.
  - `--url` crashes in `novelty.py` on a malformed corpus URL. A manual grep shows the BossDB host only in the kuan2020 and MICrONS recipes.
  - The vocabulary has no 8-bit TEM family.
- Volume: each record is about 63 MB and the protocol forbids tiling, so 14 is the most whole sections that fit under the 1 GB cap. The 628 MB download for 881 MB kept is efficient.
