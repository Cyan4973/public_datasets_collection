# GOOSE-Ex ALICE LiDAR per-point semantic class uint8 development

## Outcome

Accepted `gooseex_alice_lidar_point_semantic_class_u8`. This is the human per-point semantic annotation of merged LiDAR sweeps from the GOOSE-Ex **ALICE** excavator platform: a Liebherr R924 with 3× Ouster OS0-64 and 1× OS0-128, merged into one 10 Hz cloud. Each sample is one annotated sweep. It holds the GOOSE class key (0..63) of every point, one uint8 per point, in the source point order of the matching `.bin` cloud.

Related accepted recipes:
- `goose_vls128_lidar_scan_xyz_f32` comes from the same host but uses a different archive (`goose_3d_val.zip`, MuCAR-3 car), a different platform and a different quantity (float32 geometry).
- The airborne ASPRS LAS classification families (`dc_lidar_2015_classification_u8`, `noaa_coastal_maine_topobathy_classification_u8`) are the nearest categorical per-point LiDAR relatives. They use about 2–10 codes, where this recipe uses a dense 64-class human ontology on terrestrial construction, quarry and off-road scans.
- Novelty kind: new content in a known modality (categorical per-point LiDAR labels).

## Source and rights

- Archives (official, never fetched whole):
  - `https://goose-dataset.de/storage/gooseEx_3d_train.zip`: 9,490,330,615 bytes, ETag `"671b8199-235aaf3f7"`, 8,016 entries, ZIP64 end records.
  - `https://goose-dataset.de/storage/gooseEx_3d_val.zip`: 853,249,779 bytes, ETag `"671b8112-32db8ef3"`, 834 entries.
- Version: CHANGELOG says "This version of the GOOSE-Ex 3D Dataset was uploaded on 2024-10-25."
- License: CC BY-SA 4.0. The setup page https://goose-dataset.de/docs/setup/ lists both zips and states "The GOOSE Datset is published under the CC BY-SA 4.0 License". Each archive's `LICENSE` member (20,138 bytes, CRC32 `ae93dc2c`) is the full Attribution-ShareAlike 4.0 legal code. `download.sh` pins it.
- Attribution: Hagmanns et al., arXiv:2409.18788, and Mortimer et al., ICRA 2024. The README carries this attribution and the share-alike notice.

## Shape and conversion

- Selection: for each of the 109 ALICE sequences (99 train, 10 val), sort the `*_goose.label` members by frame and keep frames 0, 4, 8, … That gives 631 sweeps: 579 train and 52 val. The selection is pinned in `sources.tsv` and re-derived from the live central directories on every download.
- Acquisition: one exact byte range per member. Each range is validated for local header, method 8, local sizes equal to central sizes, exact range end, full inflate, CRC32, whole uint32 words, and every key < 64. Only the raw deflate stream is kept.
- Conversion: `zlib.decompress(stream, -15)` → N little-endian uint32 SemanticKITTI words → `word & 0xFFFF` → one uint8 per point. All keys are < 64, so the u8 holds the source key exactly.
- Dropped: the instance id (`word >> 16`) is not emitted.
- Missing values: unlabelled points keep key 0 (`undefined`, 0.016% of points). A key ≥ 64, a size or CRC mismatch, or a constant sweep is fatal.

## Accepted output

- One primary series, `alice_point_semantic_class_u8`.
- 631 samples, 175,727,981 values = 175,727,981 bytes.
- 158,574 to 438,108 points per sweep (median 277,192).
- 47 distinct keys in the series, 7–25 per sweep (median 13).
- Series-wide top classes: soil (31) 29.2%, ego_vehicle (8) 27.7%, low_grass (50) 18.2%, gravel (24) 8.1%, tree_crown (27) 3.8%.
- Per-sweep mode share: 0.199–0.997 (median 0.496).
- Four natural near-constant sweeps are kept. All are from val/alice_scenario06/sequence11 (frames 0004–0016, soil 0.886–0.997).
- Concatenated SHA-256: `380008fa2c526cb9a61f6cba45f9f2c8bd95f00edf45a1f0f2e55607bbe127c9`.
- Transfer: 16,430,256 bytes on disk after download (14.8 MB of member ranges plus tails and metadata).
- Strict v2 verdict: STRONG. Nearest family is `tr_ood:maine_topobathy_classification_u8` (fdist 0.4132, d_bf 0.94, c_top3 1.01, not a clone). best_bf is 16.43 with top op `zl.field_lz`, and gap_pct is −47.17.

## Judge checks

- **Gate and verify:** `gate.py` PASS with no warnings. I ran `verify.sh` myself: verify_samples=ok with 631 samples, 175,727,981 values and 4 flagged sweeps. Its decode path (`array('I')`) is independent of build's byte slicing.
- **Build is local-only:** `build.sh` reads only `.data/downloads/<id>/`. The download log (2026-12-16 00:16–00:23) shows self-test, liveness/ETag, the tail re-derivation (631 rows, 109 sequences, equal to `sources.tsv`) and 0 invalid payloads. Every script predates that run.
- **Bytes:** I decoded 4 members with `struct.unpack('<%dI')` and `& 0xFFFF`; the output is byte-identical to the samples. Instance ids appear only on classes marked `has_instance=1` in `goose_label_mapping.csv`, which confirms the semantic/instance field split.
- **Shape:** point order shows natural scan structure (mean run length 3.8–10.6, beam alternation). All 631 SHA-256 values are unique. Six random consecutive same-sequence pairs give 1–2% lzma cross-sample gain, so they are not near-duplicates.
- **Homogeneity:** one ontology and one annotation process across 7 scenarios. Scenario01 (43 sweeps) has almost no ego_vehicle points (≤0.2%) and somewhat smaller sweeps. I judge this to be class-mix variation within one alphabet, not a separate regime.
- **Rights:** I read the setup-page CC BY-SA 4.0 statement myself (no NC or ND terms) and the local LICENSE member (CRC32 `ae93dc2c`). No credentials appear in any script, and there is no personal data.
- **Novelty:** `novelty.py` on both URLs and on broad terms (semantickitti, lidarseg, rellis, point_semantic, per-point) finds no existing per-point semantic-label family for ground-vehicle LiDAR, locally, in the registry or downstream. The closest relatives are the LAS classification and 2-D segmentation-label families. That makes this `new_content_same_modality`.
