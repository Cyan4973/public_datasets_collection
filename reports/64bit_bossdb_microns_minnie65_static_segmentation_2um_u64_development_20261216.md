# MICrONS minnie65 v117 static segmentation (2048 nm, uint64): development report

## Outcome

Accepted `bossdb_microns_minnie65_static_segmentation_2um_u64`. The recipe collects the whole flattened v117 static neuron segmentation of the IARPA MICrONS Cortical mm^3 dataset, minnie65 portion: mouse visual cortex, serial-section TEM, agglomerated by PyChunkedGraph. It uses the published 2048x2048x2560 nm pyramid level. Each sample is one complete z-section of native little-endian uint64 root IDs.

Novelty is new content in a known modality. `janelia_hemibrain_v12_connectome_segmentation_1um_u64` already gives the corpus a u64 connectomics segmentation label map. This recipe is a different source (MICrONS/BossDB), organism (mouse), ID regime (ChunkedGraph root IDs with layer byte 12) and scale, and its bytes measure as clearly distinct (Strict v2 STRONG). The scout's `new_source` label was corrected to `new_content_same_modality`.

## Source and rights

- **Layer:** `precomputed://https://bossdb-open-data.s3.amazonaws.com/iarpa_microns/minnie/minnie65/seg`, an anonymous public S3 bucket.
- **`seg/info`:** 7,448 bytes, SHA-256 `fb4f1c9a...facc33`.
- **`seg/2048x2048x2560/0.shard`:** 142,371,785 bytes, single-part ETag/MD5 `04cb19e4fda3d67db5054f8ccbf0fb69`, SHA-256 `c09c0976...78d6e`, Last-Modified 2021-07-01. With shard_bits=0 it is the only shard at this scale.
- **Version:** the MICrONS Explorer cortical-mm3 inventory lists this exact AWS path as "Version 117 static segmentation". The info JSON carries no version field. download.sh re-checks the inventory wording and only warns if it changes.
- **License:** CC BY 4.0. The MICrONS Explorer Terms of Use state "We are making all the material on this website available under the Creative Commons Attribution 4.0 International Public Licence" and reproduce the full legal code. download.sh fails if that sentence disappears.
  - Only the MICrONS-specific terms are relied on, because the BossDB bucket hosts projects under mixed licences.
  - Cite the MICrONS Consortium, Nature 640, 435-447 (2025).

## Shape and conversion

- **Container:** `neuroglancer_uint64_sharded_v1` with shard_bits=0, minishard_bits=0, preshift_bits=9, identity hash, and gzip on both data and minishard index. The minishard index lists all 384 chunks of the 12x8x4 grid of 64³ chunks. Chunk ids are compressed Morton codes (4/3/2 bits).
- **Chunks:** gzip'd uint64 compressed_segmentation with blocks [8,8,8] read from info. Edge chunks are clipped to 48 in x and 12 in z.
- **Output:** source root IDs, unchanged. Each z-plane is 512 rows x 752 columns, x fastest, written as raw little-endian uint64.
- **Tissue-extent rule:** a section is kept if at least 5% of its voxels are nonzero. All 204 sections pass (nonzero share 0.302–0.622), and verify.sh re-applies the rule.
- **Scale choice:** 2048 nm is the finest level whose whole volume fits under the cap; the 1024 nm level would decode to 5.01 GB.

## Accepted output

- Primary samples: 204 (z=0..203), each 385,024 values (3,080,192 bytes).
- Primary values: 78,544,896.
- Primary bytes: 628,359,168.
- Value range (nonzero): 864,691,131,614,886,221 to 864,691,137,197,227,585.
  - Top byte is always 12.
  - The low 56 bits run 3,159,750,989 to 8,742,092,353 (34 bits).
- Zero share per section: 0.378–0.698, mean 0.469.
- Distinct IDs: 62,236–141,865 per section and 12,497,440 across the volume.
- Aggregate SHA-256 of sample SHA-256s: `b9d16a9179512a44eaadb47babc80908229225527669607362acf9b82d830703`.
- Strict v2: STRONG.
  - best_bf 5.149, top operation `zl.sparse_num`, gap_pct -0.13.
  - Nearest family: `tr_ood:ground_irradiance_f64` at fdist 0.91.
  - Against hemibrain (best_bf 7.39), d_bf is 0.36.
  - No redundant series, sibling clones, fill warnings or interleave warnings.

## Judge checks

- **Gate.** `gate.py` passed with no warnings.
- **Reproducibility.** I ran `verify.sh` myself and it passed (`verify_ok samples=204 bytes=628359168 distinct_root_ids_union=12497440 point_checks=200000`).
  - build.sh reads only the local info.json and 0.shard after a synthetic selftest.
  - There are no network calls or credentials in build.sh, verify.sh or `scripts/microns_seg.py`.
- **Decode correctness.** I tested this from the bytes with stdlib `array('Q')`, independently of the builder's point decoder, which shares the Morton and chunk-placement code:
  - Neighbour label equality is flat across x%8 and y%8 (0.132–0.135).
  - Equality at the x and y chunk seams (0.12–0.17) matches interior positions.
  - z-equality across the chunk-layer seams 63/64, 127/128 and 191/192 (0.092–0.118) matches interior z pairs (0.094–0.123).
  - The offset profile is 0.131 at 1, 0.130 at 752 (the row stride) and about 0.099 at 751/753, against 0.0001 at 512.
  - Together these confirm the Morton placement, the in-block order and the stride.
- **Material.**
  - Real ChunkedGraph root IDs (for example 864691136534887842), with all 204 sample SHA-256s unique.
  - The field is very fragmented at 2 µm: 94% of nonzero x-runs have length 1, and 80–90% of the IDs in a section are single voxels. This is the published downsampled level, and verification rules out a decode artefact.
  - One large merged object covers about 1.5% of labelled voxels in every section.
  - The IDs are categorical labels, following the accepted segmentation-label-map precedent (hemibrain u64, COCO panoptic u32).
- **Rights.** I read the downloaded Terms of Use and the cortical-mm3 inventory myself. They confirm the CC BY 4.0 grant and that this exact path is v117.
- **Novelty.**
  - `novelty.py` with the URL and term checks matched only the candidate itself.
  - The `--type`/`--instrument`/`--archive` check finds no shared instrument line or archive; the measurement type is shared with 6 label-map families, including hemibrain.
