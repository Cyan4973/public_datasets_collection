# Allen Visual Coding Neuropixels unit spike-time float64 development

## Outcome

Accepted `dandi_000021_allen_npx_unit_spike_times_f64` from the published, immutable DANDI:000021 version 0.251116.2246 (Allen Institute - Visual Coding - Neuropixels, Brain Observatory 1.1 stimulus set).

This is the corpus's first neural spike-time family. The nearest neighbours collect different quantities:
- `dandi_ibl_bwm_spike_amplitudes_f64`: IBL per-spike amplitudes in µV, dandiset 000409. That recipe explicitly excludes `spike_times`.
- `zenodo_npx_opto_templates_f32`: Kilosort waveform templates.
- `fermi_gbm_tte_nai_photon_arrival_times_f64`: photon event times from a different modality.

The post-build zlsim gate measured OK: the nearest family is local `gas_sensor_array_drift_uci:gas_feat_045` at distance 0.0846 (loss 0.0031).

## Source and rights

- Source: DANDI Archive dandiset 000021, version 0.251116.2246 (DOI 10.48324/dandi.000021/0.251116.2246).
- Files: the 32 session NWB 2.x HDF5 files (`sub-<subject>/sub-<subject>_ses-<session>.nwb`, 1.74-3.24 GB each, 80.5 GB in total). They are pinned in `sessions.tsv` by asset id, blob id, size, dandi-etag and sha2-256. The 182 per-probe LFP files are not used.
- License: CC BY 4.0. The version metadata reports `"license": ["spdx:CC-BY-4.0"]` and access `dandi:OpenAccess`, and every pinned asset record is OpenAccess. download.sh re-checks all of this on every run.
- Every byte range must return HTTP 206 with `Content-Range START-END/<pinned size>` and the pinned ETag.
- Citation: Siegle, Wakeman, et al. (2025), DANDI:000021/0.251116.2246; Siegle et al., Nature 592, 86-92 (2021).

## Shape and conversion

- Natural record: one spike-sorted unit's complete spike-time vector, i.e. one row of the NWB units table. The slice `[index[u-1], index[u])` of contiguous, unfiltered `H5T_IEEE_F64LE` `/units/spike_times` (NWB description "times (s) of detected spiking events") is copied unchanged as little-endian float64. `spike_times_index` is `H5T_STD_I64LE`.
- Values: seconds on the session master clock. The Allen pipeline maps each probe's ~30 kHz sample clock onto the master clock with a fitted rate and an offset. As a result, the values sit on a per-probe affine lattice of about 33.33 µs rather than on k/30000.
- Bounded subset (rule 7). The full population is 74,658 units and about 3.58 × 10⁹ spikes, so the recipe selects:
  - three blocks per probe, anchored at 1/6, 1/2 and 5/6 of the probe's unit rows (rows follow peak channel);
  - in each block, consecutive whole units up to 1 MiB, never crossing the next anchor;
  - only units with at least 1,000 spikes.
- No quality-label filter is applied. Amplitudes, waveforms and per-unit metrics are excluded as different quantities.
- The reader is the accepted IBL recipe's pure-stdlib HDF5 reader; the code is unchanged and only its docstring differs.

## Accepted output

- Sessions / probes: 32 / 183 (22-82 samples per session)
- Byte ranges fetched: 549, 453,681,952 bytes, plus ~41.3 MB of 64 KiB HDF5 metadata blocks. The driver's download directory totals 495,941,135 bytes.
- Selected units: 2,104; dropped below 1,000 spikes: 439
- Primary samples: 1,665
- Primary values: 56,553,654
- Primary bytes: 452,429,232
- Minimum sample: 1,003 values
- Median sample: 23,443 values
- Maximum sample: 695,209 values (5,561,672 bytes)
- Value range: 0.5101365062793232 to 10,680.73972541392 s
- Equal adjacent pairs: 0
- Float32-exact values: 0
- 1e-6-tick 30 kHz lattice hits: 102 (chance level)
- Aggregate SHA-256 (ordered per-sample hashes), pinned in the manifest: `1c5978dcf983f7c038c6107db66e63941194aa3fb5360d0aa3f572516fc19d29`

## Judge checks

- **Gate:** `gate.py` PASS with no warnings (values 56,553,654, bytes 452,429,232, samples 1,665, median 23,443, widths [64]).
- **Verify:** I ran `verify.sh` from a /tmp scratch directory. It passed in 21 s:
  - the synthetic-HDF5 self-test decodes bit-exactly and rejects all 16 corruption cases;
  - independent re-selection matches the plan;
  - all 1,665 samples byte-compare against the fetched ranges;
  - the aggregate SHA-256 matches the pin.
- **Local build:** build.sh re-plans from cached metadata blocks only. Every Python import is standard library; there is no network code. `nwb_hdf5.py` is identical to the accepted IBL copy apart from its docstring.
- **Bytes:** I decoded 8 random samples with `struct`:
  - all strictly increasing;
  - minimum ISI 0.13-3.7 ms (refractory-consistent), median ISI 35 ms to 0.59 s;
  - 53-197 distinct high-16-bit patterns per sample.
- **Clock lattice:** ISI × 30000 is within ~0.001 of an integer.
  - Fitted per-probe rates for 12 probes in 2 sessions are 29,999.906-30,000.041 Hz, all within ±3.2 ppm.
  - Units on the same probe share one affine lattice.
  - So this is one tick and one scale across the family; the per-probe offsets are not a regime mix.
  - The README's "not on the 30 kHz lattice" holds for absolute values but does not spell out this per-probe affine structure; it is recorded here.
- **Near-duplicates:** across 161 adjacent unit pairs within blocks, coincidence within ±0.2 ms is at most 4.8% (median 0.09%). All 1,665 SHA-256 values are distinct.
- **Row order:** units are contiguous per probe, and the recipe enforces this. `probe_vertical_position` along the rows is monotone except for 1-2 inversions in 179 of 183 probes, so "depth-ordered" in the README is approximate. The selection pins row order, so reproducibility is unaffected.
- **Rights:** the local metadata and a live GET of `/api/dandisets/000021/versions/0.251116.2246/info/` both show `['spdx:CC-BY-4.0']`, `dandi:OpenAccess`, status Valid. There are no credentials, the subjects are mice, and subject metadata is not read.
- **Novelty:**
  - `novelty.py --url` matches only this staging recipe on the dandiset path; the same-host recipes use other dandisets.
  - `--type neural_spike_times --instrument ... --archive ...` returns 0 matches.
  - The vocabulary has no neural spike-time type.
  - zlsim verdict OK (distance 0.0846), mode share 0.0001, no fill warnings.
- **Minor discrepancy:** the README states a download of 496,266,433 bytes; the driver's run measured 495,941,135 bytes (0.07% lower). This does not affect the output.
