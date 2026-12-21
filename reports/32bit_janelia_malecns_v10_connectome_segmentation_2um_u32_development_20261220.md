# Janelia FlyEM Male CNS v1.0 body-ID segmentation, 2048 nm, uint32: development

## Outcome

I accepted `janelia_malecns_v10_connectome_segmentation_2um_u32` after one repair cycle.

The recipe collects the proofread neuron body-ID segmentation of the Janelia FlyEM Male CNS v1.0 connectome. That is the whole male *Drosophila* central nervous system, brain plus ventral nerve cord (VNC), imaged by FIB-SEM. It uses FlyEM's published 2048 nm isotropic pyramid level. Each sample is one complete tissue-bearing z-section, stored as uint32.

This is the first EM connectome label map at 32 bits. The local hemibrain, MICrONS and H01 segmentations are all genuinely 64-bit, because their ids exceed 2^32. Male CNS ids fit in 31 bits, and the publisher documents that the upper word of the stored uint64 is never used. The specimen and source file differ from hemibrain, so this is new content in a known modality (`new_content_same_modality`), not a width variant.

**Repair history.** The first build emitted every non-empty plane: 514 samples, including z=12, which has 11 labelled voxels, and 62 planes under 1% tissue. The repair applied the 5% tissue-extent rule of the same-regime MICrONS 2 µm recipe. Mode share dropped from 0.9999 to 0.9498, and best_bf from 6,434 to 29.4.

## Source and rights

- **Source:** the official FlyEM release bucket `gs://flyem-male-cns/v1.0/segmentation`, over anonymous HTTPS.
- **`info`:** 7,606 B, MD5 `fbb0954aa9cbc273ec1c46a210c3f3c6`.
- **`2048x2048x2048/0.shard`:** 10,628,468 B.
  - MD5 `a9e872bcb9b2f8e5d225212879dcf1db`
  - SHA-256 `88e884532edee0a5035d2edff82028e1f093b8ccc9df671d673b5b43cfe0e43e`
- **License:** CC BY 4.0. https://male-cns.janelia.org/download/ states "The Male CNS dataset is licensed under CC-BY" and links creativecommons.org/licenses/by/4.0/.
  - The same page lists this exact layer: "The v1.0 proofread neuron segmentation … Voxels are stored as uint64, but the upper 32 bits are never used."
- **Safety:** fly nervous tissue; no personal data and no credentials.

## Shape and conversion

1. **Shard.** The shard is `neuroglancer_uint64_sharded_v1`: identity hash, preshift_bits 9, minishard_bits 1, shard_bits 0. Its two gzip'd minishard indices list 109 + 4 chunks.
2. **Chunk ids.** These are compressed Morton codes over the 6×5×9 grid of 64³ chunks. The 157 absent chunks are background 0, per Neuroglancer semantics.
3. **Chunks.** Each chunk is gzip'd `compressed_segmentation`: 8³ blocks, uint64 LUT entries, and encoded_bits of 0/1/2/4/8/16 in practice. Both decoders assert the upper word is zero. The fast build decoder checks every referenced LUT entry; the independent verify decoder checks every voxel.
4. **Output.** The volume (368×306×526, x fastest) is assembled, and each kept plane is written as raw little-endian uint32. Values are the source body ids, unchanged.
5. **Sample rule.** A plane is emitted only if `nonzero_voxels >= 5631` (ceil of 5% of 112,608). The precedent is `bossdb_microns_minnie65_static_segmentation_2um_u64`. All dropped planes are listed in `ingest_stats.json`:
   - 12 all-background planes, z=0..11
   - 162 planes below the threshold: z=12..45, z=170..265 around the cervical connective, and z=494..525

## Accepted output

| Item | Value |
|---|---|
| Series | `malecns_v10_body_id_2048nm_u32`, primary, uint32 little-endian |
| Samples | 352 (brain z=46..169: 124; VNC z=266..493: 228) |
| Sample size | 112,608 values (306×368), 450,432 B each |
| Primary values | 39,638,016 |
| Primary bytes | 158,552,064 |
| Labelled voxels kept | 5,840,316 of 6,149,165 in the volume (95.0%) |
| Zero fraction per plane | 0.561–0.950, mean 0.853, median 0.916 |
| Distinct ids per plane | 1,552–17,510, median 3,316 |
| Id range | 10,001 .. 1,571,857,248 (31 bits); 362,877 distinct ids |
| Labelled voxels with id > 65,535 / > 2^24 | 45.2% / 5.2% |
| Distinct ids > 65,535 / > 2^24 | 86.1% / 32.8% |
| Aggregate SHA-256 | `3054a480ebe3a981a889f54e363ce0b5f87cad05eb55727da598a0db850b397d` |
| Strict v2 | STRONG: best_bf 29.41 (`zl.sparse_num`), gap_pct 0.54, nearest firecci51 burned area f32 at fdist 2.098 |

Only the fill warning is set: mode_share 0.9498, the maximum over 6 spaced files. There are no redundant series, sibling clones or interleave warnings.

## Judge checks

- **Gate.** `gate.py` passes with no warnings.
- **verify.sh.** I ran it myself and it passed in 16 s. The independent per-voxel reference decoder matches every sample byte for byte, and every high word is zero. `selftest.py` also passes. build.sh and verify.sh read only local files. The scripts contain no curl, urllib, HTTP, token or socket use.
- **Bytes.** I read 8 planes with `struct` across the brain and VNC.
  - Ids and the share of labelled voxels above 2^16 and 2^24 match the claims. VNC planes carry ~8e5 and ~1.05e9 ids, so the width is not hollow.
  - ASCII block maps of z=100 and z=350 show a brain cross-section and a VNC cord, so stride and chunk placement are correct.
  - Adjacent planes share only 17–31% of labelled voxels, so they are not near-duplicates. All 352 SHA-256s are unique, and the minimum is 5,652 labelled voxels per plane.
- **Rights.** I fetched the download page myself and confirmed the CC-BY statement and the uint64 / upper-32-bits statement for the v1.0 segmentation layer.
- **Novelty.**
  - `novelty.py --terms` matches only this staging recipe and its own ledger row.
  - `novelty.py --url` crashes on a malformed URL in another recipe ("Invalid IPv6 URL"), so I grepped `datasets/` by hand. No recipe uses flyem-male-cns, male-cns.janelia or malecns.
  - The breadth keys share no instrument line or archive with any existing family.
- **Fill warning.** It is justified. The VNC is a narrow cord inside the uncropped natural 368×306 section: VNC planes are 90–95% background, brain planes average 72%. A cutoff that cleared 80% would drop the whole VNC. The same justification was accepted for the ds002785/ds002790 FreeSurfer label volumes at 92–94%.
- **Minor, non-blocking.** README "Why uint32" says the ids "span the full 32-bit range". The realized maximum is 1.57e9, which is 31 bits; the id table states this correctly.
