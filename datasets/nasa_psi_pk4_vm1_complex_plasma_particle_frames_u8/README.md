# PK-4 VM1 complex-plasma particle frames (uint8)

Native 8-bit frames from the **VM1 particle-observation camera** of
**PK-4 (Plasmakristall-4)**, the complex-plasma facility in the ISS Columbus
module. A laser sheet lights micrometre-sized microparticles that are levitated
and drift in a DC neon/argon discharge in microgravity. NASA Physical Sciences
Informatics (PSI) distributes the data in the public AWS Open Data bucket
`s3://nasa-psi` (prefix `pk4/`). PK-4 is a joint ESA / Roscosmos experiment
(DLR and JIHT RAS).

## Material

- Source: on-board VM1 recordings
  `pk4/pk4_cNN_*/CNN_RN_BRD_L0/Disk1/{Video,video}/VM1{_,-}AVI*.avi`. These
  are OpenDML (AVI 2.0) files: uncompressed DIB, 8 bpp `BI_RGB`, with a
  256-entry identity grey palette.
- Scope: all **171** VM1 recordings in the **1600x480 ROI mode** (14 ms/frame),
  which spans campaigns C03–C08 (2016–2019, 18 runs). Clips are 0.38–151 GB
  each, 4.26 TB in total. Only byte ranges are fetched.
- Excluded:
  - other VM1 modes: 1600x1200 (228 clips, mostly C00–C02), 1600x600 (30)
    and 1600x267 (4);
  - one VM1 file whose header is all zeros;
  - VM2 (sibling particle camera) and VM3 (plasma-glow camera);
  - ground downlink extracts, `BadFiles` and `.avi.md5` side files.
- Sample: one frame cropped to stored rows 0–478, 1600x479 = **766,400
  uint8 values**. The pixel bytes are copied unchanged from the `00db` chunk.
  Rows stay in stored order: biHeight is +480, so the DIB is bottom-up and
  stored row 0 is the bottom image row.

## In-band acquisition record (cropped)

The first 24 bytes of the last stored row (stored row 479, the top image row,
payload bytes 766,400–766,423) are not pixels. They are a per-frame record of
three little-endian uint64 words written by the acquisition software:

- word0, a timer frequency: 1,496,270,000, 1,496,280,000 or 1,496,290,000;
- word1, a performance counter advancing about 21.37M per frame;
- word2, a counter advancing about 1,785,821 per frame.

The record produced 9 fixed zero pixels and 7–15 apparently "bright" pixels
in every frame. The recipe drops the whole of stored row 479 and keeps
`payload[0:766400]`, the same way the EMPAD recipe drops its metadata rows
128–129. Every statistic below is computed on the cropped pixels. Build and
verify both check that word0 of every probe lies in [1.49e9, 1.50e9].

## Selection (fixed content screen)

1. For each clip, take N = the sum of the super-index `dwDuration` values (it
   must equal the `dmlh` total). The 8 probe positions are frames
   `(2p+1)*N//16` for p = 0..7. A position moves forward to the next entry
   when its index entry is not a 768,000-byte chunk, repeats the previous entry
   (dropped frame), or was already chosen.
2. A probe **passes** only if all three hold on its 766,400 cropped pixels:
   - (a) at least **1,000** pixels have grey **>= 40**. Idle frames show only
     the two-level 9/10 dark floor, with almost no pixels >= 40 (most idle
     probes have 0–2) once the record is excluded;
   - (b) the largest 4-connected region of pixels **>= 128** has at most
     **1,000** pixels. This rejects frames dominated by a saturated
     reflection/glare blob at x ≈ 1250–1550 with no particle cloud. Those
     probes have regions of 1,546–10,495 pixels; kept frames have at most 437
     (median 12);
   - (c) there are at least **30** 4-connected regions of pixels >= 40 with
     >= 3 pixels each, i.e. a resolved particle population. This rejects two
     frames whose bright pixels are a single diffuse, *unsaturated* glare glow
     (2 and 4 such regions; no pixel >= 128, so (b) cannot see them). Kept
     frames have 78 / 431 / 3,672 regions (min / median / max).

   Rule (c) was added in repair after a visual check of the frames that passed
   (a)+(b). The two rejected frames, VM1_AVI_170216_194249 f354 and
   VM1_AVI_181107_123012 f335, come from the same short glare clips as the
   frames the judge listed. Rules (b) and (c) each catch glare the other
   misses: two saturated-glare probes have 32–38 fringe regions and fail only
   (b).
