# ORFEO HPC per-interface 1 Hz cumulative received-bytes counters (uint64)

Raw Linux network-interface `bytes_recv` counters of the ORFEO production HPC
datacenter (AREA Science Park / University of Trieste). The collector polls
them once per second on every node and interface. One sample is the full UTC
day of one (host, interface) counter, stored as little-endian `uint64`.

## Source and license

- Original record: *HPC infrastructure measures dataset - net table [8/13]*,
  Pasianotto, Cozzini, Tosato, Zenodo 2026,
  [10.5281/zenodo.19455362](https://doi.org/10.5281/zenodo.19455362). The
  13-part index is [10.5281/zenodo.19468082](https://doi.org/10.5281/zenodo.19468082).
- License: **CC BY 4.0**. The DataCite `rightsList` of 10.5281/zenodo.19455362
  says "Creative Commons Attribution 4.0 International", with
  `rightsIdentifier` `cc-by-4.0`. `download.sh` fetches the DataCite record and
  re-checks this field.
- Access: zenodo.org answers HTTP 403 ("unusual traffic") to the collection
  network. The files therefore come from the Hugging Face mirror
  [Zenodo-ML/HPC-Infrastructure-Measures-Net-Table](https://huggingface.co/datasets/Zenodo-ML/HPC-Infrastructure-Measures-Net-Table)
  at the pinned revision `aad9f91b60ad1e267f6c38f8a62bf1daf51b1fe3`. Its card
  keeps the authors and the DOI, and states `license: cc-by-4.0`. Each file is
  pinned by its LFS SHA-256 and size (`resources.tsv`).
- Attribution: cite the authors and the DOI above.

## Scope

- Three whole UTC days out of the 27 published (2026-03-02 .. 2026-03-28):
  2026-03-04 (Wed), 2026-03-14 (Sat) and 2026-03-24 (Tue). They are spread
  over the month and include a weekend day, so the samples cover different
  workload states.
- The download is about 507 MB: three files of 167-170 MB.
- Each file is about 12.96 M rows: 150 host-interface keys x 86,400 polls,
  interleaved by timestamp. A probe of row group 0 of 2026-03-12 found the
  following keys:
  - 60 `bond0` Ethernet bonds, on Ceph storage, compute, GPU, DGX and
    Kubernetes nodes;
  - 90 `ibp*` InfiniBand/IPoIB ports.
  - There are no `lo`, docker, veth or bridge interfaces.
- Realized output: 119 active keys on each of the three days (61 hosts:
  60 `bond0` + 59 `ibp*` per day; the same 31 idle DGX IB ports excluded each
  day), so 357 samples, 30,704,807 uint64 values (median 85,987 per sample),
  245,638,456 bytes.
- Per-day source anomalies, kept as-is and counted in the index:
  - 2026-03-04: 12,827,081 rows; genoa005 `bond0`/`ibp33s0` have ~173 gaps
    (82,445 polls), and 140 duplicate timestamps across the day; 2,206 gaps
    over 1.5 s in total.
  - 2026-03-14: 12,960,000 rows, no gaps, duplicates or decreases.
  - 2026-03-24: 12,888,672 rows; 65 keys show exactly one counter decrease
    together with one 9-37 min collection gap, i.e. a coordinated node
    reboot/maintenance window where kernel counters restart near zero.
    These resets are genuine source behaviour and are not repaired.

## Selection rules (same in build and verify)

1. The interface name must match `^(bond[0-9]+|ib[a-z0-9]+|eth[0-9]+|en[a-z0-9]+)$`.
   This keeps physical, bond and IPoIB devices. It is a guard: the probed data
   has no virtual interfaces.
2. The key must have at least 1,000 rows that day.
3. The counter must change between consecutive polls in at least 10% of
   steps. This drops:
   - constant counters;
   - the near-idle DGX InfiniBand ports.

   Those DGX ports only tick by about 8.9 kB every ~1.5 h, from fabric
   management traffic. They are unchanged in about 98.5% of polls and almost
   identical across ports. In the probe, 31 of the 150 keys were excluded this
   way. Every other key changed in 40-100% of steps, except a few busy-but-gappy
   IB ports at about 42%.

`ingest_stats.json` lists the excluded keys with their reason.

## Conversion

- Pure-stdlib Parquet reader: `scripts/orfeopq.py`. It decodes:
  - the Thrift compact footer;
  - ZSTD pages, via Python 3.14 `compression.zstd`;
  - dictionary and data pages v1/v2;
  - PLAIN, PLAIN_DICTIONARY and RLE_DICTIONARY encodings for INT64 and
    BYTE_ARRAY, including the switch to PLAIN pages when a dictionary
    overflows (the real files mix 9-42 dictionary pages with PLAIN pages).
- `scripts/selftest_orfeopq.py` writes a synthetic Parquet file from scratch
  that covers all these paths, plus optional nulls and truncated bit-packed
  runs. It checks that decoding returns the exact values and that corrupted
  input is rejected. `build.sh` and `verify.sh` both run it.
- For each row group, the decoded min/max of `timestamp` and `bytes_recv` must
  equal the writer's footer statistics.
- Rows are grouped by (host, interface), then ordered by timestamp with a
  stable sort (file order on ties). The files are already timestamp-ordered,
  and resorts are counted.
- Values are copied exactly and packed as `<u8` (uint64). There is no
  differencing, resampling or gap filling.
- Policy:
  - Counter resets are kept and counted (`counter_decreases`).
  - Duplicate polls and gaps over 1.5 s are kept as they are and counted per
    sample in the index.
  - Nulls, negative values and timestamps outside the UTC day are fatal.
- Only `bytes_recv` is emitted:
  - `bytes_sent` is a symmetric sibling;
  - `packets_*` are correlated siblings;
  - timestamps carry no extra signal (1 Hz polls with ±40 ms jitter), so they
    are summarised in the index (first and last timestamp, gap count) rather
    than emitted as an auxiliary series.

## Layout

```
samples/orfeo_hpc_net_interface_cumulative_bytes_recv_u64/interface_bytes_recv_u64/<day>/<host>__<interface>.bin
index/orfeo_hpc_net_interface_cumulative_bytes_recv_u64/samples.jsonl
filtered/orfeo_hpc_net_interface_cumulative_bytes_recv_u64/ingest_stats.json
```

## Novelty and nearest families

- New source. No local recipe, registry row or pipeline row references this
  record.
- Nearest families in the local corpus:
  - `cesnet_ts24_institution_traffic_bytes_u64`: per-window byte totals,
    already differenced, 10-minute aggregation;
  - `tor_collector_relay_extrainfo_byte_history_u64`: per-interval byte
    histories;
  - `backblaze_drivestats_seagate_smart_lba_counters_u64`: daily cumulative
    SMART counters.
- This recipe is different: it is a native, undifferenced 1 Hz cumulative
  counter.
- Strict v2 gate on the full build (357 samples of ~86k values):
  - verdict `OK`, no clones; best_bf 33.6 (top op `zl.sparse_num`), production
    geomean 7.53, production gap −3.93%;
  - nearest families: `nist_belltest_2015_timetagger_find_sync_timetags_u64`
    (fdist 0.365), `google_clusterdata2011_task_events_time_us_u64` (0.378),
    `hf_edged_uslam_davis346_event_timestamps_u64` (0.416); all fail d_bf and
    c_top3 by wide margins;
  - CESNET is not among the ten nearest neighbours.
  - (An earlier probe on one row group of 2026-03-12, ~5,590 polls per key,
    gave best_bf 7.77. The full-day samples compress much better; the
    counters still change in a median 97.8% of polls (min 40.9%), so the
    gain comes from small per-poll increments on slowly varying high bytes,
    not from idle runs.)

## Caveats

- This is a dense cumulative curve. The information sits in its increments,
  which are bursty and range from 0 to about 1 GB/s. It is the instrument's
  native output, like the accepted Backblaze cumulative LBA counters.
- The Ethernet `bond0` and InfiniBand counters share one series:
  - Same quantity, unit, collector and cadence.
  - Their rates differ by orders of magnitude, but so do rates within each
    interface type.
- The same hosts appear on all three days. The samples are distinct days, not
  copies.
