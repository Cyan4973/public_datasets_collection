# GOOSE-Ex ALICE excavator LiDAR: per-point semantic class labels (uint8)

This recipe collects human per-point semantic annotations of LiDAR sweeps from
the **ALICE** platform of GOOSE-Ex. ALICE is a drive-by-wire Liebherr R924
track excavator carrying 3x Ouster OS0-64 (left, right, back) and 1x Ouster
OS0-128 (boom). The four scanners are PTP-synchronised and merged into one
10 Hz cloud (`/pcl_merging/merged_cloud`). One sample is one annotated sweep:
the GOOSE class key (0..63) of every point, one `uint8` per point, in the
source point order of the matching `.bin` cloud.

## Attribution and license (CC BY-SA 4.0)

GOOSE-Ex comes from Fraunhofer IOSB and Universitaet der Bundeswehr Muenchen:

> R. Hagmanns, P. Mortimer, M. Granero, T. Luettel, J. Petereit et al.,
> "Excavating in the Wild: The GOOSE-Ex Dataset for Semantic Segmentation",
> arXiv:2409.18788 (2024). It builds on P. Mortimer et al., "The GOOSE Dataset
> for Perception in Unstructured Environments", IEEE ICRA 2024,
> arXiv:2310.16788. https://goose-dataset.de/

License evidence:

- The download page https://goose-dataset.de/docs/setup/ (which lists the
  GOOSE-Ex 3D zips) says: "The GOOSE Datset is published under the CC BY-SA
  4.0 License."
- Each archive's own `LICENSE` member (20,138 bytes, CRC32 `ae93dc2c`, the
  same in train and val) is the full "Attribution-ShareAlike 4.0
  International" legal code. `download.sh` fetches it from the val archive
  into `.data/downloads/<id>/meta/LICENSE` and stops if it changes.
  `build.sh` copies it, `CHANGELOG` and `goose_label_mapping.csv` to
  `.data/filtered/<id>/`.

