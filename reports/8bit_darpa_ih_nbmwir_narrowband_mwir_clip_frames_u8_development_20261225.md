# DARPA Invisible Headlights NBMWIR clip frames uint8 development

## Outcome

Accepted `darpa_ih_nbmwir_narrowband_mwir_clip_frames_u8`. Each sample is the complete recording of the narrowband mid-wave-infrared (NBMWIR) camera for one Path/Step scene of the DARPA Invisible Headlights IHTest_202009 campaign (September 2020). That recording is one ENVI BSQ cube of 99 or 100 consecutive 320x240 frames of native 8-bit counts, copied byte-for-byte.

This family is distinct from the accepted `darpa_ih_bbswir_ingaas_frames_u16`, the only other recipe from this archive. That recipe uses the April 2021 campaign, the broadband SWIR camera, different files and native 12-bit counts in uint16. The two recipes share no source object.

## Source and rights

- Source: Kitware-managed AWS Open Data bucket `s3://ihdataset-01` (us-east-2), prefix `IHTest_202009_DistStA/`. It is fetched over anonymous HTTPS.
- Population: 29 `*_NBMWIR[_7deg]_DistStA.raw/.hdr` pairs, in Paths 1, 2, 3, 4 and 6.
  - Two `.raw` pairs share a single-part ETag (MD5), so their bytes are identical: Path4_Step10 equals Path4_Step9, and Path4_Step13 equals Path4_Step12. The higher Step of each pair is marked `keep=0` and never fetched.
  - The later campaigns (202104, 202108, 202112, 202204) carry only BB* sensors, so this is the entire NBMWIR population of the bucket.
- Pinning: every object's key, size, single-part MD5 ETag and band count are pinned in `scripts/selection.tsv`, which is resolved by `scripts/discover.sh`.
- License: CC BY 4.0. The AWS Open Data registry entry `darpa-invisible-headlights.yaml` says: "This work is licensed under CC BY 4.0. ... Distribution Statement A: Approved for public release. Distribution is unlimited." Its resource is `arn:aws:s3:::ihdataset-01`. The recipe preserves the attribution and the Yellin et al. WACV 2024 citation.

## Shape and conversion

- Header checks: each ENVI header must declare `samples=320`, `lines=240`, `data type=1`, `interleave=BSQ`, `header offset=0`, `byte order=0`, and `bands` equal to size/76800.
- Layout: in BSQ, band k is the contiguous frame k, so the headerless `.raw` already forms a typed `[frame, 240, 320]` uint8 array. It is written unchanged.
- Boundaries: one sample per step file. Files are not concatenated and clips are not split.
- Saturation: pixels at 0 and 255 are genuine camera readings and are kept as stored.
- Degenerate-clip rules: build.sh and verify.sh reject any of these:
  - a constant clip or frame
  - fewer than 32 distinct codes, or a mode above 50%
  - more than half the frames repeated
  - any frame shared with another clip

  None fired.
- Caveat: the headers say `sensor type = Unknown`. The NBMWIR identification rests on the upstream file naming, and the camera's gain/AGC step to 8 bits is undocumented. The accepted CitrusFarm FLIR ADK AGC u8 family is the same kind of material.

## Accepted output

- Primary series: `nbmwir_counts_u8`, uint8, native_numeric, role primary
- Samples: 27 (23 x 99 frames, 4 x 100 frames: Path3_Step3, Path4_Step4, Path4_Step14, Path6_Step5)
- Frames: 2,677
- Primary values: 205,593,600
- Primary bytes: 205,593,600
- Sample size: 7,603,200 or 7,680,000 bytes (median 7,603,200)
- Clips per Path: P1 3, P2 1, P3 6, P4 12, P6 5
- Per clip: codes 0..255 (256 distinct), median 27–95, p1 5–19, p99 207–247, mode fraction at most 0.0385, pixels at 0 or 255 at most 0.22%
- Excluded upstream duplicates: 2
- Strict v2: OK
  - best_bf 1.806, top op `zl.delta_int`, gap -1.87%
  - nearest family `noaa_rstn_sagamore_hill_srs_spectra_u8:srs_band_b` at fdist 0.0955, d_bf 6.55%, so not a clone
  - no redundant series, sibling clones, fill warnings or interleave warnings

## Judge checks

- **Gate and verify:** `gate.py` PASS with no warnings. `verify.sh` was re-run by the judge: `verify ok clips=27 primary_bytes=205593600 excluded_duplicates=2`.
- **Local-only build:** `build.sh` and `verify.sh` contain no network calls and read only `.data/downloads/<id>/`. No credentials appear in any script.
- **Geometry (stdlib Python on 7 clips):** in-frame correlation peaks at lag 320 (0.96–0.99), above lags 319 and 321, and falls at 240. That confirms a 320-wide row-major raster with frame-major bands.
- **Motion:** frame-to-frame MAD is 1.4–20 and first-to-last frame MAD is 3.7–25, so the clips are real video, not frozen.
- **Thermal plausibility:** top rows are dark and bottom rows bright, consistent with cold sky over warm ground.
- **Histograms (all 27 clips):** no empty code between p5 and p95, local roughness 0.004–0.012 (no comb from a stretched lower-bit source) and an odd-code share of 0.500. uint8 is the native ENVI data type 1, not a widened code.
- **Near-duplicates:** across all 351 clip pairs, the minimum thumbnail MAD (frames 0, mid and last) is 17.5. No two distinct clips are near-duplicates, and build/verify confirm that no frame is shared between clips.
- **Index cross-check (`struct`):** 27 rows, 205,593,600 bytes, 2,677 frames. The index fields match the manifest `sample_count` and `total_size_bytes`.
- **Rights:** opened the registry YAML and confirmed CC BY 4.0 plus Distribution Statement A for the `ihdataset-01` bucket resource.
- **Population:** the judge's own listing probes show the campaign prefixes 202009, 202104, 202108, 202112 and 202204-20221110. Step folders of the later four carry BBLW, BBMWIR, BBSWIR and BBVIS products, never NBMWIR.
- **Novelty:**
  - `--type`/`--instrument` return no match.
  - `--archive` returns only the BBSWIR u16 recipe.
  - `--url`/`--terms` match nothing downstream for NBMWIR or MWIR. This check had to run through a /tmp wrapper because `novelty.py --url` crashes on two malformed regex-like URLs in other recipes' scripts (`https://[A-Za-z0-9.-]+(...`, `https://www.exomol.com${links[0]}`). That is a tooling robustness issue, not a defect of this recipe.
  - The label is `new_content_same_modality`: the archive is already in the corpus, and 8-bit thermal camera frames already exist (CitrusFarm LWIR).
