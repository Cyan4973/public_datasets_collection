# Open-H-RF Twente passive-cavitation RF int16 development

## Outcome

Accepted `hf_openhrf_twente_passive_cavitation_rf_i16` from the University of
Twente `twente-cavitation` subset of the Hugging Face dataset
`nvidia/Open-H-RF`, pinned at revision
`385b5b783dbbbff87dcc12c7af7a025ae39b5cd1`.

This family is distinct from the accepted Open-H-RF recipes:

- `hf_openhrf_us4us_ring_usct_forearm_rf_i16`: active through-transmission ring USCT
- `hf_openhrf_ulmshare_mouse_brain_iq_i16`: active plane-wave baseband IQ
- `hf_openhrf_nuevosono_porcine_ivus_rf_f32`: IVUS float32

Here a 128-element linear array **only listens**: it records receiver noise
plus the acoustic emissions of microbubbles cavitating under a separate
2.25 MHz, 1000-cycle focused drive. There is no transmit or echo structure.
This is new content in a known modality (ultrasound RF channel data), not a
new modality.

## Source and rights

- Source: `twente-cavitation/data/cavitation_bubbles_<P>kPa_<Q>mL_per_min.hdf5`.
  There are 19 files totalling 10,850,533,376 bytes. Each is pinned in
  `files.tsv` with its size and LFS sha256 (zea v0.1.6 HDF5, blosc filter 32001).
- Acquisitions: drive pressures 10, 25, 50, 75, 100, 250, 500, 750 and
  1000 kPa at 0.1 mL/min, plus 10, 50, 100, 500 and 1000 kPa at 0.5 and
  2 mL/min. Each file holds 400 frames at a PRF of 20 Hz.
- Instrument: Verasonics Vantage 256 with an L11-4v array (128 elements,
  0.3 mm pitch, 7.24 MHz centre), sampling at 27.78 MHz. The target is a PVCp
  phantom with a single ~200 µm flow channel.
- License: CC BY 4.0. The subset README at the pinned revision has:
  - YAML `license: cc-by-4.0`
  - "Creative Commons Attribution 4.0 International (CC BY 4.0). Retain
    attribution and identify modifications when reusing the data."
  - "The contributors confirm that the data is cleared for use under CC BY 4.0."
- Attribution: Hermen de Roo, Michel Versluis and Guillaume Lajoinie
  (University of Twente). The manifest carries the attribution and a
  modification statement.
- Personal data: none. This is phantom data, and the README states that no
  human-subject approval is needed.

## Shape and conversion

The natural record is one receive frame: `tracks/track_0/data/raw_data[frame, 0, :, :, 0]`,
16,384 axial samples × 128 elements of int16. One frame is exactly one HDF5
chunk.

`download.sh` fetches with curl range requests only:

- the README and tree listing, re-checking the license lines;
- HDF5 metadata in 1 MiB blocks;
- one range per planned chunk.

`twente_plan.py` checks, for every file:

- the superblock checksum and EOF;
- the sampling, receive and probe centre frequencies;
- the raw_data shape, dtype and chunking;
- the blosc parameters `(2,2,2,4194304,7,2,5)`.

The build decodes each chunk as follows: blosc1 flags 0x94, zstd CLI per
block, then a pure-Python bit-unshuffle. The result must be exactly
2,097,152 int16 values. The build then transposes the stored axial-major,
element-fastest layout to element-major `[128, 16384]`. That makes each
element's trace contiguous and leaves the values unchanged. The same 6 frames
are taken from every file: 33, 100, 166, 233, 300 and 366.

Content rules are shared by build and verify, and any violation is fatal:

- a constant frame
- mean outside [-1, 1]
- odd-value share outside [0.45, 0.55]
- zero share outside [0.01, 0.30]
- a modal value other than -1, 0 or 1, or covering more than 30%
- fewer than 16 distinct values
- stdev below 1.5
- median |x| above 64
- a flat element trace
- a duplicate frame