**Share-alike notice.** The sample files are adaptations of GOOSE-Ex data.
The only changes: the low 16-bit semantic key of 631 selected label files is
kept as one byte per point, and the instance id is dropped. Anyone
redistributing them must credit the GOOSE-Ex authors as above, state these
changes, and license the result under CC BY-SA 4.0
(https://creativecommons.org/licenses/by-sa/4.0/).

## Source and selection

- Archives:
  - `https://goose-dataset.de/storage/gooseEx_3d_train.zip`: 9,490,330,615
    bytes, ETag `"671b8199-235aaf3f7"`, 8,016 entries, ZIP64 end records.
  - `https://goose-dataset.de/storage/gooseEx_3d_val.zip`: 853,249,779 bytes,
    ETag `"671b8112-32db8ef3"`, 834 entries.

  The CHANGELOG says "This version of the GOOSE-Ex 3D Dataset was uploaded on
  2024-10-25."
- Each archive holds, under `labels/<split>/` and `lidar/<split>/`, deflated
  (method 8) SemanticKITTI `.label`/`.bin` pairs for two platforms. Train has
  2,164 ALICE and 1,825 Spot labels. Val has 192 ALICE and 215 Spot labels.
  Only members matching
  `gooseEx_3d_<split>/labels/<split>/alice_scenarioNN/alice_scenarioNN_sequenceMM_KKKK_<ns>_goose.label`
  are used. Spot (a legged robot with a different sensor and about 55k points
  per sweep), every `.bin` cloud, the test split and the separate GOOSE
  MuCAR-3 archive are excluded.
- Selection: for each ALICE sequence (99 train + 10 val = 109 sequences,
  5 to 123 annotated sweeps each, frames numbered 0..n-1), sort by frame and
  keep frames 0, 4, 8, ... This gives 631 sweeps: 579 train, 52 val. By
  scenario: 01: 43, 02: 52, 03: 67, 04: 164, 06: 72, 07: 43, 08: 190. They
  were recorded on 2023-08-10 to 2024-02-29. The median spacing between
  annotated sweeps is 1 to 44 s depending on the sequence (typically 3 to
  10 s). Taking every 4th one puts consecutive picks about 4 to 175 s apart,
  so near-duplicate frames do not dominate. The list is pinned in `sources.tsv` (member, offset, exact
  byte range, compressed/uncompressed size, CRC32, point count).
  `discover.sh` documents how it was derived, and `download.sh` re-derives it
  from the live central directories on every run.

## Acquisition (`download.sh`)

The archives are never downloaded whole. Only byte ranges are fetched:

1. A one-byte range GET per archive checks liveness, size, ETag and range
   support.
2. The tail of each archive is fetched: train bytes 9,488,875,664 to the
   end (1,454,951 bytes, with the ZIP64 end record and locator), val bytes
   853,106,477 to the end (143,302 bytes). `check-tail` validates
   206/Content-Range/ETag, entry and ALICE-label counts and metadata CRCs. It
   also re-derives the selection, which must equal `sources.tsv` exactly.
3. One exact byte range is fetched per member. The range runs from the
   member's local-header offset to the next member's offset − 1. No member
   uses a data descriptor, so the range is exactly the local header, the
   name, the **local** extra field and the deflate data. The local extra is
   28 bytes, against 24 in the central record. It is read from the local
   header, never copied from the central record. Each range is checked for:
   - local name and method,
   - local sizes/CRC equal to the central ones,
   - data ending exactly at the range end,
   - full inflate with no trailing data,
   - CRC32 and whole uint32 words,
   - every semantic key < 64.

   For labels only the raw deflate stream is kept, as `<member>.deflate`.
   For metadata the inflated file is kept.

ZIP64: all ALICE label members lie in the first 51.5 MB of the train archive
and the first 3.8 MB of the val archive, so no member offset needs ZIP64. The
train end-of-directory does need it: the EOCD stores 0xFFFFFFFF and the real
offset is in the ZIP64 end record. `scripts/gooseex_zip.py self-test` covers:
- hand-built archives with and without ZIP64 (all three placeholders, in
  the order usize, csize, offset) and with local extras longer than the
  central ones,
- a `zipfile`-written `force_zip64` archive,
- the selection rule, Spot exclusion, corruption, range-end mismatch and
  class keys >= 64.

Resumability: one stored file per member, and valid ones are skipped on
re-run. Every range transfer writes to a `.part` file. An interrupted
transfer resumes by requesting only the missing sub-range and appending it.
`curl -C -` is deliberately not used: combined with `--range` in curl 7.76,
it replaces the range and streams the rest of the archive. Stalls are bounded
by `--speed-limit 1024 --speed-time 120` (no `--max-time`), and
`--max-filesize` refuses oversized responses. There are about 636 small
requests in total, with a 0.25 s pause between members.

Expected transfer: about 16.4 MB (14,823,909 bytes of member ranges +
1,598,253 bytes of tails + metadata). Kept on disk: about 16.3 MB.

## Build and verify

`build.sh` (local files only) does the following for each `sources.tsv` row:
1. Inflate the deflate stream (`zlib`, wbits −15).
2. Check its size and CRC32.
3. Read N little-endian uint32 words and keep `word & 0xFFFF` as one byte.
   It does this by byte slicing: byte 0 of each word is the key and byte 1
   must be 0.
4. Write `samples/<id>/alice_point_semantic_class_u8/<split>__<member stem>.u8`.

Index rows add sequence/frame/timestamp, SHA-256, min/max, distinct-class
count, mode class and mode share, and undefined (class 0) share.
`filtered/<id>/build_stats.json` holds per-class totals.

Missing-value policy, the same in all three scripts:
- Unlabelled points keep the source key 0 (`undefined`). Nothing is dropped,
  remapped, reordered or imputed.
- Any semantic key >= 64, a non-whole-word size, a CRC/size mismatch or a
  single-class sweep is fatal.

`verify.sh` does not reuse build code. It:
- re-inflates every stream and decodes it with `array('I')` and
  `word & 0xFFFF`,
- compares each sample byte-for-byte,
- re-checks the index fields, SHA-256, min/max, distinct count and mode
  share,
- checks the inventory and the manifest totals,
- reports the per-sample mode-share distribution and **flags** every sweep
  whose most frequent class exceeds 80%,
- fails if the series-wide mode share reaches 80%.

Flagged sweeps are kept: they are the natural records, and filtering by
class mix would bias the material.

Expected output: 631 samples, 175,727,981 points = values = bytes. Sweeps
hold 158,574 to 438,108 points (median 277,192).

Realized statistics (build of 2026-12-16, concat SHA-256
`380008fa2c526cb9…`):
- 47 distinct class keys over the series; 7 to 25 per sweep (median 13),
- per-sweep mode share 0.199 to 0.997 (median 0.496); series-wide top
  classes soil (31) 29.2%, ego_vehicle (8) 27.7%, low_grass (50) 18.2%,
  gravel (24) 8.1%; undefined (0) is 0.016% of points,
- 4 sweeps are flagged (>80% one class). All four are from
  val/alice_scenario06/sequence11 (frames 0004, 0008, 0012, 0016), which is
  soil-dominated (soil share 0.886 to 0.997).

## Notes and caveats

- The values are categorical class keys, not magnitudes. The precedent is
  accepted per-point LAS classification (`dc_lidar_2015_classification_u8`,
  `noaa_coastal_maine_topobathy_classification_u8`) and segmentation label
  maps.
- The source host is the same as the accepted
  `goose_vls128_lidar_scan_xyz_f32`. That recipe uses a different archive
  (GOOSE 3D val, MuCAR-3 car), a different platform and a different quantity
  (float32 xyz geometry). This recipe uses the GOOSE-Ex archives and only
  their human annotation files.
- `ego_vehicle` (class 8) is about 25 to 36% of many sweeps: the
  excavator's own body and boom. It is part of the published annotation and
  is kept.

Run from the repository root:

```bash
bash staging/gooseex_alice_lidar_point_semantic_class_u8/download.sh
bash staging/gooseex_alice_lidar_point_semantic_class_u8/build.sh
bash staging/gooseex_alice_lidar_point_semantic_class_u8/verify.sh
```
