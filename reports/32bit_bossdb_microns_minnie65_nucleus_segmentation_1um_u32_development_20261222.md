# MICrONS minnie65 nucleus segmentation, 1024 nm, uint32: development

## Outcome

I accepted `bossdb_microns_minnie65_nucleus_segmentation_1um_u32` on first review, with no repair cycles.

The recipe collects the voxel label volume of the automated **nucleus** instance segmentation of the IARPA MICrONS Cortical mm³ dataset. The minnie65 portion is mouse visual cortex imaged by serial-section TEM. It uses the published 1024×1024×640 nm pyramid level. Each sample is one complete 1536×1024 z-section of native uint32 nucleus segment IDs. 0 means background (no nucleus).

**How it differs from nearby families:**
- **`bossdb_microns_minnie65_static_segmentation_2um_u64`:** same EM volume, but a different layer and file (`seg`: dense ChunkedGraph neuron root IDs in uint64). The two recipes share no file.
- **`janelia_malecns_v10_connectome_segmentation_2um_u32`:** dense fly body-ID map, 56–95% background, IDs up to 1.57e9.
- **This recipe:** a sparse map of compact nuclear blobs, 96.0–98.0% background per section, native uint32 IDs of about 20 bits, spatially ordered.

Novelty kind: `new_content_same_modality`.

## Source and rights

- **Layer:** `precomputed://https://bossdb-open-data.s3.amazonaws.com/iarpa_microns/minnie/minnie65/nuclei`, scale `1024_1024_640`, unsharded.
- **`info`:** 2,496 B, SHA-256 `1fc264b6faea30dcc4e6f91d57fc65dc0515b1f412349d358d0b58451fd430c1`.
  - `data_type` uint32, one channel, type segmentation.
  - Scale size [1536,1024,816], voxel_offset [187,236,926], 512×512×64 chunks, 8³ compressed_segmentation blocks.
- **Chunks:** 78 objects (the full 3×2×13 grid), 16,608,273 B in total.
  - Each is pinned by size and MD5; the MD5 equals the single-part ETag.
  - Last-Modified 2021-07-23. Served with Content-Encoding: gzip; the raw stored bytes are kept.
- **License:** CC BY 4.0. The MICrONS Explorer Terms of Use say: "We are making all the material on this website available under the Creative Commons Attribution 4.0 International Public Licence", followed by the full legal code.
  - The cortical-mm3 data inventory lists this exact path under "Nucleus Segmentation … minnie65: AWS Bucket".
  - `download.sh` re-checks both pages.
- **Attribution:** MICrONS Consortium, Nature 640, 435–447 (2025).
- **Safety:** mouse tissue; no personal data and no credentials.

## Shape and conversion

1. Each chunk is gunzipped and checked:
   - channel offset must be 1;
   - encoded widths must be in {0,1,2,4,8,16,32}; real chunks use 0/1/2/4;
   - the first data word must equal `1 + 2·nblocks` for the clipped geometry, which confirms the 48-deep last z-layer.
2. For each selected local z, the plane is decoded from all 3×2 chunks and placed at (512·gx, 512·gy). The 1536×1024 plane is written as little-endian uint32, x fastest, with values unchanged.
3. Section selection is local z = 0, 8, …, 808: 102 sections, 5.12 µm apart. A tissue rule keeps a section only if at least 0.5% of voxels are nonzero; it excluded none.
4. `build.sh` runs a synthetic selftest first: all encoded widths, partial edge blocks and chunks, absolute keys, and rejection of an unclipped geometry.

## Accepted output

| Item | Value |
|---|---|
| Series | `minnie65_nucleus_seg_id_1024nm_u32`, primary, uint32 little-endian |
| Samples | 102 (local z = 0..808, step 8; none excluded) |
| Sample size | 1,572,864 values (1536×1024), 6,291,456 B |
| Primary values | 160,432,128 |
| Primary bytes | 641,728,512 |
| Nonzero voxels | 5,381,265 (overall zero share 0.96646; per section 0.9605–0.9801) |
| Distinct IDs per section | 1,115–2,489, median 2,206 |
| ID union | 144,006 distinct, max 810,434; 139,792 above 65,535 |
| Aggregate SHA-256 | `ae141e0598d0592848fa4aafd52da1cc9c29f231bd2dc15014db1a1e83df41b1` |
| Strict v2 | STRONG: best_bf 137.58 (`zl.delta_int`), gap_pct 0.84, nearest tr_train:air_rain at fdist 0.948 |

Only the fill warning is set (mode_share 0.9752). There are no redundant series, sibling clones or interleave warnings.

## Judge checks

- **Gate.** `gate.py` passes with no warnings.
- **verify.sh.** I ran it myself: it passed in 16 s, re-checking the chunk MD5s, re-decoding all 102 sections byte for byte, and making 200,000 point checks (6,613 nonzero). build.sh and verify.sh read only local files. The scripts contain no curl, urllib, http, socket or token use.
- **Independent decode.** I wrote my own compressed_segmentation decoder and compared it with the samples over full 512×512 regions of three chunks: 0 mismatches. The chunks were:
  - 699-1211_748-1260_1310-1374 at z=400
  - 187-699_748-1260_1118-1182 at z=200
  - the 48-deep edge chunk 1211-1723_236-748_1694-1742 at z=808
- **Bytes.**
  - In 5 sections, 91–100% of nonzero voxels exceed 65,535, and the top byte is never set. The ~20-bit uint32 is honest, not a hollow u16.
  - Blob sizes are 20–26 voxels at the median and 41–50 at p90, consistent with nuclei at 1 µm.
  - ID quartiles map to increasing mean x, so the IDs are spatially ordered labels.
  - Label-change counts across the chunk seams (x=511/512, x=1023/1024, y=511/512) match interior columns and rows. An ASCII map shows nuclei scattered across the tissue.
  - Adjacent samples share only 8–19% of nonzero voxels. All 102 sample SHA-256s are unique.
- **Rights.** In the fetched terms page I confirmed the CC BY 4.0 grant sentence. In the cortical-mm3 page I confirmed the "Nucleus Segmentation … minnie65: AWS Bucket" entry naming this path.
- **Novelty.**
  - `novelty.py --url` crashes in urlparse (known issue). A manual grep of the manifests shows only the u64 `seg` recipe under iarpa_microns; no recipe uses `/nuclei`.
  - `--terms` matched only that recipe plus unrelated 2D nuclei material.
  - The breadth-key check found 0 families on the same instrument line.
- **Fill warning.** It is justified. 0 is the source's "no nucleus" label, and nuclei fill about 3.4% of tissue at this scale. Cropping would be preparation, and dropping zeros would be a selector-gap stream. Accepted precedents are esacci fire (0.9963) and sbiad962 (0.9981).
- **Minor, non-blocking.**
  - 641.7 MB is well above the ~100 MB that downstream keeps per family, but under the 1 GB cap. It is a deterministic one-in-eight subset of an 816-section (5.1 GB) scale.
  - The card's `new_quantity` label is relabelled `new_content_same_modality`.