3. Keep **at most 2 passing probes per clip**: the first and the last in time
   order. Kept frames are never adjacent video frames. They are at least N/8
   frames apart.
4. Near-duplicate guard: build and verify both fail if two kept frames differ
   by a mean absolute difference below **0.45** grey levels on every 97th
   cropped pixel. The realized closest pair is 0.594 (C03 161013_112253 f7888
   vs C06 190307_143034 f72148).

`filtered/<id>/screen.tsv` lists every probe with its bright-pixel count,
distinct-code count, largest >= 128 region, particle-region count, per-rule
pass flags and keep flag. `build_summary.json` gives the totals.

Realized build (2026-12-25, repair 1):
- Download: 1,087,046,384 bytes (171 headers 11.2 MB, 777 `ix00` chunks
  25.1 MB, 1,368 probe chunks 1,050.6 MB), 4,525 s. The repair rebuilt from
  these files; nothing was downloaded again.
- Probes: 1,368. 880 fail (a). Of the 488 that pass (a), 2 fail only (b),
  2 fail only (c) and 49 fail both (b) and (c), leaving 435 that pass.
- 102 of 171 clips kept at least one frame.
- **189 frames, 144,849,600 bytes.** Per campaign: C03 42, C04 42, C05 37,
  C06 16, C07 22, C08 30.
- Per kept frame (min / median / max):
  - pixels >= 40: 1,001 / 3,795 / 31,680. 77 frames are faint, sparse
    clouds with fewer than 3,000 bright pixels; each still has >= 78
    separate particle regions;
  - distinct codes: 67 / 237 / 256;
  - share of the single most common code (the dark floor): 0.19 / 0.77 /
    0.88;
  - isolated 0 values remain in 32 frames (2–21 pixels each) as dark-noise
    scatter. The systematic zeros came from the record and are gone.
- zlsim Strict v2 gate (after repair): verdict OK, no redundant series, no
  sibling clones. Own ratio 6.98 (top op `range_pack`).
  - Nearest neighbours by feature distance: MODIS MOD21A2 emissivity u8
    (0.356) and the SCA-CASA sperm microscopy frames u8 (0.367).
  - A `fill_warning` is raised because the mode share is about 0.87 on the
    sampled frames. That dominant value is the camera's genuine dark-noise
    floor (codes 9/10), not a no-data fill.

## Scripts

- `scripts/discover.sh`: how `scripts/selection.tsv` was resolved (bucket
  listing plus 2 KB header range GETs). `download.sh` does not call it.
- `download.sh`: for each clip, range-GETs the 64 KB header, the needed `ix00`
  index chunks (super-index traversal across the RIFF-AVIX segments) and the
  8 probe chunks. Every request sends `If-Match: <pinned ETag>`. It validates
  the header (geometry, bit depth, compression, identity palette), the index
  chunks and each `00db` chunk header and size. Expected download is about
  1.08 GB.
- `scripts/pk4avi.py`: a pure-stdlib RIFF/OpenDML parser and planner. Its
  self-test builds a synthetic 3-segment OpenDML AVI with a dropped-frame
  entry.
- `build.sh` → `scripts/build_frames.py`: crop the record row, screen
  (region search by row-run union-find), cap, apply the near-duplicate guard,
  and write the samples and `samples.jsonl`. Index rows carry the clip,
  campaign, frame index, probe number, bright-pixel count, largest >= 128
  region, particle-region count, min/max and sha256.
- `verify.sh` → `scripts/verify_frames.py`: an independent RIFF/index parser,
  histogram screen and flood-fill region search, with no imports from the
  build code. It checks each record's word0, re-derives the kept set, compares
  the bytes, the index fields and the manifest totals, and rejects constant,
  low-diversity (<32 codes), duplicate and near-duplicate frames. The two
  region implementations agree on synthetic random images.

## Rights

The AWS Open Data Registry entry `nasa-psi.yaml` says: *"License: There are no
restrictions on the use of this data."* (ManagedBy: NASA).

Caveat: the registry's resource description names only the DSI and OASIS
data. `pk4/` sits in the same bucket, and no per-prefix licence file exists.
PK-4 is an ESA/Roscosmos experiment, and NASA PSI distributes its data under
the bucket-wide statement.
