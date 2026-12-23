# hf_openhrf_twente_passive_cavitation_rf_i16

Raw **passive** ultrasound RF channel data from the University of Twente
*Passive Cavitation Detection of Flowing Microbubbles* subset of NVIDIA's
Open-H-RF (Hugging Face `nvidia/Open-H-RF`, subset `twente-cavitation`,
revision `385b5b783dbbbff87dcc12c7af7a025ae39b5cd1`), CC BY 4.0.

A Verasonics Vantage 256 with an L11-4v linear array (128 elements, 0.3 mm
pitch, 7.24 MHz centre, 27.78 MHz sampling) **only listens** while a separate
2.25 MHz single-element transducer insonifies microbubbles flowing through a
~200 µm channel in a PVCp phantom (1000-cycle pulses, PRF 20 Hz, 400 frames
per acquisition). The 19 acquisitions vary only the drive pressure
(10–1000 kPa) and the microbubble flow rate (0.1 / 0.5 / 2 mL/min).

## What is emitted

- One primary series `twente_passive_cavitation_rf_i16`: **114 samples**, one
  per whole passive receive frame. That is 6 frames (33, 100, 166, 233, 300, 366
  of 400, the same frames in every file) from each of the 19 files.
- Each sample is `raw_data[frame, 0, :, :, 0]` (16,384 axial samples × 128
  elements), native int16 ADC counts with values unchanged. It is written
  **element-major** as shape `[128, 16384]`, so each element's trace is
  contiguous in time. The source stores the frame axial-major with the
  element index fastest. The reordering is a transposition of one frame and
  nothing else.
- Little-endian int16, 4,194,304 bytes per sample, 478,150,656 bytes in total
  (239,075,328 values).
- The index (`samples.jsonl`) records per sample: source file, frame,
  `pressure_kpa`, `flow_ml_per_min`, chunk address and size, min, max, mean,
  stdev, distinct values, zeros, |x| quantiles, per-element stdev range and
  sha256. `filtered/<id>/ingest_stats.json` holds a per-pressure summary
  (stdev, range, distinct values, |x| quantiles).

## Signal character (authoring probes, 8 frames from 4 files)

| file | frame stdev | range | distinct | median abs |
|---|---|---|---|---|
| 10 kPa, 0.1 mL/min | 2.16 | -11..12 | 24 | 1 |
| 100 kPa, 0.5 mL/min | 4.8–6.3 | -47..42 | 65–89 | 2 |
| 500 kPa, 2 mL/min | 118–125 | -1548..1292 | ~2,400 | 18–20 |
| 1000 kPa, 0.1 mL/min | 59–62 | -932..833 | ~1,170 | 21–24 |

Every probed frame has mean -0.022 to -0.023, an odd-value share of 0.50 and
a modal value of 0. The ADC offset, lattice and noise floor are the same in
every file, and the cavitation emissions add bursts whose amplitude grows
with pressure. The low-pressure files (10–75 kPa) are mostly receiver noise:
genuine native ADC output of the same instrument, kept as stored and not
split off. The build log and `ingest_stats.json` report the realized
per-pressure statistics.

Realized build (114 frames, 158,630,067 chunk bytes decoded, 478,150,656
output bytes), per drive pressure:

| pressure | samples | frame stdev | min..max | distinct | min element stdev |
|---|---|---|---|---|---|
| 10 kPa | 18 | 2.15–2.17 | -12..12 | 21–24 | 2.00 |
| 25 kPa | 6 | 2.24–2.34 | -12..14 | 24–26 | 2.00 |
| 50 kPa | 18 | 2.34–3.31 | -19..21 | 26–41 | 2.01 |
| 75 kPa | 6 | 4.01–6.28 | -38..40 | 51–79 | 2.10 |
| 100 kPa | 18 | 4.81–12.38 | -94..88 | 65–177 | 2.17 |
| 250 kPa | 6 | 15.3–18.9 | -285..197 | 282–407 | 3.45 |
| 500 kPa | 18 | 21.5–132.8 | -1629..1476 | 480–2596 | 4.46 |
| 750 kPa | 6 | 36.6–43.1 | -668..542 | 824–970 | 6.32 |
| 1000 kPa | 18 | 51.6–192.8 | -2420..2133 | 905–3702 | 7.90 |

The 48 frames at 10–75 kPa (42% of samples) are nearly pure receiver noise:
every element trace has stdev ≥ 2.0 counts, none is flat or empty. Within a
drive pressure, the higher flow rates give stronger emissions (at 500 kPa:
stdev about 30 at 0.1 mL/min, about 103 at 0.5 and about 125 at 2 mL/min).

