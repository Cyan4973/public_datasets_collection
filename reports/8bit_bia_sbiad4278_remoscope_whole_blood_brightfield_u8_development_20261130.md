# S-BIAD4278 Remoscope whole-blood brightfield uint8 development

## Outcome

Accepted `bia_sbiad4278_remoscope_whole_blood_brightfield_u8`: 136 native 8-bit camera frames from the CZ Biohub Remoscope label-free imaging cytometer, one per experiment store of BioImage Archive study S-BIAD4278.

The frames are transmitted near-UV (405 nm LED) brightfield images of a flowing monolayer of unstained human EDTA whole blood. Haemoglobin absorbs strongly in the Soret band, so red cells show as dark discs (about 40-80 DN) on a bright plasma background (about 210-230 DN).

The family is new to the corpus as a measured quantity: absorption-contrast imaging cytometry of a dense blood monolayer. The closest 8-bit microscopy families measure different quantities:
- `bbbc030_cho_dic_images_u8`: DIC optical-path gradient relief;
- `bbbc007_fluorescence_u8`: sparse fluorescence emission;
- `zenodo_offaxis_dhm_holograms_u8`: interference carrier fringes.

zlsim measured the breadth as OK. The nearest family is downstream `adcp_echo_intensity_u8` at feature distance 0.044, but its compression loss of 26.3% is far from compression-equivalent.

## Source and rights

- Source: EMBL-EBI BioImage Archive study S-BIAD4278, DOI 10.6019/S-BIAD4278, released 2026-10-30. Title: "Remoscope Label-free whole-blood images of sepsis positive, non-infectious critically ill, and healthy human samples".
- Files: `remoscope_ICU_healthy/data/<exp>/<exp>_images.zarr.zip` on `ftp.ebi.ac.uk`. There are 136 ZIP64 zarr v2 stores of 6.9-15.9 GB each, 2,148,842,435,776 bytes in total.
- Inventory: `acquisition_filelist.json`, 204,520 bytes, SHA-256 `f333fa3b3720cdf354482d6619d2229afbd95974981b1889784c348044884398`. The sizes of all 136 stores are pinned in `stores_pinned.tsv`.
- License: CC BY 4.0. The top-level Study section of the BioStudies record (`/api/v1/studies/S-BIAD4278`) carries the attribute `License = CC BY 4.0` with the legalcode URL, so it covers every file of the study. `download.sh` fails if the attribute is missing.
- Safety: the images show anonymous unstained blood cells. The clinical and demographic CSV, class labels, segmentation masks and regionprops are never downloaded or emitted.

## Shape and conversion

Each natural record is one Remoscope camera frame: a zarr chunk `0.0.<k>` of shape (772, 1032, 1) uint8, stored as a STORED (method 0) ZIP member of 796,704 bytes.

For each store, `download.sh` range-reads four things:
1. the 4 KiB tail (ZIP64 EOCD, checked against pins);
2. the exact central directory;
3. the `.zarray` member;
4. the local header and payload of the middle present chunk, `sorted(present)[n//2]`.

It never fetches a whole store. The `.zarray` must declare `|u1`, compressor and filters null, chunks [772,1032,1] and order C. The local header is re-parsed with its own lengths and must match the central directory. The CRC-32 is recomputed and the SHA-256 must match `frames_pinned.tsv`.

The middle frame is counted from the central directory, not from the declared shape. Five stores hold fewer than 20,000 chunks; 0129, for example, declares 20,000 frames but holds 8,698, so its frame is chunk 4349.

The payload is written unchanged, row-major, with no flat-field correction, crop or tile. Per-frame telemetry (LED PWM value and background mean) is recorded only as provenance in the index and in `frame_stats.tsv`.

## Accepted output

- Series: `remoscope_frame_u8` (primary, native_numeric, uint8)
- Samples: 136, one per experiment, covering all stores; fallbacks used: 0
- Values per sample: 796,704 (772 x 1032)
- Primary values and bytes: 108,351,744
- Frame mean DN: min 76.5, median 112.3, max 184.8 (MAD 9.8); no outliers beyond 5 robust sigma
- Distinct values per frame: 185-232; maximum mode share 3.4%; zero fraction 0
- Downloaded ranges: 285,087,490 bytes, mostly 174.6 MB of central directories and about 108.5 MB of chunk members

## Judge checks

- **Gate:** `gate.py` PASS with no warnings. Primary: 108,351,744 values, 136 samples, median 796,704 values.
- **Verify:** `verify.sh` PASS on my own run, an independent central-directory walk with a byte-for-byte sample comparison. `build.sh` reads only local files, and all network I/O is curl in `download.sh`.
- **Bytes:** inspected with stdlib Python on 11 samples and all 136 index rows.
  - The histogram is bimodal: for 0002, 35% of pixels fall in 48-79 DN and 23% in 192-223 DN.
  - Lag-1 correlation is 0.99. Correlation peaks at lag 1032 (0.995) against 0.65-0.78 at lags 1024 and 1040, which confirms the row width.
  - Clipping at 255 is at most 0.015% of pixels.
  - There are no near-duplicates: on downsampled frames the closest pair differs by 45 DN mean absolute difference, and the median pair by 63 DN.
- **Homogeneity:** the 44 low-LED-PWM runs (about 0.18-0.20, in 0038-0122) match the other 92 runs.
  - Frame mean: 113.3 vs 112.3 DN. Background: 223.9 vs 225.2 DN.
  - Background-region residual noise SD: 1.39-1.47 vs 1.41-1.65 DN. Delta entropy: 4.2-4.5 vs 3.8-4.6 bits.
  - So the closed-loop LED control produces one regime, and the low-LED runs are rightly kept.
- **Rights:** I fetched the live BioStudies record and confirmed the licence attribute sits on the Study section. The scripts hold no credentials, and no label or clinical fields appear in the emitted index.
- **Novelty:**
  - `novelty.py` URL, terms and type/instrument/archive checks found nothing comparable locally, in the registry, in the ledger or downstream.
  - The downstream 8-bit family lists contain no blood or brightfield cytometry material.
  - Labelled `new_quantity` rather than `new_modality`, because 8-bit transmitted-light cell microscopy (DIC) already exists locally.
