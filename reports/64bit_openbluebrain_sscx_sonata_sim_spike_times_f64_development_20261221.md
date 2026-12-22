# Blue Brain SSCx CoreNEURON SONATA spike-time float64 development

## Outcome

Accepted `openbluebrain_sscx_sonata_sim_spike_times_f64` from the Blue Brain Open Data bucket `s3://openbluebrain`, SSCx campaign `ae0e75e96c` (`stage_2_1st_connected_iteration`).

This is the first simulator-output spike family in the corpus. The accepted neural-spike-time families are recorded single-unit times: `dandi_000021_allen_npx_unit_spike_times_f64` (seconds) and `ibl_bwm_pykilosort_spike_sample_index_u32`. This family is different material:
- one population-merged, globally time-sorted stream per simulation;
- in milliseconds, on the CoreNEURON 0.025 ms integration lattice;
- with deterministic accumulated float drift and frequent same-step ties.

Novelty is labelled `new_source`, not `new_modality`, because spike times already exist at 64-bit.

## Source and rights

- **Source:** AWS Open Data bucket `s3://openbluebrain` (anonymous HTTPS, managed by the Open Brain Institute).
- **Scope:** `Simulation_data/Simulation_Campaigns/Rat/SSCx/ae0e75e96c/`, 33 parameter-point UUIDs × 10 indices = 330 simulations.
- **Pinning:** every `spikes.h5` and `simulation_config.json` is pinned by key, size and single-part MD5 ETag in `files.tsv`. `download.sh` re-checks the live paginated listing against these pins.
- **Downloaded bytes:** 347,975,008 (spike reports) + 1,757,726 (configs).
- **License:** CC BY 4.0.
  - The AWS registry entry `bluebrain_opendata.yaml` states `License: CC-BY-4.0` for `ARN: arn:aws:s3:::openbluebrain`.
  - The bucket documentation README (github.com/BlueBrain/OpenData) ends "Copyright (c) 2024 Blue Brain Project/EPFL licensed under CC-BY 4.0". It describes simulation-campaign outputs as "Spike times and identities of neurons firing during the simulation".
  - `download.sh` re-fetches both and fails if either statement disappears.
- **Privacy:** in-silico output only, no personal data.

## Shape and conversion

Each natural record is one simulation run's SONATA spike report. The primary sample is the complete `/spikes/S1nonbarrel_neurons/timestamps` dataset, which is:
- H5T_IEEE_F64LE;
- units `ms`;
- sorting `by_time`;
- contiguous and unfiltered.

The bytes are copied unchanged. There is no rescale and no re-lattice. `node_ids` (cell indices) are read only for the length check and dropped.

The reader is strict pure-stdlib HDF5 (superblock v0, v1 object headers, symbol-table groups). It fails closed on all of the following; 0 of 330 files were rejected:
- chunked or filtered layouts;
- an extra population;
- sorting other than by_time;
- units other than ms;
- a dtype or length mismatch.

Fatal value policy: NaN or Inf, values outside [0, 6500] ms, any decrease, or any value more than 1e-3 step off the lattice.

Protocol, identical for all runs:
- hex0 column of the SSCx HexO1 microcircuit;
- recurrent connections off from 0.025 ms until 1000 ms;
- layer-wise Ornstein–Uhlenbeck conductance injection from 250 ms;
- tstop 6500 ms, dt 0.025 ms, CoreNEURON, random_seed 1.

What varies:
- the connectome: `O1_data` or `ConnRewireOrder1–5Hex0EE`;
- 10 target fractions (0.1–1.0) of in-vivo firing rates, with calibrated OU levels per layer.

Campaign `7a094778ea` was excluded: it is a different circuit build that stays unconnected, with tstop 1000 ms.

Dropped:
- 12 byte-identical reports (SHA-256). Their configs have identical stimulus parameters and differ only in `desired_unconnected_fr_*` bookkeeping.
- 3 prefix near-duplicates, whose first ⌊0.25·n⌋+1 values equal an earlier kept report. These pairs shared 48–99% of their values as a prefix.

## Accepted output

- Simulations decoded: 330 (0 rejected, 0 empty, 0 constant)
- Dropped: 12 exact duplicates, 3 near-duplicates
- Primary samples: 315
- Primary values: 20,654,087
- Primary bytes: 165,232,696
- Values per sample: minimum 11,333, median 61,297, maximum 209,454
- Coverage:
  - per connectome: O1_data 49, Order1 49, Order2 76, Order3 49, Order4 47, Order5 45
  - per rate level: 26–33
- Equal adjacent pairs: 3,513,906; float32-exact values: 134; max lattice deviation: 2.38e-6 step
- Max shared prefix between kept samples: 4.80% (408–1,073 values, median 580)
- Aggregate SHA-256 of the samples concatenated in index order: `ec1dd305a5820ca1ad92ac1177289a044ce0097838474d9c5eadcc57b659df4e`
- Strict v2 verdict: OK
  - best depth-3 OpenZL ratio 13.66 (`zl.delta_int`), production gap −8.8%;
  - nearest family by features: `hprc_bionano_saphyr_dle1_cmap_label_position_f64` (fdist 0.259, d_bf 1.79);
  - no redundant-series, sibling, fill or interleave flags.

## Judge checks

- **Gate:** `python3 tools/autocollect/gate.py staging/openbluebrain_sscx_sonata_sim_spike_times_f64` passed with no warnings.
- **Verify:** I ran `bash staging/.../verify.sh` myself and it printed VERIFY OK: 315 samples, 20,654,087 values, 165,232,696 bytes, max shared-prefix fraction 0.0480.
- **Local-only build:** `build.sh` reads only local pinned files. The scripts contain no credentials; the only token is the S3 continuation-token.
- **Bytes (struct):**
  - Each of 8 inspected samples is a verbatim slice at offset 3248 of its pinned `spikes.h5`.
  - Values are non-decreasing, within 46.575–6499.97 ms, and within 5.9e-8 ms of k·0.025.
  - Drift is a deterministic function of the step: 1.04M values over 241k distinct steps, with no step carrying two different float64 values.
  - All 256 low-byte values occur, so f64 is the honest native width, not a widening.
  - Every sample shares the same 408 pre-stimulus spikes (seed 1), about 0.6% of the bytes.
- **Near-clone audit:** I computed the spike-multiset overlap after 250 ms for all 49,455 kept pairs. The median overlap (relative to the smaller set) is 0.276 and the maximum is 0.453.
  - 22 pairs share more than 50% of their spikes in 1000–2000 ms. All are at low rate levels and differ in a single layer's OU input; for example 478bf05a/1 vs 538f567e/1 differ only in L4I mean 1.502 vs 1.401.
  - These pairs fall back to 12–22% overlap after 4000 ms, similar to unrelated pairs.
  - I judged this the natural spread of a common-seed calibration sweep, not duplication.
- **Rights:** the registry YAML (`License: CC-BY-4.0`, ARN `arn:aws:s3:::openbluebrain`) and the README CC BY 4.0 statement are present both in the downloaded copies and in a live fetch.
- **Novelty:** `novelty.py --terms` matched only this recipe; `--type`, `--instrument` and `--archive` returned 0. `novelty.py --url` crashed ("Invalid IPv6 URL", a tool issue), so I grepped `datasets/`, `attempts/dataset_status.tsv` and `pipeline/candidates.tsv` for the host by hand: no hits.
