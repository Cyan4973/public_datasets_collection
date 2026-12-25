# DARPA Invisible Headlights: September 2020 Narrowband MWIR Camera Step Clips (uint8)

`darpa_ih_nbmwir_narrowband_mwir_clip_frames_u8`

This recipe collects the complete recording of the **narrowband mid-wave-infrared
(NBMWIR) camera** for every distinct Path/Step scene of the **IHTest_202009
(September 2020)** campaign of the DARPA Invisible Headlights off-road dataset
(Kitware, AWS Open Data `s3://ihdataset-01`, CC BY 4.0). Each step is one
ENVI BSQ cube of 99 or 100 consecutive 320x240 frames of native 8-bit counts.
It is copied unchanged as one uint8 sample.

## How this differs from the existing recipe from the same archive

`datasets/darpa_ih_bbswir_ingaas_frames_u16` comes from the same bucket, but the
two recipes share no files, campaign, sensor or quantity:

| | this recipe | `darpa_ih_bbswir_ingaas_frames_u16` |
|---|---|---|
| campaign | IHTest_202009 (Sept 2020) | IHTest_202104 (April 2021) |
| sensor | narrowband **MWIR** (thermal emission, ~3-5 um) | broadband **SWIR** (reflected light, ~1-1.7 um) |
| geometry | 320x240, 99-100 frame clips | 1024x1280, one mid-sequence frame |
| width | native uint8 | native 12-bit counts in uint16 |
| files | `*_NBMWIR[_7deg]_DistStA.raw` | `*_BBSWIR_DistStA.raw` |

This is therefore not a column or width slice of an ingested file. The local
corpus has no other MWIR camera family. The other thermal u8 family,
`ucr_citrusfarm_flir_adk_thermal_agc_frames_u8`, is an LWIR microbolometer
(FLIR ADK) with ROS AGC output.

## Population and selection

- `scripts/discover.sh` lists the `IHTest_202009_DistStA/` prefix with
  ListObjectsV2 (2,048 keys on 2026-12-25). It keeps `*_NBMWIR*_DistStA.raw`
  plus its `.hdr` and writes `scripts/selection.tsv`, which pins key, size,
  single-part ETag (= MD5) and band count.
- There are 29 NBMWIR files: Path1 Steps 1-3 and Path2 Step 1 (no pointing
  suffix), then the `_7deg` files of Path3 Steps 1-6, Path4 Steps 3-16 and
  Path6 Steps 1, 3-6. Paths 5, 7 and 8 have none. The later campaigns
  (202104, 202108, 202112, 202204) have only BBMWIR, never NBMWIR, so this
  is the entire NBMWIR population of the bucket.
- **Upstream duplicates:** two pairs of files have the same MD5 ETag, so
  their bytes are identical: `Path4_Step10 == Path4_Step9` and
  `Path4_Step13 == Path4_Step12`. A range probe of frame 50 confirmed it.
  The copy with the higher Step number is marked `keep=0` and never
  downloaded. That leaves **27 distinct clips**: 23 x 99 frames and 4 x 100
  frames (Path3_Step3, Path4_Step4, Path4_Step14, Path6_Step5).
  The total is 205,593,600 bytes, all of which are kept.

## Conversion

Each header must declare `samples = 320`, `lines = 240`, `data type = 1`,
`interleave = BSQ`, `header offset = 0`, `byte order = 0`, and `bands` equal
to the pinned `size / 76800`. In BSQ order band k is the contiguous frame k,
so the `.raw` bytes already form a `[frame, y, x]` uint8 array. They are
written byte-for-byte to
`samples/<id>/nbmwir_counts_u8/IHTest_202009_Path<P>_Step<S>_NBMWIR[_7deg].u8`.
Files are never concatenated and clips are never split.

Saturated pixels (0 and 255) are genuine readings and are kept. The build
fails if a clip or frame is constant, if a clip has fewer than 32 distinct
codes or a mode above 50%, if more than half of its frames repeat, or if a
frame also appears in another clip.

## Scripts

- `download.sh` fetches the 27 headers and cubes (curl, resumable,
  stall-bounded). It checks size and MD5 against the pins, then the header
  fields and that each payload is not constant.
- `build.sh` works from local files only. It writes the samples, the
  `index/<id>/samples.jsonl` file (shape, per-clip histogram statistics,
  source key and ETag) and `filtered/<id>/ingest_stats.json`.
- `verify.sh` is an independent re-derivation with its own TSV and ENVI
  parsers and a `bytes.count` histogram. It checks bytes, sha256, index
  fields, the duplicate exclusions, degenerate-clip rules and manifest scope.

Logs go to `$DATA_DIR/logs/<id>/`.

## Caveats

- The headers say only `sensor type = Unknown`. The camera model, filter
  band and the AGC or gain step that produced the 8-bit counts are not
  documented. The NBMWIR identification rests on the file naming: every step
  folder also holds a separate BBMWIR broadband MWIR camera.
- The brightness offset of each step varies with the scene (median 22-94 in
  probes). The camera, lattice and scale stay the same.
- Small population: 27 clips. That is the whole source, close to the
  ~20-sample guidance.

## License

CC BY 4.0 (AWS Open Data Registry entry `darpa-invisible-headlights.yaml`):
"This work is licensed under CC BY 4.0. ... Distribution Statement A: Approved
for public release. Distribution is unlimited." Cite Yellin et al., WACV 2024.
