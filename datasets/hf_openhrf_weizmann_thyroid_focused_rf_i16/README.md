# hf_openhrf_weizmann_thyroid_focused_rf_i16

Raw pre-beamformed ultrasound RF channel data from clinical **focused-transmit
(line-by-line) B-mode thyroid scans**. The source is the Weizmann Institute
SAMPL Lab subset of NVIDIA's Open-H-RF (Hugging Face `nvidia/Open-H-RF`,
subset `weizmann-sampl`, revision `385b5b783dbbbff87dcc12c7af7a025ae39b5cd1`),
licensed CC BY 4.0.

A senior radiologist scanned the thyroid of 30 adult volunteers with a
Verasonics Vantage 128 and an L11-5v linear array (128 elements, 7.6 MHz
centre, 31.25 MHz RF sampling). Each frame is a sweep of 128 focused transmit
beams across the aperture. Every beam records all 128 elements for 2,176
samples, about 70 µs or roughly 5.4 cm of depth.

## What is emitted

- One primary series, `weizmann_thyroid_focused_rf_i16`, with **87 samples**:
  3 frames (n/4, n/2, 3n/4) from each of the 29 files that have the 2,176-sample
  layout. `30_1.hdf5` is pinned but excluded because it uses n_ax 2048 and
  16-transmit chunks.
- Each sample is one complete stored HDF5 chunk,
  `raw_data[frame, 60:75, :, :, 0]`. It holds 15 consecutive focused transmit
  events × 2,176 axial samples × 128 receive elements. Chunk index 4 of 9
  covers transmits 60–74, the centre of the sweep. It is the same index in
  every sample, so edge-aperture regimes are never mixed in.
- Values are native int16 ADC counts, written **verbatim** in the stored C
  order (transmit, axial_sample, receive_element). There is no demodulation,
  decimation, beamforming or reordering.
- Little-endian int16, 8,355,840 bytes per sample, 726,958,080 bytes in total
  (363,479,040 values).
- The index (`samples.jsonl`) records per sample: the upstream file name,
  base frame and used frame, transmit start, chunk address and size, min,
  max, mean, stdev, distinct values, zeros, |x| quantiles, per-element and
  per-transmit stdev ranges, and the sha256. It holds no subject metadata.

## Signal character (authoring probe, 8 chunks from subjects 1, 9, 10, 11)

| chunk | stdev | range | distinct | zeros | median abs | p99 abs |
|---|---|---|---|---|---|---|
| 9_1 f36 / f72 | 222 / 227 | -10875..12163 | 8,000–9,000 | 3.5–4.5% | 9–16 | 803–825 |
| 1_1 f130 / f260 | 173 / 160 | -6678..6369 | 6,100–6,600 | 4.2–5.0% | 9–12 | 629–705 |
| 10_1 f156 / f468 | 370 / 392 | -15007..14805 | 11,700–12,200 | 4.0–4.1% | 13–14 | 1441–1710 |
| 11_1 f31 / f62 | 271 / 204 | -11944..11161 | 7,200–7,900 | 3.6–3.8% | 14–18 | 810–1151 |

Every probed chunk has mean -0.02 to -0.03, an odd-value share of 0.50 and a
modal value of 0. The depth-band RMS falls from about 400–900 counts in the
ringdown and shallow tissue to 3–5 counts in the deepest band. The zlib
ratio is 1.63–1.84.

## Pipeline

- `download.sh` (curl only, range reads only; the files are 3.9–21 GB):
  1. Fetches the subset README and the pinned tree listing. It checks the
     license, contributors and acquisition lines, and that all 30 pinned
     files are listed with the size and LFS sha256 in `files.tsv`.
  2. Resolves HDF5 metadata in rounds of aligned **64 KiB** blocks with
     `scripts/weizmann_plan.py missing`. The chunk B-tree nodes are
     interleaved with the data, so each lookup path needs a few scattered
     blocks (0–5 per file in the probe). `weizmann_plan.py plan` validates
     the superblock checksum and EOF, the sampling, centre, probe and
     demodulation frequencies, the raw_data shape, dtype and chunking, and
     the blosc parameters `(2,2,2,8355840,7,2,5)`. It then writes `plan.tsv`.
  3. Makes one HTTP range request per chunk (3.5–4.2 MB). Each one is
     validated as a complete blosc1 frame.
  4. **Screen**: decodes each chunk and applies the shared content rules. A
     chunk that breaks a rule or duplicates another kept chunk is treated as
     a dropped frame. The README's *Known Issues* section warns about
     Verasonics transfer drops. Such a chunk is moved to `rejected/` and
     listed in `dropped.tsv`, and steps 2–4 repeat with the next frame, at
     most 16 frames past the base.

  Requests use `JOBS=2` parallelism, a `PACE=1` s pause and a growing
  back-off, because Hugging Face returns HTTP 429 on bursts. Transfers are
  bounded by a stall rule (`--speed-limit/--speed-time`), never by
  `--max-time`. Re-runs reuse cached blocks and chunks.
