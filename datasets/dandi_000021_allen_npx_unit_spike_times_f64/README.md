# Allen Visual Coding - Neuropixels Unit Spike Times (DANDI:000021, float64)

Per-unit spike times of spike-sorted Neuropixels units from the Allen Institute
Brain Observatory "Visual Coding - Neuropixels" survey, Brain Observatory 1.1
stimulus set. The source is the published DANDI dandiset
[000021, version 0.251116.2246](https://dandiarchive.org/dandiset/000021/0.251116.2246)
(DOI 10.48324/dandi.000021/0.251116.2246, CC BY 4.0).

## What is collected

- One primary series, `allen_npx_unit_spike_times_s_f64`. One sample is the
  complete spike-time vector of one spike-sorted unit: the slice of the NWB
  ragged column `/units/spike_times` between consecutive entries of
  `/units/spike_times_index`. The values are little-endian float64 seconds,
  bit-identical to the stored values and in stored order. The NWB description
  reads "times (s) of detected spiking events".
- All 32 Brain Observatory 1.1 session files of DANDI:000021
  (`sub-<subject>/sub-<subject>_ses-<session>.nwb`). The 182 per-probe LFP
  files are not used. Nothing comes from 000022 (Functional Connectivity) or
  any other dandiset. All sessions share one pipeline: Neuropixels 1.0 probes,
  Allen Kilosort2 sorting, and spike times aligned to the session master clock.
- Units are kept whatever their Allen quality label. Units with fewer than
  1,000 spikes are dropped so that each sample clears the per-sample floor.
  Excluded as different quantities: `spike_amplitudes`, `waveform_mean`, and
  every per-unit metric column (firing rate, SNR, isolation distance, and so
  on).

## Clock and width disclosure

- The values are **seconds on the session master clock**. They are **not**
  `sample_index / 30000` on the probe's 30 kHz lattice: the Allen pipeline
  maps each probe's sample clock onto the master clock, so `value × 30000` is
  non-integer. A real-data probe of four units (118,892 values from session
  715093703) found 0 float32-exact values and 0 values within 1e-6 tick of the
  30 kHz lattice. build and verify count `float32_exact_values` and
  `lattice_30khz_values` for every unit and record them in the index and in
  `ingest_stats.json`. The lattice count uses a 1e-6-tick tolerance, so a
  handful of chance hits per million values is expected.
- Within a unit the values are non-decreasing (strictly increasing in all
  1,665 built units). Spike-sorter output can contain equal timestamps, so equal adjacent
  values are kept and counted (`equal_adjacent_pairs`); any decrease is fatal.
- `spike_times_index` is stored as signed int64 (`H5T_STD_I64LE`). The
  candidate card said `<u8`; the recipe pins what the files actually store.

## Bounded subset (protocol rule 7)

The full material is about 3.58 × 10⁹ spikes (28.7 GB of float64) across
74,658 units, too large for the corpus. The recipe takes a fixed,
deterministic subset that spreads units across every probe and across depth:

1. Units of one probe occupy one contiguous run of table rows, ordered by
   peak-channel depth. The probe comes from `units/peak_channel_id` joined to
   `general/extracellular_ephys/electrodes/probe_id`, and contiguity is
   enforced.
2. For a probe with rows `[a, a+n)`, three anchors are placed at
   `r_j = a + floor(n·(2j+1)/6)` for j = 0, 1, 2, that is at 1/6, 1/2 and 5/6
   of the probe's depth-ordered rows.
3. Block j starts at `r_j` and adds consecutive whole units, never past the
   next anchor or the probe's last row, while the block's spike-time bytes
   stay ≤ 1 MiB. A block always holds at least its anchor unit, so a single
   high-rate unit can exceed 1 MiB.
4. Each block is one exact HTTP byte range of the contiguous `spike_times`
   data. Units never straddle a range edge and are never cut. Units under
   1,000 spikes inside a block are fetched but not emitted.

Planned scope, from the HDF5 metadata of all 32 files (pinned per session in
`sessions.tsv` and enforced by meta-plan, build and verify):

| quantity | value |
|---|---|
| sessions / probes with units | 32 / 183 (4-6 per session) |
| byte ranges fetched | 549, 453,681,952 bytes |
| selected units | 2,104 |
| kept units (≥ 1,000 spikes) = samples | 1,665 (22-82 per session, median 53) |
| kept values | 56,553,654 (452,429,232 bytes) |
| spikes per kept unit | 1,003 to 695,209 (median 23,443); largest sample 5.6 MB |

The download is about 495 MB: the 549 ranges plus about 633 HDF5 metadata
blocks of 64 KiB (~41.5 MB) and small JSON files. Whole files (80.5 GB in
total) are never fetched.

Realized build (2026-11-30): exactly the planned 1,665 samples, 56,553,654
values, 452,429,232 bytes. Values span 0.510 to 10,680.74 s. All units are
strictly increasing (`equal_adjacent_pairs` = 0) and none of the values is
float32-exact. 102 values fall within the 1e-6-tick lattice tolerance, which
matches what chance predicts (about 2e-6 × 56.5M ≈ 113), so the values are
not on a 30 kHz lattice. The download came to 496,266,433 bytes. The ordered
aggregate SHA-256 of the per-sample hashes is pinned in
`manifest.toml` (`processing.expected_aggregate_sha256`) and checked by
verify.sh.

## Source and license

- License evidence: `GET https://api.dandiarchive.org/api/dandisets/000021/versions/0.251116.2246/`
  returns `"license": ["spdx:CC-BY-4.0"]` and
  `"access": [{"status": "dandi:OpenAccess"}]` for this published, immutable
  version. download.sh re-checks this on every run, along with the full asset
  listing (whose session NWBs must equal the 32 pinned assets) and every
  asset record (path, size, dandi-etag, sha2-256, S3 contentUrl, OpenAccess,
  subject id).
- Every byte range must come back as HTTP 206 with
  `Content-Range: bytes START-END/<pinned size>` and the pinned ETag (the S3
  ETag equals the DANDI etag), so every range provably comes from the pinned
  blob.
- Citation: Siegle, Josh; Wakeman, Wayne; et al. (2025). Allen Institute -
  Visual Coding - Neuropixels (Brain Observatory 1.1 Stimulus Set), version
  0.251116.2246, DANDI Archive, https://doi.org/10.48324/dandi.000021/0.251116.2246.
  See also Siegle et al., Nature 592, 86-92 (2021).

## Scripts

- `download.sh`: runs the self-test, then fetches and checks the live license
  and asset metadata (`check-metadata`). It walks each file's HDF5 metadata by
  fetching only the 64 KiB blocks the parser reports missing (`meta-plan`,
  about 12 rounds). It then fetches the 549 exact ranges and validates every
  range (`inventory`): size, finite values, inside [0, 14,400] s,
  non-decreasing per unit, and a SHA-256 recorded in `range_sha256.tsv`. Curl
  only. Re-runs resume at range granularity.
- `build.sh`: self-test, re-plan from the cached metadata only (re-checking
  every pin), then writes one sample per kept unit to
  `samples/<id>/allen_npx_unit_spike_times_s_f64/ses-<session>_probe-<probe_id>_unit-<unit_id>.bin`,
  plus `index/<id>/samples.jsonl` and `filtered/<id>/ingest_stats.json`. Index
  min/max are the stored float64 values.
- `verify.sh`: self-test, then `scripts/verify_spikes.py`. It reads each
  index straight from the cached blocks at the pinned address, re-derives the
  probe runs, and recomputes the selection with its own code, which must equal
  the fetched plan. It re-slices every kept unit, byte-compares it with its
  sample, re-checks the missing-value policy (finite, in window,
  non-decreasing, not constant) and every index field, and checks range
  SHA-256s, the exact sample-file set, `ingest_stats.json` and the manifest
  totals.
- `scripts/nwb_hdf5.py`: the pure-stdlib HDF5 reader from the accepted
  `dandi_ibl_bwm_spike_amplitudes_f64` recipe (code unchanged).
- `scripts/selftest.py`: writes a synthetic Allen-like NWB/HDF5 file byte by
  byte (two probes, 12 units) and checks bit-exact decoding, the selection
  rule, MissingBlock reporting, and 16 rejection cases (chunked or filtered
  spike_times, float32, unsigned index, non-monotone index, bad last index,
  duplicate ids, interleaved probes, unknown channel, wrong description,
  decreasing, NaN, negative, out-of-window, bad EOF, bad signature).

## Novelty and neighbours

- No spike-time family exists in `datasets/`, the registry, the pipeline
  ledger or the downstream registry (`novelty.py --url .../dandiset/000021
  --terms spike_times neuropixels allen`). The nearest DANDI and Neuropixels
  recipes collect different quantities: `dandi_ibl_bwm_spike_amplitudes_f64`
  (IBL amplitudes in µV, dandiset 000409; it explicitly does not collect spike
  times), `zenodo_npx_opto_templates_f32` (Kilosort waveform templates),
  `dandi_000020_patchseq_current_clamp_f32` (intracellular membrane
  potential).
- Byte-level, the scout's zlsim screen of about 375k real values put the
  nearest 64-bit family at distance 0.093 (downstream `jpl_cad_dist`), above
  the 0.05 redundancy threshold. Fermi GBM photon event times were not among
  the nearest. The post-build `zlsim.py gate` is authoritative.

## Caveats

- This is a bounded subset (2.2% of units by count), not the full survey.
  The depth anchors are deterministic, not random.
- Units are not filtered by the `quality` column (or any other metric),
  only by the 1,000-spike floor. Whatever the published units table holds is
  genuine sorter output with the same quantity and unit.
- The per-unit spike count, and therefore the sample size, varies by about
  700× across units (1,003 to 695,209 spikes).
