# IBL Brain-Wide Map pykilosort spike sample-index uint32 development

## Outcome

Accepted `ibl_bwm_pykilosort_spike_sample_index_u32`. For each of 24 Neuropixels 1.0 probe insertions, it holds the complete population spike train from IBL's 2024 full-dataset spike-sorting re-run (pykilosort 1.7.0, bucket revision folder `alf/probeNN/pykilosort/#2024-05-06#/`). Each value is the 30 kHz AP-band sample index of one detected spike, all units merged, in native non-decreasing order.

This family is distinct from the other IBL recipes:
- `ibl_bwm_npx1_ap_raw_chunk_i16`: raw AP-band voltages.
- `ibl_bwm_wheel_encoder_position_rad_f64`: wheel encoder angle.
- `dandi_ibl_bwm_spike_amplitudes_f64`: per-spike amplitudes via DANDI:000409. Its subjects are excluded here.

It is also distinct from `dandi_000021_allen_npx_unit_spike_times_f64`, which holds per-unit float64 seconds from a different lab, sorter and archive. It is the first neural spike-time family at 32 bits. Structurally it belongs to the existing sorted integer event-timestamp modality (Prophesee `event_t_us_u32`), so the novelty is new content in a known modality.

## Source and rights

- Bucket: `ibl-brain-wide-map-public` (AWS Open Data Sponsorship Program), anonymous HTTPS GETs (`#` sent as `%23`).
- License: CC BY 4.0. The AWS Open Data registry YAML (`awslabs/open-data-registry/.../ibl-brain-wide-map.yaml`) states `License: CC-BY 4.0` and lists Resource ARN `arn:aws:s3:::ibl-brain-wide-map-public`, the exact bucket of every pinned key. `download.sh` re-fetches the YAML and requires both strings.
- Pins in `sources.tsv`: 24 `spikes.samples` NPY files (1,943,868,832 bytes, multipart ETags re-derived with 8 MiB parts), 24 `_ibl_log.info_pykilosort` logs (13,337,327 bytes, which must state `Starting Pykilosort version 1.7.0`) and 24 SpikeGLX `.ap.meta` sidecars (426,537 bytes; Neuropixels 1.0 / 30 kHz / 385-channel gate and recording-length bound). All are pinned by key, size and ETag.
- Downloaded: 1,957,632,696 bytes.

## Shape and conversion

- Natural record: one probe insertion, i.e. the full `spikes.samples.<uuid>.npy` of one `#2024-05-06#` folder, with one insertion per mouse.
- Decode: NPY header (`'<u8'`, `fortran_order False`, 1-D), payload exactly 8·N bytes, then `array('Q')`.
- Every value is asserted below 2^32 and below the recording length (`fileSizeBytes/770`), and the vector must be non-decreasing and non-constant. The values are then written unchanged as little-endian uint32.
- This is a lossless narrowing to content width: the upper 4 bytes of every source uint64 are zero. There is no offset, delta, sort, dedup or clip.
- Selection, done once by discovery over 258,311 listed keys:
  - 693 eligible re-run insertions.
  - Size window 30–115 MB uint64, i.e. percentiles 0–8.2.
  - Meta and sorter-version gates; DANDI:000409 subjects excluded.
  - Smallest insertion per subject, with lab coverage first.
  - Result: the low-spike-count tail (percentiles 0–6.6), forced by the 1 GB cap at 24 or more insertions.

## Accepted output

- Primary samples: 24 (24 mice; labs: cortexlab 7, danlab 5, angelakilab 3, mainenlab 2, steinmetzlab 2, churchlandlab_ucla, hausserlab, hoferlab, mrsicflogellab and wittenlab 1 each)
- Primary values: 242,983,220
- Primary bytes: 971,932,880
- Minimum sample: 4,147,848 values (danlab DY_018)
- Median sample: 10,307,190 values
- Maximum sample: 13,316,843 values (churchlandlab_ucla UCLA035)
- Global max value: 170,847,997 (28 bits); recordings last 36.7–94.9 min
- Insertions dropped at build: 0
- Strict v2: OK
  - Nearest: `tr_ood:event_t_us_u32` with fdist 0.0956, d_bf 0.152, c_top3 0.177, so not a clone.
  - This family: best_bf 6.55, top op `zl.delta_int`, gap −0.14%.
  - No redundant, sibling, fill or interleave flags.

## Judge checks

- `gate.py staging/ibl_bwm_pykilosort_spike_sample_index_u32`: PASS, no warnings.
- `verify.sh`, re-run by the judge: `verify ok samples=24 bytes=971932880 dropped=0`. This includes the value-by-value uint32-vs-source-uint64 comparison through an independent regex NPY parser and struct decode.
- `build.sh` reads only local `.data/downloads` files; there is no network code in `scripts/ibl_spikes.py`.
- Byte inspection of all 24 samples with stdlib `array`:
  - 0 negative deltas.
  - First values are 21–96 ticks and last values are about 1.0000 × the recording length, so the full sessions are covered.
  - Firing rates are 1.1–4.5 k spikes/s; median gaps are 4–13 ticks, p90 15–46; the longest gap is 0.08 s; no empty 1-s bin.
  - The top byte reaches 3–10, so 32 bits is honest (not hollow) and u16 is impossible.
  - Ties are 2.7–7.3% in 23 samples.
  - Outlier ibl_witten_29: 15.7% ties concentrated in the second half (up to 34% per decile, runs up to 21, p99 of 10 k spikes/s), consistent with an artifact stretch in native sorter output. It is kept, because the recipe applies no cluster-quality filtering, and is noted here.
  - Recorded sample rates are 29,999.89–30,000.40 Hz; the lattice is integer ticks.
- License YAML read from the downloaded copy; it names the exact bucket ARN.
- `novelty.py`:
  - `--terms` matches only this staging recipe.
  - `--type neural_spike_times` returns only the Allen f64 family.
  - `--list-width 32` shows no spike-time family.
  - `--url` crashed on a bracketed URL inside another recipe (a tool bug); a manual grep shows that no recipe uses `spikes.samples`.

## Caveats

- Low-tail selection: these are sparser streams (mean gap 7–26 ticks against about 4.5 at the population median) from the same sorter run. It is a documented trade-off of sample count against representativeness under the 1 GB cap.
- The output sits close to the cap (972 MB). Downstream sub-sampling makes this harmless.
