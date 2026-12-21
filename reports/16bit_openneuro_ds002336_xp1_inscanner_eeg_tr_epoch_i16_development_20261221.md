# OpenNeuro ds002336 XP1 in-scanner BrainAmp MR raw EEG int16 development

## Outcome

Accepted `openneuro_ds002336_xp1_inscanner_eeg_tr_epoch_i16` from the CC0 OpenNeuro dataset ds002336 v2.0.2. The dataset is XP1 of "A multi-modal human neuroimaging dataset for data integration: simultaneous EEG and fMRI acquisition during a motor imagery neurofeedback task", from Inria/IRISA Rennes.

The family is raw scalp EEG recorded by a Brain Products BrainAmp MR plus (64-channel MR cap, 5 kHz, 0.5 µV per code) inside a Siemens Verio 3T while EPI volumes were being acquired. The MR gradient artifact and the ballistocardiogram are not corrected, so every stream is dominated by slice-timed gradient bursts repeating with the 2-s volume period.

This is new content in a known modality. The 16-bit corpus already holds out-of-scanner scalp EEG at 160–256 Hz (`eeg_physionet`, `chbmit_physionet`), but nothing in this 5 kHz in-scanner gradient regime. Strict v2 measured it STRONG: the production gap is −19.2%.

The id keeps a historical `tr_epoch`: the scout proposed TR epochs, the screener preferred whole runs, and the realized samples are complete channel streams. The README documents this.

## Source and rights

- Source: the anonymous public OpenNeuro S3 bucket (`s3://openneuro.org/ds002336/`). Every object is pinned by versionId, size and MD5 (all ETags are single-part) in `selection.tsv`.
- License evidence: `dataset_description.json`, versionId `D4m1Tum19iM30PtuiZ9_qeLop5AA.NKI`, 1,696 B, MD5 `072eebdd2f648f76d58db821da0568fa`. It declares `"License": "CC0"` and `DatasetDOI 10.18112/openneuro.ds002336.v2.0.2`, and the dataset-level declaration covers the raw BrainVision EEG objects.
- Download: 10 vhdr/vmrk/eeg triplets, 2,823,721,588 B. Multiplexed files interleave all 64 channels per point, so whole files are required; about 12.5% of downloaded bytes are kept.
- Safety: de-identified human EEG keyed by BIDS pseudonyms (sub-xp101..sub-xp110). The vmrk recording timestamp, the impedance log, participants.tsv and all MRI files are never emitted.

## Shape and conversion

Each natural record is the complete continuous stream of one named scalp electrode for one eegfmriNF run. This is the same record kind as the accepted `openneuro_ds003483_vectorview_meg_mag_i16`.

- Electrodes: Fp1, F8, T7, C4, Cz, Pz, P7, O2. They are located by name in every header, and ECG (Ch32) is never selected.
- Conversion: the BrainVision INT_16 multiplexed frames are read in chunks, and column *k* is copied unchanged as little-endian int16. There is no scaling, filtering, re-referencing, artifact correction or trimming.
- Checks on every run:
  - header regime: BINARY, MULTIPLEXED, 64 channels, 200 µs, 0.5 µV, empty reference, amplifier 10 s/250 Hz/notch off, software filters disabled
  - markers: one New Segment at point 1, and pinned R128 count, first and last points, all R128 spacings exactly 10,000 points
  - data file: `.eeg` size = n_frames × 128, MD5 matches
- Stream policy: more than 1% saturated codes excludes a stream. Fewer than 1,000 distinct values, under 1,000 codes peak-to-peak, a flat run over 5,000 points or a duplicate payload is fatal. No stream was excluded. Only sub-xp101 Fp1 carries saturation: 185 points at +32767 (8.2e-5), kept as native codes.

## Accepted output

- Runs: 10 (one eegfmriNF run per XP1 subject), 204–210 R128 triggers each
- Primary samples: 80
- Primary values: 176,470,400
- Primary bytes: 352,940,800
- Sample sizes: minimum 2,093,900 values, median 2,163,500, maximum 2,478,800
- Global range: −17,282..+32,767 codes; distinct values per stream 1,098–42,190; longest flat run 7–15 points
- Aggregate decoded SHA-256 (index order): `e68b093da5b1a364a010dbf641c77ccb38eee9649765bae3c288a92f35af3f8c`
- Strict v2 (driver):
  - best_bf 2.036, top op `zl.delta_int`, gap_pct −19.24
  - nearest family `hf_openhrf_ulmshare_mouse_brain_iq_i16` at fdist 0.1623, not a clone
  - verdict STRONG
  - no redundant series, sibling clones, fill warnings or interleave warnings

## Judge checks

- **Gate:** `gate.py staging/<id>` passed with no warnings.
- **Verify:** `verify.sh` re-run by the judge; exit 0 in 74 s. All 80 samples were re-decoded with `struct` and matched byte for byte; the index statistics, manifest totals and on-disk file set agree.
- **Scripts:** `build.sh` and `verify.sh` make no network calls. No credentials appear in any script.
- **Rights:** I opened the pinned `dataset_description.json` myself. The MD5 matches, and it gives License CC0 with DOI v2.0.2.
- **Bytes:** I decoded 5 streams (xp101 Fp1 and Cz, xp104 T7, xp109 Cz, xp107 O2) with `struct`.
  - Pre-scan and in-scan distributions look plausible, and the most common value covers at most 1.6% of a segment.
  - Correlation is 0.994–0.999 at lag 10,000 (TR) and about −0.1 at lag 7,777. This confirms a gradient-artifact-dominated signal.
- **Electrode independence:** cross-channel correlation within runs xp103 and xp108 ranges from −0.92 to 0.99 and differs between subjects, so the 8 electrodes are not scaled copies. The same electrode across subjects correlates −0.15. All 80 sha256 values are distinct.
- **Novelty:**
  - Grep of datasets/, staging/ and attempts/ finds no ds002336 or ds002338 recipe or registry row.
  - `novelty.py --url` crashed on a malformed URL in another recipe (a tool bug), so the URL check was done by grep. The term search returned no matches, and the --type and --instrument queries returned 0 members.
  - 16-bit scalp EEG exists (`eeg_physionet`, `chbmit_physionet`), hence the label `new_content_same_modality`.
- **Known limitation, cosmetic:** the dataset id says `tr_epoch` although samples are whole-run channel streams, as documented in the README.