Nothing is excluded.

## Accepted output

- Files: 19. Frames per file: 6. Primary samples: 114.
- Sample shape: [128, 16384], 2,097,152 values, 4,194,304 bytes (little-endian int16).
- Primary values: 239,075,328. Primary bytes: 478,150,656.
- Download: 186,879,625 bytes, of which 158,630,067 are chunk bytes (1.0–2.1 MB per chunk).
- Overall value range: -2420..2133. Mean: -0.0233..-0.0216 in every frame.
- Frame stdev by drive pressure:

| pressure | frame stdev |
|---|---|
| 10 kPa | 2.15–2.17 |
| 25 kPa | 2.24–2.34 |
| 50 kPa | 2.34–3.31 |
| 75 kPa | 4.0–6.3 |
| 100 kPa | 4.8–12.4 |
| 250 kPa | 15–19 |
| 500 kPa | 21–133 |
| 750 kPa | 37–43 |
| 1000 kPa | 52–193 |

- Strict v2 verdict: OK. Best ratio 3.32 (`zl.tokenize_numeric`), gap -0.91%.
  The nearest family is `ibl_bwm_npx1_ap_raw_chunk_i16`: fdist 0.354,
  d_bf 0.056, c_top3 0.125, not a clone.
- There are no redundant series, sibling clones, fill warnings or interleave
  warnings.

## Judge checks

- **Gate:** `gate.py` passed with no warnings.
- **verify.sh:** re-run independently. It printed `VERIFY OK samples=114 bytes=478150656 files=19 bitplane_probes=2792483`.
- **Decoder reuse:** `scripts/zea_h5.py` diffed against the accepted us4us
  copy. Only the docstring differs.
- **Independent decode:** I parsed the blosc header myself, decompressed each
  block with `zstd -d`, and wrote my own bit-unshuffle (integer bit-plane
  scan). The full frames `10kPa_05mL_f233` and `1000kPa_2mL_f366` match the
  element-major samples byte for byte.
- **Byte statistics** across all 114 index rows: one ADC regime (identical
  mean offset, odd share 0.50, mode share at most 0.186), 114 distinct sha256
  values, no clipping. The values stay within ±2420, far inside the 14-bit ADC
  range.
- **Signal physics:**
  - The 10 kPa noise is band-limited, not white: lag-2 autocorrelation is
    about -0.60, which puts the energy near fs/4, in the probe band.
  - The burst envelope stops at about sample 12,345, where the 444 µs drive
    ends.
  - The element-wise DC offset is -0.02 everywhere.
- **Within-file similarity:** correlation between frames of one file is 0.005
  at 10 kPa and up to 0.72 at 1000 kPa, from the reproducible harmonic
  emission. Only 3–13% of values are equal, and joint zlib is no smaller than
  separate, so the frames are not near-duplicates.
- **Low-information part:** the 18 frames at 10 kPa (16% of samples) are pure
  receiver noise. They are the sub-threshold control acquisitions of the
  documented pressure sweep and genuine output of the same instrument. They
  were kept rather than split off.
- **Rights:** the license lines were read in the cached subset README. No
  credentials appear in any script.
- **Novelty:**
  - The `novelty.py --terms` check matches only the ULMShare recipe, through
    the word "microbubble".
  - `novelty.py --url` crashes inside the tool ("Invalid IPv6 URL"), so I
    checked the URL with grep over `datasets/`, `attempts/` and
    `pipeline/candidates.tsv`. Only this candidate's ledger row matches.
  - The vocabulary and type checks show that the same archive and modality
    are already present (us4us, ULMShare). No downstream 16-bit family is
    ultrasound RF.
  - Labelled `new_content_same_modality`. The manifest's coined
    `measurement_type = passive_cavitation_detection_rf` is a descriptive
    narrowing of `ultrasound_rf_channel_data`.