- `build.sh` (local files only) runs the self-test, then the blosc decode
  (zstd CLI plus pure-Python bit-unshuffle). Each chunk must give exactly
  4,177,920 int16 values. The content rules then run, with every violation
  fatal, and the sample and index row are written.
- `verify.sh`:
  - Re-derives the plan from the frame rule, `dropped.tsv` and the cached
    metadata.
  - Re-decodes every rejected chunk to confirm it really breaks a rule or
    duplicates a kept chunk.
  - For 8,192 random positions plus one whole element trace per chunk,
    rebuilds each value bit by bit from the zstd-decompressed bit planes,
    without the bulk unshuffle, and compares it with the sample.
  - Recomputes all statistics, rules and index fields, and checks the
    manifest totals and that every file contributes 3 chunks.

Content rules (shared by the screen, build and verify):

- the chunk is not constant
- mean in [-2, 2]
- odd-value share in [0.45, 0.55]
- zero share in [0.005, 0.30]
- the modal value is in {-1, 0, 1} and covers at most 30% of values
- at least 256 distinct values
- stdev ≥ 10
- median |x| ≤ 128
- max |x| ≥ 256
- every element trace has stdev ≥ 1
- every transmit event has stdev ≥ 5

`scripts/zea_h5.py` is a copy of the pure-stdlib zea HDF5 reader from the
accepted `hf_openhrf_twente_passive_cavitation_rf_i16` recipe (from
us4us/ulmshare), with its logic unchanged. `scripts/selftest.py` covers:

- lookup3, the bit-shuffle transforms and the blosc framing
- a 5-D chunk B-tree
- a full-size 8,355,840-byte chunk with out-of-order blocks, checked
  against the bit-plane definition
- the content rules and the frame rule

## Novelty

Open-H-RF already contributes four local families:

- `hf_openhrf_ulmshare_mouse_brain_iq_i16`: plane-wave baseband IQ
- `hf_openhrf_us4us_ring_usct_forearm_rf_i16`: ring USCT through-transmission
- `hf_openhrf_twente_passive_cavitation_rf_i16`: passive receive only
- `hf_openhrf_nuevosono_porcine_ivus_rf_f32`

None of them is conventional clinical pulse-echo B-mode RF from a linear
array with focused transmits. This subset comes from a different contributor
and uses a different system, probe, transmit scheme and anatomy. Its file
population is new, not a re-slice of an ingested file.

An early Strict v2 `zlsim.py gate` on the 8 probe chunks, in native order,
returned **OK**:

- own best ratio 2.00 (`zl.tokenize_numeric_sorted`), production gap -0.44%
- nearest family `cxc_chandra_acis_evt1_faint_phas_island_i16` at fdist
  0.217 (d_bf 0.045, c_top3 0.045; not a clone)
- then `rousettus_vocalization_pcm_i16` at 0.227 and
  `edinburgh_vctk092_mic1_flac_lpc_residual_i16` at 0.306
- no Open-H-RF family among the nearest
- no interleave warning

An element-major reordering of the same chunks came closer to Chandra (fdist
0.199, d_bf 0.0008, still OK) and raised a lag-5 interleave warning (the RF
period). That is why the native order is kept.

Strict v2 on the full built set (87 samples, build phase) also returned
**OK**:

- own best ratio 1.958 (`zl.tokenize_numeric_sorted`), production gap -0.46%
- nearest `cxc_chandra_acis_evt1_faint_phas_island_i16` at fdist 0.198
  (d_bf 0.066, not a clone)
- then `rousettus_vocalization_pcm_i16` at 0.255 and
  `edinburgh_vctk092_mic1_flac_lpc_residual_i16` at 0.314
- the nearest Open-H-RF family is `hf_openhrf_ulmshare_mouse_brain_iq_i16`,
  at fdist about 0.40
- no redundant series, no sibling clones, no fill or interleave warnings

At download time no frame was dropped (`dropped.tsv` is empty), so every
sample is a base frame n*k//4.

## License and attribution

CC BY 4.0. Evidence: the subset README YAML says `license: cc-by-4.0`, and
the card says "Retain attribution and identify modifications when reusing
the data." The top-level card states CC-BY-4.0 and readiness for commercial
or non-commercial use.

The data are by Yonina C. Eldar, Adi Wegerhoff and Ditza Auerbach (SAMPL
Lab, Weizmann Institute of Science), converted to zea v0.1.6 HDF5 by NVIDIA
Open-H-RF.

Modifications: subset selection (one 15-transmit chunk from each of 3 frames
per file) and blosc decoding. The values and their order are unchanged.

Human-subject data: the scans were acquired under an IRB-approved protocol
with informed consent. The files are de-identified by upstream (de-identified
subject code, no acquisition timestamp). This recipe emits acoustic voltage
samples only and never reads `metadata/subject/*`.
