# LLNL LAST Lassen per-job per-node InfiniBand traffic counters (uint64) development

## Outcome

Accepted `llnl_last_lassen_job_node_infiniband_traffic_u64`.

- **What it is:** IBM Cluster System Management (CSM) per-(job allocation, compute node) InfiniBand counter deltas from the LLNL Lassen supercomputer (IBM AC922, POWER9 + V100, Mellanox EDR), 2018-2020.
  - `ib_tx` is data transmitted by the node during the allocation; `ib_rx` is data received.
  - Both are in CSM counter units. CSM documents them as "data octets … (1/4 of a byte)", i.e. 4-octet InfiniBand port data words. No unit conversion is applied.
- **One sample:** every node row of every allocation that began in one calendar month, in published row order, for one series.
- **Novelty:** new source at 64 bits. It is not a new modality: windowed and cumulative traffic-byte families already exist locally (`cesnet_ts24_institution_traffic_bytes_u64`, `tor_collector_relay_extrainfo_byte_history_u64`, `orfeo_hpc_net_interface_cumulative_bytes_recv_u64`). Here each value is an independent per-job-node lifetime total, not a time series, and no local, registry, ledger or downstream entry references LLNL LAST.
- **Repair history:** one documentation-only repair cycle. The first round described the data as "zero-inflated", gave its range as "0 to ~1e13" with the largest physical value "~1.6e13", and said "roughly half" of values exceed 2^32. Those statements were corrected to the measured facts with no data change; sample sha256 values are unchanged.

## Source and rights

- **Repository:** https://github.com/LLNL/LAST/tree/main/Lassen-Supercomputer-Job-Dataset (LLNL Livermore Archive for System Telemetry).
- **Citation:** "Monitoring Large Scale Supercomputers: A Case Study with the Lassen Supercomputer", IEEE Cluster 2021, DOI:10.1109/Cluster48925.2021.00057.
- **Pinned LFS objects** (oid = sha256; `download.sh` cross-checks the pointer files on `main` and the downloaded bytes):

  | Table | Bytes | SHA-256 |
  |---|---|---|
  | `final_csm_allocation_node_history.csv` | 715,091,060 | `d521b564…eccc` |
  | `final_csm_allocation_history_hashed.csv` | 361,768,711 | `8d2429f0…c190` |

  `final_csm_step_history.csv` (2.0 GB) is not downloaded.
- **License:** CC BY 4.0. The dataset folder README's `### License` section reads "Creative Commons Attribution 4.0 International Public License / Release Number: LLNL-MI-861648", and `LICENSE.md` (the CC BY 4.0 legal code, 15,622 B) sits beside the CSV objects. `download.sh` re-checks both on every run.
- **Personal data:** none emitted. The README states that identifying information was stripped. Only `allocation_id` and `begin_time` are read from the allocation table, and only `allocation_id`, `ib_tx` and `ib_rx` from the node table. Hashed user and group IDs and node names are discarded.

## Shape and conversion

- **Month assignment:** `allocation_id` → `YYYY-MM` from `begin_time` (1,467,746 allocations, none invalid). All 6,800,926 node rows join to a month.
- **Values:** `int(text)` copied as stored, in published order (allocation_id ascending, which is chronological), written as raw little-endian uint64. There is no rescaling or resorting.
- **Missing-value policy** (identical in build and verify; counts are per series):

  | Case | Treatment | Count |
  |---|---|---|
  | Blank or `NA` | dropped | 127,264 |
  | Negative (CSM-documented "start reading" sentinel: end never written) | dropped | 25,941 |
  | ≥ 2^62 (int64 overflow artifacts, 1 row in 2018-10 and 79 in 2018-12) | dropped | 80 |

  Every invalid row is invalid in both tx and rx, so the two series have identical sample lengths.
- **Month retention:**
  - Stub rule (below 0.05 × the median of 222,552 rows): drops 2018-08, which has 10 node rows.
  - Degenerate 0/720 rule: never triggers. The highest share in a kept month is 0.21%.
- **Sample boundary:** single allocations are 1 to ~4,000 scalar rows, so a calendar month is the record boundary. This follows the accepted Eagle per-submit-month precedent (`nrel_oedi_eagle_hpc_job_wallclock_runtime_s_u32`).
- **Columns left out:** GPFS, energy, CPU and memory have different units and lattices (and GPFS is -1 in early rows).

## Accepted output

- **Samples:** 54 (27 months × 2 series, 2018-09 .. 2020-11).
- **Primary values:** 13,295,262 (6,647,631 per series).
- **Primary bytes:** 106,362,096 (53,181,048 per series).
- **Sample length:** minimum 59,746, median 223,833, maximum 608,182 values.
- **Value range:**
  - `ib_tx`: 0 .. 150,013,630,149,322 (48 bits); 40.1% of values exceed 2^32; 544 zeros (0.008%).
  - `ib_rx`: 0 .. 574,991,256,423,755 (50 bits); 41.9% of values exceed 2^32; 372 zeros (0.006%).
- **Strict v2:** OK.

  | Series | Best ratio | Nearest family | fdist | Gap |
  |---|---|---|---|---|
  | `ib_tx` | 2.281 (`zl.sparse_num`) | `tor_collector_relay_extrainfo_byte_history_u64` | 0.374 | -0.89% |
  | `ib_rx` | 2.165 | `tr_ood:galileo_inav_sqrt_a_sqrt_m_f64` | 0.133 | -2.72% |

  For `ib_rx`, the nearest family fails the clone test on compression (d_bf 0.386). There are no redundant series and no sibling clones.
- **Aggregate SHA-256** (over the per-sample sha256 digests in index order): `e9af52617ef3e8fc0ca171a268c26d866dcd467a0bf77c5bf1f77e5785021b56`

## Judge checks

- **Mechanics:** `gate.py` PASS with no warnings.
- **Reproducibility:** I ran `bash verify.sh` myself; exit 0 in 25 s.
  - Input sha256 values match the pins.
  - The independent re-derivation is byte-identical for all 54 samples.
  - Index fields, retention, drop counts and manifest totals all match.
  - `build.sh` reads only local files.
- **Bytes:** decoded all 54 samples with `struct` in `/tmp/autocollect/`.
  - Per-month range, log10 quantiles, mode share (at most 0.77%) and adjacent-equal share (at most 2.8%) are all plausible, and nothing is degenerate.
  - About 25% of values are multiples of 4 in every month, so there is no byte lattice and no ×4 unit switch over time.
  - Per row, tx equals rx for only 0.056% of values.
  - The builder's corrected figures for maxima, zero counts and shares, and shares above 2^32 all match the stored bytes.
- **Overflow rule:** a raw scan of the node CSV finds 160 values ≥ 2^62. All lie in [9.2229e18, 2^63-1], and no value falls in [1e15, 2^62). The gap justifies the 2^62 cutoff, although the source documents no such sentinel.
- **Rights:** I read the downloaded `README.md` (license section, release number, anonymization statement) and the head of `LICENSE.md`. No credentials appear in any script.
- **Novelty:**
  - `novelty.py --url github.com/LLNL/LAST`: no matches. The only term hit is ORFEO's 1 Hz cumulative counter, a different process.
  - The type, instrument and archive keys each return 0 matches.
- **Siblings:** tx and rx are kept as separate series. The gate's best ratios differ by 5.2% (`d_bf` 0.052, above the 0.05 clone threshold). The triangle inequality on the nearest-family distances puts tx-rx `fdist` at 0.24 or more (the previous judge measured 0.369), above the 0.15 threshold.
- **Stale text:** a grep of the recipe finds none of the false claims from the first round.
