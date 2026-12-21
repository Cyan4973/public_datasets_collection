# OpenNeuro ds002336 XP1 In-Scanner BrainAmp MR Raw EEG Int16 Channel Streams

80 complete signed-int16 scalp-EEG channel streams from the CC0 OpenNeuro
dataset ds002336 ("simultaneous EEG and fMRI acquisition during a motor
imagery neurofeedback task: XP1", Inria/IRISA Rennes). The EEG was recorded
by a Brain Products BrainAmp MR plus (64-channel MR cap, 5 kHz, 0.5 µV per
code) **inside a Siemens Verio 3T scanner while EPI volumes were being
acquired**. The published files are the raw Recorder output: the MR gradient
artifact and the ballistocardiogram are not corrected.

Name note: the dataset id contains `tr_epoch` because the scout first
proposed one TR epoch (R128 to R128) per sample. The screener preferred whole
runs, so the natural record here is the **complete continuous channel of one
run**. Nothing is cut at TR boundaries.

## Scope

| run (task eegfmriNF) | frames (= points at 5 kHz) | seconds | R128 triggers | first R128 point | .eeg bytes |
|---|---:|---:|---:|---:|---:|
| sub-xp101 | 2,244,400 | 448.9 | 210 | 149,805 | 287,283,200 |
| sub-xp102 | 2,187,100 | 437.4 | 209 | 105,284 | 279,948,800 |
| sub-xp103 | 2,478,800 | 495.8 | 210 | 360,636 | 317,286,400 |
| sub-xp104 | 2,107,500 | 421.5 | 206 | 54,546 | 269,760,000 |
| sub-xp105 | 2,325,500 | 465.1 | 206 | 272,919 | 297,664,000 |
| sub-xp106 | 2,093,900 | 418.8 | 204 | 54,070 | 268,019,200 |
| sub-xp107 | 2,212,100 | 442.4 | 210 | 48,986 | 283,148,800 |
| sub-xp108 | 2,134,000 | 426.8 | 208 | 55,428 | 273,152,000 |
| sub-xp109 | 2,135,600 | 427.1 | 205 | 86,338 | 273,356,800 |
| sub-xp110 | 2,139,900 | 428.0 | 206 | 84,833 | 273,907,200 |

- 10 runs x 8 electrodes = 80 samples of 2,093,900–2,478,800 values:
  176,470,400 int16 values, 352,940,800 primary bytes.
- Electrodes (fixed and found by name in every header): Fp1, F8, T7, C4, Cz,
  Pz, P7, O2. They span the frontal pole, lateral frontal, temporal, central,
  vertex, parietal and occipital sites, and both hemispheres. Gradient-artifact
  amplitude depends on electrode position and lead geometry, so the set covers
  the range of artifact amplitudes.
- Download: 2,823,721,588 B (ten vhdr/vmrk/eeg triplets) plus the 1,696 B
  dataset description. With the samples, the footprint is about 3.18 GB,
  under the driver's 5 GB per-candidate cap.
- Extraction ratio: about 12.5% of the downloaded bytes are kept. BrainVision
  MULTIPLEXED files interleave all 64 channels at every point, so a
  single-channel stream cannot be range-requested. Whole files are needed.
- Selection: one run per subject for all 10 XP1 subjects, all of task
  eegfmriNF, the bimodal neurofeedback run recorded during continuous EPI. The
  dataset holds 54 runs (eegNF, eegfmriNF, fmriNF, motorloc for all subjects,
  MIpre/MIpost for 7). All 54 share the same header regime and all carry R128
  triggers. They are left out only because of the cap: one task type keeps
  the family a single acquisition protocol. The other 55 scalp electrodes are
  left out for the same reason.

## What the values are

Each sample is the stored BrainVision `INT_16` code of one electrode, copied
unchanged. Voltage in µV = code × 0.5, the same for every channel and run.
The settings below are checked in every header:
- hardware filters: 10 s time constant (0.016 Hz) to 250 Hz, notch off
- software filters: disabled
- amplifier rate: 5000 Hz

From the first `Response,R128` marker onward (the scanner's volume trigger,
every 10,000 points = TR 2 s), each stream is dominated by slice-timed
gradient-switching bursts that repeat with the 2-s volume period. The
ballistocardiogram and the EEG are superimposed on them. The 9.8–72.1 s
before the first trigger (pre-scan) are part of the recorded run and are
kept. The index records `first_r128_point`, `last_r128_point` and
`r128_count` for every stream.

Probe statistics (one mid-run 10,000-point epoch of all 10 runs, plus
131,072-frame mid-run chunks of 3 runs):
- Selected electrodes span about -16,800..29,300 codes.
- They show no saturation. Only the ECG channel clips (2.5–8.3% of points),
  and ECG is never selected.
- Distinct values: 4,000–21,000 per 26-s chunk.
- Longest identical run: 2–3 samples.

int16 is the native width, and its upper bits are used.

Realized build (all 80 complete streams): global range -17,282..32,767 codes.
Exactly one stream saturates: sub-xp101 Fp1 has 185 points at +32767
(fraction 8.2e-5), scattered between 355 s and 438 s of the run. These are
native amplifier saturation codes, kept unchanged; the fraction is far below
the 1% exclusion rule. No other stream has any value at -32768 or +32767,
so no stream was excluded.

## Format and conversion

`scripts/bv_eeg.py`:
1. Parses the `.vhdr` and requires the pinned regime:
   - BINARY, MULTIPLEXED, 64 channels, SamplingInterval 200 µs, INT_16 (no
     big-endian flag)
   - 64 unique channel names, each with an empty reference, 0.5 µV
   - exactly one `ECG` channel
   - a 64-row amplifier table (10 s / 250 Hz / Off), amplifier rate 5000,
     software filters Disabled
2. Parses the `.vmrk`:
   - exactly one New Segment, at point 1
   - the pinned R128 count, first and last points
   - every R128 spacing exactly 10,000
3. Requires the `.eeg` size to equal `n_frames × 128` and its MD5 to equal
   the pinned value.
4. Reads 65,536-frame chunks and takes column *k* of each selected electrode
   (*k* from the header, never hard-coded). It writes each stream as
   little-endian int16 to
   `samples/<id>/brainamp_mr_inscanner_eeg_i16/<sub>_task-eegfmriNF_<electrode>.bin`.

Stream policy (build and verify):
- More than 1% of values at -32768/32767: the stream is excluded and logged
  in `filtered/<id>/ingest_stats.json`. None was excluded in the realized build.
- Fewer than 1000 distinct values, peak-to-peak under 1000 codes, a flat run
  over 5000 samples (1 s), or a duplicate payload: fatal.

Index rows also carry:
- subject, task, channel name, channel number
- resolution, sampling rate
- R128 facts
- min, max, distinct values, clip count and fraction, longest flat run
- sha256
- source key and versionId

## Excluded

- The ECG channel (Ch32): a different signal that clips heavily (2.5–8.3%).
- The other 55 scalp electrodes and the other 44 runs (cap; same regime).
- `derivatives/*/eeg_pp`: gradient- and pulse-corrected, 200 Hz files, which
  are a different regime.
- XP2 (ds002338).
- All fMRI, anatomical and participant files.
- Header metadata: the vmrk New Segment timestamp (recording date) and the
  impedance log.

## Integrity

`download.sh`:
- Runs the parser self-test.
- Checks the pinned description (MD5, Name, License = CC0, DOI v2.0.2).
- For each run, fetches the vhdr and vmrk at their pinned versionIds,
  requires size and MD5, and checks their semantics.
- Fetches the `.eeg` with resumable curl (`-C -`, stall-based
  `--speed-limit/--speed-time`, no `--max-time`, outer retry loop). It
  requires the pinned size and MD5, and checks that the selected channels are
  non-constant at the start, middle and end before renaming the `.part`.

`build.sh` repeats every check before decoding.

`verify.sh` (`scripts/verify_streams.py`) shares no code with the build:
- Re-reads the headers with plain regular expressions.
- Re-decodes every `.eeg` with explicit little-endian `struct` unpacking.
- Compares every sample byte-for-byte.
- Recomputes all index statistics in plain loops and applies the same stream
  policy.
- Checks the manifest `sample_count`/`total_size_bytes`, the ingest stats and
  the on-disk file set.

Tests run in the author phase:
- The parser self-test covers synthetic headers (5 corrupted variants),
  markers (irregular spacing), multiplexed data with 64 random channels
  decoded at 5 chunk sizes, the size-mismatch path and the stats helpers.
- A full build plus verify ran on synthetic `.eeg` files of the exact pinned
  sizes alongside the real headers and markers. This exercised the
  clip-exclusion path, and a one-bit sample corruption was detected.

`discover.sh` re-derives `selection.tsv` from the bucket version listings and
the vmrk files, and reproduces it exactly.

## Run

```bash
bash staging/openneuro_ds002336_xp1_inscanner_eeg_tr_epoch_i16/download.sh   # 2.82 GB
bash staging/openneuro_ds002336_xp1_inscanner_eeg_tr_epoch_i16/build.sh
bash staging/openneuro_ds002336_xp1_inscanner_eeg_tr_epoch_i16/verify.sh
```

All scripts honour `DATA_DIR` (default `.data`) and log to
`$DATA_DIR/logs/openneuro_ds002336_xp1_inscanner_eeg_tr_epoch_i16/`.

## License and safety

`dataset_description.json` (versionId `D4m1Tum19iM30PtuiZ9_qeLop5AA.NKI`,
MD5 `072eebdd2f648f76d58db821da0568fa`) declares `"License": "CC0"` and
`"DatasetDOI": "10.18112/openneuro.ds002336.v2.0.2"`. The data come from the
official anonymous OpenNeuro S3 bucket.

This is de-identified human EEG. Only anonymous voltage-code streams keyed
by BIDS pseudonymous labels are emitted. The recording timestamp in the vmrk
and the impedance log in the vhdr are never copied into samples or the index.

## Novelty (honest label: new content, same modality)

This is scalp EEG, but a byte regime the corpus lacks: raw 5 kHz in-scanner
EEG dominated by periodic MR gradient artifact. Existing EEG families:
- `eeg_physionet`, `chbmit_physionet` (16-bit): clinical or lab EEG outside
  the scanner, at 160–256 Hz.
- `openneuro_ds002778_biosemi_rest_eeg_counts_i32` and
  `openneuro_ds004584_pd_rest_eeg_f32`: other widths.

Strict v2 pilot (24 single-channel 131,072-value chunks from 3 runs, 8
electrodes):
- best_bf 1.948 (top op `zl.delta_int`), production gap -9.7%.
- Nearest families: LibriSpeech PCM16 (fdist 0.134, d_bf 0.23,
  c_top3 0.23), CirCor PCG (0.147, d_bf 0.24), Groove drum PCM (0.148,
  d_bf 0.16).
- Local `esc50_environmental_audio_i16` is at fdist 0.205.
- No EEG family appears among the 10 nearest.
- No clone: every d_bf is at least three times the 0.05 threshold.

The full gate on the realised whole-run streams still has to confirm this.
