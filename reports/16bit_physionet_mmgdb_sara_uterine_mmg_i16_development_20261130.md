# PhysioNet MMG Database SARA uterine magnetomyography int16 development

## Outcome

Accepted `physionet_mmgdb_sara_uterine_mmg_i16` from the PhysioNet MMG Database v1.0.0 (DOI 10.13026/C2ZW95). The recipe has one primary series, `mmgdb_sara_uterine_mmg_codes_i16`. Its 25 samples are all of the database's recordings.

This is the first magnetomyography family in the corpus. It differs from both nearest families:

- `physionet_tpehg_ehg_i16` measures the same organ, but as electrical surface potentials, unfiltered, at 20 Hz.
- `openneuro_ds003483_vectorview_meg_mag_i16` also uses SQUID biomagnetometry, but records the brain at 1 kHz after tSSS.

The novelty label is `new_quantity` (the uterine magnetic field, measured with an existing biomagnetic SQUID modality), not `new_modality`.

## Source and rights

- Source: https://physionet.org/content/mmgdb/1.0.0/; files from https://physionet.org/files/mmgdb/1.0.0/
- Pinned: `SHA256SUMS.txt` sha256 `0c4123d133f2d0b38a75ec8d7845fbc406bbf07ad7341bdd226c8e491fb45426`. It covers `RECORDS` and all 25 `.hea`/`.dat` pairs, and each file is checked as it arrives.
- License: Open Data Commons Attribution License v1.0 (ODC-By-1.0). The project page states "Anyone can access the files, as long as they conform to the terms of the specified license" and "License (for files): Open Data Commons Attribution License v1.0". The release has no LICENSE file, so `download.sh` saves the page and fails if either phrase disappears.
- Attribution: Escalona-Vargas et al., PLoS ONE 10(10), 2015 (PMC4624716); the dataset DOI; PhysioNet.
- Privacy: de-identified, open-access recordings of 25 women at term. Header clinical comments are not emitted, and neither is the `sensorpositions` geometry record.

## Shape and conversion

Each natural record is one complete SARA recording. The `.dat` holds frame-interleaved WFDB format-16 little-endian int16 values: 24 recordings have 148 signals and `237_40w2d` has 147 (MRC2 absent). Each sample is the same codes transposed to channel-major `[nsig, frames]` in header signal order, with values unchanged.

The codes are the publisher's artifact, not instrument ADC codes. The publisher downsampled 250 Hz to 32 Hz, band-passed 0.1–1 Hz, notched 0.25–0.35 Hz, removed maternal-movement segments, and then requantized each channel with `mat2wfdb`. That last step min-max scales each channel so its extremes land on ±32767. Per-channel gain and baseline go into the index as metadata only.

The movement cuts leave unmarked discontinuities on 960-frame (30 s) boundaries.

## Accepted output

- Samples: 25 (the whole population)
- Channels: 3,699; frames: 763,200 at 32 Hz
- Primary values: 112,921,920
- Primary bytes: 225,843,840 (download 226,121,600 bytes)
- Minimum sample: 2,983,680 values (`235_39w0d`, 148 × 20,160)
- Median sample: 4,830,720 values
- Maximum sample: 5,256,960 values (`204_37w6d`, 148 × 35,520)
- Code range: −32,767 to +32,767 in every channel
  - full-scale counts: +3,731 and −3,731
  - invalid (−32,768) codes: 0
- Degenerate channels: 0
- Low-gain channels (below 100 codes/pT), kept and listed: `211_37w2d` MLP3 and MLJ3, `235_39w0d` MRC2
- Aggregate SHA-256 of all sample bytes in RECORDS order: `0d98a36a8067447022dddf6d33472470c4558a2405621efabe38ca70dd669534`
- zlsim: verdict OK, own compression ratio 4.358
  - nearest by features: `physionet_grabmyo_semg_i16`, distance 0.0423, but its compressor does 64.3% worse on this data
  - nearest by compression: RIMFAX sweep, loss 0.395

## Judge checks

- `gate.py` passed with no warnings. I ran `verify.sh` myself; it passed: 25 samples, byte-for-byte re-derivation with struct `<h`, WFDB checksums, and index-field equality.
- `build.sh` and its Python helpers make no network calls, and no script contains credentials.
- Byte inspection with stdlib `array('h')`:
  - Signals are smooth: for example ch0 of `202_38w0d` at frames 1000–1020 runs −5345 … −3629.
  - Per-channel std is 1.5k–9.8k codes (p0–p99) and delta RMS 100–930.
  - The delta gcd is 1 on every sampled channel; no two channels in any recording are identical; fill mode share is 0.0001.
- Splice discontinuities fall on multiples of 960 frames in every recording, which matches the publisher's movement excision. The README discloses this.
- Low-gain channels:
  - `235_39w0d` MRC2 is artifact-dominated (bimodal near the rails), but it is 1 of 3,699 channels.
  - `211_37w2d` MLJ3 is mostly a narrow band around −4,080, with rare large excursions.
- License: checked on the saved page and by a live curl on 2026-11-30.
- Novelty:
  - `novelty.py --url` matches the host only.
  - Term search finds 'uterine' only in TPEHG EHG and 'squid' only in brain MEG.
  - Type and instrument queries return 0 matches, and the downstream registry has no MMG.
- Homogeneity: one SARA system, one 32 Hz rate, one preprocessing and requantization process, and pT units in every header. The per-channel auto-scaled WFDB layout follows the accepted `physionet_grabmyo_semg_i16` precedent, and channel-major layout follows the CTF MEG and OSCGrid recipes.