## Pipeline

- `download.sh` (curl only, never a whole file; files are 420–840 MB):
  1. Fetches the subset README and the pinned tree listing. It checks the
     license, contributor and acquisition lines, and that exactly the 19
     pinned files are listed with the size and LFS sha256 from `files.tsv`.
  2. Resolves HDF5 metadata in rounds of aligned **1 MiB** blocks, using
     `scripts/twente_plan.py missing`. The authoring probe needed block 0
     (superblock, groups, heaps, the whole raw_data chunk B-tree) and the
     last block of each file. `twente_plan.py plan` validates the
     superblock checksum and EOF, the frequencies, the raw_data
     shape/dtype/chunking and the blosc parameters `(2,2,2,4194304,7,2,5)`,
     then writes `plan.tsv` with the chunk address and size of each planned
     frame, read from the chunk B-tree.
  3. Makes one HTTP range request per chunk (1.0–1.9 MB) and validates each
     one as a complete blosc1 frame.

  Hugging Face answered HTTP 429 to bursts of small range requests while
  this subset was being probed. The script therefore makes about 150
  requests, all large, with `JOBS=2` parallelism and a `PACE=1` s pause, and
  retries with a growing back-off. Re-runs reuse cached blocks and chunks.
- `build.sh` (local only): self-test, then blosc decode (zstd CLI plus
  pure-Python bit-unshuffle). A short or failed decode is fatal; each chunk
  must give exactly 2,097,152 int16 values. The frame is transposed to
  element-major, the content rules run, and the sample and index row are
  written.
- `verify.sh`: re-resolves every chunk location from the cached metadata.
  For 8,192 random positions plus one whole element trace per frame, it
  rebuilds the value bit by bit from the zstd-decompressed bit planes, without
  using the bulk unshuffle or the build's transposition, and compares it with
  the sample at `e*16384 + a`. It then recomputes every statistic, rule and
  index field, and checks manifest totals and that all 19 files contribute the
  same 6 frames.

Content rules (shared by build and verify, all fatal, nothing excluded):

- the frame is not constant
- mean in [-1, 1]
- odd-value share in [0.45, 0.55]
- zero share in [0.01, 0.30]
- the modal value is in {-1, 0, 1} and covers at most 30% of values
- at least 16 distinct values
- stdev ≥ 1.5
- median |x| ≤ 64
- no flat element trace (element stdev ≥ 0.5)
- no duplicate frame

`scripts/zea_h5.py` is the pure-stdlib zea HDF5 reader of the accepted
`hf_openhrf_us4us_ring_usct_forearm_rf_i16` recipe, with the logic unchanged.

## Novelty

Open-H-RF already contributes:

- `hf_openhrf_us4us_ring_usct_forearm_rf_i16`: active through-transmission
  USCT RF
- `hf_openhrf_ulmshare_mouse_brain_iq_i16`: active plane-wave baseband IQ
- `hf_openhrf_nuevosono_porcine_ivus_rf_f32`

This subset comes from a different contributor and uses a different
acquisition mode: passive receive-only listening to bubble emissions, with no
transmit or echo structure. An early Strict v2 `zlsim.py gate` run on 8 probe
frames returned **OK**. The nearest family was
`ibl_bwm_npx1_ap_raw_chunk_i16` at fdist 0.336, and no clone was found. The
us4us and ULMShare families were not among the 10 nearest. The Strict v2
gate on the full 114-frame build also returned **OK**: best ratio 3.32
(`zl.tokenize_numeric`); nearest `ibl_bwm_npx1_ap_raw_chunk_i16` (fdist 0.354,
d_bf 0.056), then `figshare_oscgrid_comtrade_raw_adc_i16` (0.362); no clone,
no sibling clone, no interleave warning. No Open-H-RF family and no SDR IQ or
DAS i16 family was among the 10 nearest, apart from
`zenodo_v16_nb_iot_sigmf_ci16` at fdist 0.420.

## License and attribution

CC BY 4.0 (subset README YAML `license: cc-by-4.0`; "Retain attribution and
identify modifications when reusing the data."; "The contributors confirm
that the data is cleared for use under CC BY 4.0.").

Data by Hermen de Roo, Michel Versluis and Guillaume Lajoinie (University of
Twente, Physics of Fluids), converted to zea v0.1.6 HDF5 by NVIDIA Open-H-RF.

Modifications: subset selection (6 of 400 frames per file), blosc decoding
and element-major reordering. The values are unchanged.
