# Blue Brain SSCx hex0 CoreNEURON simulations: SONATA spike-report times (float64)

One sample = the complete `timestamps` array (ms, float64, sorted by time) of
one CoreNEURON simulation's SONATA spike report, for the 315 distinct
simulations (of 330) of
Blue Brain Open Data SSCx campaign `ae0e75e96c`.

## Source and license

- Bucket: AWS Open Data `s3://openbluebrain` (anonymous HTTPS,
  `https://openbluebrain.s3.amazonaws.com/`), managed by the Open Brain
  Institute.
- License: CC-BY-4.0. The AWS registry entry
  (`awslabs/open-data-registry/datasets/bluebrain_opendata.yaml`) says
  `License: CC-BY-4.0` for `arn:aws:s3:::openbluebrain`. The bucket's
  documentation README (github.com/BlueBrain/OpenData) ends with "Copyright (c)
  2024 Blue Brain Project/EPFL licensed under CC-BY 4.0". `download.sh` fetches
  both on every run and checks these statements.

## Scope

`Simulation_data/Simulation_Campaigns/Rat/SSCx/ae0e75e96c/` is the
`stage_2_1st_connected_iteration` calibration campaign:

- 33 parameter-point UUIDs × 10 indices = 330 simulations
- the hex0 column of the SSCx HexO1 microcircuit, with the original (`O1_data`)
  or a rewired (`ConnRewireOrder{1..5}Hex0EE`) connectome
- 10 target fractions (0.1–1.0) of in-vivo firing rates
- CoreNEURON, dt 0.025 ms, tstop 6500 ms, random_seed 1
- layer-wise OU conductance injection from 250 ms
- recurrent connections off from 0.025 ms until they are reconnected at 1000 ms

Files are pinned in `files.tsv`: key, size and single-part MD5 ETag of every
`spikes.h5` and `simulation_config.json`. `discover.sh` documents how they were
resolved from the paginated `list-type=2` listing (continuation-token).
Download: 347,975,008 bytes of spike reports plus 1.76 MB of configs.

Deliberately excluded:

- campaign `7a094778ea` (373 sims): a different circuit build (Bio_M 20200805)
  that stays unconnected, with tstop 1000 ms
- the 60-simulation campaigns of other circuits and protocols
- the Hippocampus and Neuromodulation data

The goal is one family = one circuit column, one protocol, one tstop.

## Conversion

`scripts/sonata_h5.py` is a strict pure-stdlib HDF5 reader, adapted from the
accepted DANDI recipes. A report is accepted only if all of the following hold:

- superblock v0, with symbol-table groups
- exactly `spikes/S1nonbarrel_neurons/{timestamps,node_ids}`
- the `sorting` enum is `by_time`
- `units` = `ms`
- timestamps are F64LE and node_ids are U64LE, with equal lengths
- contiguous layout, no filter pipeline

Any other report is rejected and counted by kind in `ingest_stats.json`.
Build fails if more than 5% of the files are rejected.

The exact stored bytes of `timestamps` are written unchanged to
`samples/<id>/sscx_hex0_sim_spike_times_ms_f64/<uuid>_<i>.bin`. There is no
rescale to seconds and no re-lattice. `node_ids` are dropped (they are IDs).

These are skipped and counted:

- zero-spike or constant reports
- exact duplicate arrays (by SHA-256): 12 dropped
- near-duplicates: a report whose first ⌊0.25·n⌋+1 values equal the start of
  an earlier kept report: 3 dropped (they shared 48%, 85% and 99% of their
  values as a prefix with a kept run)

These are fatal:

- NaN or Inf
- values outside [0, 6500]
- a decrease
- values more than 1e-3 step off the 0.025 ms lattice

## Realized output (build 2026-12-21)

- 330 reports decoded, 0 rejected (none chunked or filtered), 0 empty or constant
- 12 exact duplicates and 3 near-duplicates dropped, leaving **315 samples**
- 20,654,087 values, 165,232,696 bytes
- per sample: min 11,333, median 61,297, max 209,454 values
- max lattice deviation 2.4e-6 step; 134 values in total are float32-exact;
  3,513,906 equal adjacent pairs (several neurons spiking in one step)

## Similarity check (2026-12-21)

`tools/autocollect/strict_v2.py gate` verdict: OK, no clone.

- best depth-3 OpenZL ratio 13.66 (top op `zl.delta_int`); production gap −8.8%
- nearest family by features: hprc_bionano label positions (fdist 0.259, d_bf 1.79)
- dandi_000021 Allen Neuropixels spike times: fdist 0.583, d_bf 1.39, best_bf 3.41 vs 13.66

## Known caveats

- **Shared prefix.** Every run uses random_seed 1, so the spontaneous spikes
  before the stimulus starts at 250 ms are identical across simulations. After
  the near-duplicate drop, each kept sample's longest prefix shared with any other
  kept sample is 408–1,073 values (median 580), at most 4.8% of a sample.
  Beyond the prefix, the most similar pairs by 10 ms rate profile (correlation
  ≈0.91, same connectome and target rate) share ≤39% of their spike times as a
  multiset, close to random pairs (median 28%, max 41%), because spikes fall
  on a common 0.025 ms grid.
- **Index fields.** Index min/max are the first and last stored float64 values.
  Equal adjacent values (several neurons spiking in one step) are kept and
  counted.

## Scripts

- `download.sh`: checks the license, checks the live listing against
  `files.tsv`, then fetches the files with resumable curl, checking size, MD5
  and the HDF5 signature or the config protocol.
- `build.sh`: runs the synthetic self-test, then `scripts/sonata_spikes.py build`.
- `verify.sh`: runs the self-test, then `scripts/verify_spikes.py`, which
  re-derives the sample set with its own policy code and byte-compares
  everything.
