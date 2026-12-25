# CADICA coronary angiography cine frames uint8 development

## Outcome

Accepted `mendeley_cadica_siemens_artis_zee_coronary_angiography_cine_frames_u8`. The material is X-ray invasive coronary angiography (ICA) cine runs from the CADICA dataset (Jiménez-Partinen et al., *Expert Systems* 41(12):e13708, 2024). The runs were recorded on a Siemens Artis Zee at Hospital Universitario Virgen de la Victoria, Málaga, at 10 fps. Each was published as one lossless 8-bit grayscale 512x512 PNG per frame.

This is the corpus's first fluoroscopic X-ray cine family:
- **What it adds:** consecutive 0.1 s low-dose exposures of the beating heart, with quantum noise, contrast wash-in and strong frame-to-frame redundancy.
- **What already exists:** 8-bit projection X-ray stills (`nihcc_chestxray14_frontal_radiograph_png_u8`, `tcia_cmmd_native8bit_mammogram_pixels_u8`) and 16-bit X-ray frame sequences (NIST AM-Bench). So the novelty is new content in a known modality, not a new modality.
- **Strict v2:** OK. The nearest family is `nasa_pds_cassini_rpws_wbr_10khz_waveform_u8` at fdist 0.2398 (d_bf 0.43). best_bf is 2.96 (top op `zl.delta_int`) and the production gap is +0.02%.

## Source and rights

- **Source:** Mendeley Data `p9bpx9ctcv` version 5 (DOI 10.17632/p9bpx9ctcv.5), published 2025-11-05 by the CADICA authors at Universidad de Málaga.
- **Bulk zip:** `https://data.mendeley.com/public-api/zip/p9bpx9ctcv/download/5`, 3,072,373,423 bytes.
  - It holds one deflated member, `CADICA.zip`: CRC32 `0x015cee5c`, 3,076,112,179 bytes, with API sha256 `ac945f946d076ac426975b9096d030df0b5a00ff5ac2c284eb5747b43dbad97b`.
  - These values are pinned and re-checked on every download.
- **Licence:** CC BY 4.0. The public API record declares `data_licence.short_name = "CC BY 4.0"` with url `http://creativecommons.org/licenses/by/4.0`, and `confidential = false`. The deposit is a single file, so the licence covers exactly the emitted frames.
- **Safety:**
  - The frames are de-identified clinical images, and `contains_sensitive_data = true` is declared.
  - The samples hold pixels only. The clinical `metadata.xlsx` is never read, and the index keeps only the published pseudonymous pX/vY folder names.
  - No burned-in text or overlays were seen; native-block frames never use code 255.

## Shape and conversion

- **Natural record:** one complete angiography video (cine run). A sample holds all its frames in integer frame order, each 512 rows of 512 uint8 values, top row first (`sample_shape [frames, 512, 512]`).
- **Decoding:** each PNG is decoded by inflating its IDAT data and undoing the PNG row filters (types 0–4). IHDR is pinned to 512x512, bit depth 8, colour type 0, non-interlaced. Stored values are written unchanged: no window, crop, resample or frame drop.
- **Export regimes:** CADICA v5 mixes three DICOM-to-PNG grey mappings by patient block:
  - p16–p24 and p34–p42: a fixed native window with contiguous codes, maximum at most 238, never 255;
  - p1–p15: a per-frame full-range stretch with 17–127 gap runs;
  - p25–p33: a stretching lookup table with 65–106 gap runs.
- **Selection:** only the native-window block (333 videos, 16,006 frames) is used. 48 videos are evenly spaced over it, sorted by (patient, video).
- **Regime check:** build and verify both enforce it on every selected frame: code 255 unused and at most 8 gap runs (realized worst is 6).
- **Known stray:** one publisher stray frame (`selectedVideos/p32/v10/input/p30_v2_00021.png`, a byte-identical copy of p30/v2 frame 21) is skipped by a pin that checks its CRC32, size and twin. Any other misplaced frame is fatal.

## Accepted output

- Source videos listed: 668 (382 selectedVideos, 286 nonselectedVideos), 31,499 input frames, 42 patients
- Native-window block: 333 videos, 16,006 frames
- Primary samples: 48 (28 selectedVideos, 20 nonselectedVideos), 18 patients
- Frames: 2,365 (9 to 101 per video; no frame-number gaps, no constant frames)
- Primary values = primary bytes: 619,970,560
- Minimum sample: 2,359,296 bytes (9 frames)
- Median sample: 12,451,840 bytes
- Maximum sample: 26,476,544 bytes (101 frames)
- Distinct codes per sample: 125–232; union 234, intersection 111
- Value range: 28–233, plus zeros in p19/v5's collimator border (12.3%)
- Aggregate decoded SHA-256 (samples in (patient, video) order): `e58134aa26ce3efc21470347c37575107b9344e18d416a1d65a5af3c895ae0f6`
- Known source artifact: p38/v6 frame 38 is a pixel repeat of frame 23. The source PNGs have the same size, a different CRC and identical pixels. It is reproduced as published (1 of 2,365 frames).

## Judge checks

- **Gate:** `python3 tools/autocollect/gate.py staging/<id>` passes with no warnings.
- **Verify:** `bash verify.sh` passes when I run it myself (about 15 s). It runs the selftest, then a single streaming pass of reader B over 37,926 inner entries, an independent selection re-derivation, a byte-compare of all 2,365 frames with decoder B, a recompute of every index statistic, and the manifest counts.
- **build.sh:** confirmed local-only, with no network calls.
- **Third decoder:** I extracted members from the local archive and decoded them with ffmpeg (`-pix_fmt gray`). p16_v11 frames 1 and 15 and p37_v3 frame 41 match the stored sample bytes exactly.
- **Regime survey:** I surveyed 33 frames over 15 patients across all three blocks.
  - Excluded blocks: 89–125 gap runs per frame, maximum 255 (with up to 3,534 pixels at 255).
  - Native block: 0–1 gap runs, maximum 161–233, never 255, means 110–140.
  - p19/v5's border runs smoothly from 0 to about 22 and sits in the same window.
- **Bytes:** with stdlib Python I measured H0 5.9–6.9 bits and horizontal-delta entropy of about 2.4–3.0 bits. Consecutive-frame mean absolute difference is 1.3–5.6 DN, so no frame is frozen. An exact-hash and coarse near-duplicate frame scan over all 48 samples found only the p38/v6 publisher repeat, which I traced to the source PNG members.
- **Visual check:** I inspected 20 frames rendered to PNG. All are genuine angiograms: catheters, contrast-filled coronaries, one pigtail ventriculography or aortography run, and a consistent vignette. No text overlays.
- **Rights:** I read `data_licence`, the description and the method in the downloaded API JSON myself. No credential patterns appear in any script.
- **Novelty:**
  - Grep finds no CADICA or p9bpx9ctcv entry in datasets/, the registry or downstream.
  - `novelty.py --type/--instrument` finds 0 same-type and 0 same-instrument entries; the only angiography term hit is the 16-bit IXI MR TOF.
  - `novelty.py --url` crashes with the full Mendeley URL on an unrelated urlparse error inside the tool, so I checked host and URL matches by grep instead.
  - The vocabulary shows 8-bit `projection_radiograph` entries, hence `new_content_same_modality`.
- **Strict v2 (driver):** OK. No redundant series, sibling clones, fill warnings or interleave warnings.
