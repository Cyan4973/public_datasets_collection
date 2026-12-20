# ORFEO HPC per-interface 1 Hz cumulative received-bytes counter (uint64) development

## Outcome

Accepted `orfeo_hpc_net_interface_cumulative_bytes_recv_u64`.

- **What it is:** raw Linux network-interface `bytes_recv` counters from the ORFEO production HPC datacenter (AREA Science Park / University of Trieste). The collector polls them at 1 Hz on every node and interface.
- **One sample:** the native cumulative counter of one active (host, interface) pair over one UTC day, stored as little-endian `uint64`.
- **Novelty:** this is a new source at 64 bits. It is not a new modality: cumulative counters (`backblaze_drivestats_seagate_smart_lba_counters_u64`) and windowed traffic byte totals (`cesnet_ts24_institution_traffic_bytes_u64`, Tor extrainfo byte histories) already exist locally. No local, registry, ledger or downstream entry references this record.

## Source and rights

- **Original record:** *HPC infrastructure measures dataset - net table [8/13]*, Pasianotto, Cozzini, Tosato (Zenodo, 2026), DOI 10.5281/zenodo.19455362. The 13-part index is 10.5281/zenodo.19468082.
- **License:** CC BY 4.0. The DataCite `rightsList` gives rightsIdentifier `cc-by-4.0` (SPDX), and `download.sh` re-checks it.
- **Access:** zenodo.org returns HTTP 403 to the collection network. The files therefore come from the Hugging Face mirror `Zenodo-ML/HPC-Infrastructure-Measures-Net-Table` at pinned revision `aad9f91b60ad1e267f6c38f8a62bf1daf51b1fe3`.
  - The mirror README is hash-pinned (sha256 `8e14d584…`, 5,318 B). It states `license: cc-by-4.0`, keeps the authors and the DOI, and lists the pinned files.
  - The Parquet key-value metadata carries the operators' QuestDB export schema.
- **Pinned day files** (each pinned by LFS SHA-256 and size):

  | Day | Bytes | SHA-256 |
  |---|---|---|
  | 2026-03-04 | 169,938,718 | `70dd5f20…` |
  | 2026-03-14 | 167,507,541 | `ea36d970…` |
  | 2026-03-24 | 169,350,191 | `43cfc770…` |

- **Personal data:** none. Hostnames are infrastructure node names, and there are no packet contents or addresses.

## Shape and conversion

- **Decoder:** a pure-stdlib Parquet reader (`scripts/orfeopq.py`). It handles the Thrift compact footer, ZSTD via `compression.zstd`, data pages v1/v2, and PLAIN, PLAIN_DICTIONARY and RLE_DICTIONARY encodings for INT64 and BYTE_ARRAY.
- **Checks on the decoder:**
  - it is self-tested on a synthetic Parquet file in both build and verify;
  - build checks the decoded min/max against the writer's footer statistics for every row group.
- **Columns read:** `timestamp`, `host`, `interface` and `bytes_recv`.
- **Ordering:** rows are de-interleaved by (host, interface) and stable-sorted by timestamp. The files were already in order, so zero resorts happened.
- **Values:** copied exactly from the INT64 column. There is no differencing, resampling, gap filling or dedup.
- **Selection rules** (identical in build and verify):
  - interface-name guard;
  - at least 1,000 rows that day;
  - the counter changes in at least 10% of polls.
- **Effect of the selection:** the same 31 near-idle DGX InfiniBand ports are dropped each day. Their changed fraction is at most 0.032. They are listed in `ingest_stats.json`.
- **Source anomalies, kept and counted per sample in the index:**
  - 2026-03-04: 140 duplicate timestamps and 2,206 gaps over 1.5 s;
  - 2026-03-24: 65 single counter resets, each with a 9.5–37 minute collection gap on compute nodes (a coordinated reboot).
- **Timestamps** are summarised in the index rather than emitted as a series.
- **Columns left out:** `bytes_sent` is a symmetric sibling and `packets_*` are correlated siblings.

## Accepted output

- **Day files decoded:** 3, with 12,827,081 / 12,960,000 / 12,888,672 rows and 150 keys each.
- **Keys kept per day:** 119 (60 `bond0` and 59 `ibp*`), from 61 hosts.
- **Size:**
  - Primary samples: 357
  - Primary values: 30,704,807
  - Primary bytes: 245,638,456
- **Sample length:** minimum 82,445, median 85,987, maximum 86,400 values.
- **Value range:** 0 to 532,566,475,124,931 (49 bits).
  - 344 of 357 samples reach at least 2^32.
  - 287 samples stay above 2^32 throughout.
- **Aggregate SHA-256** (over the per-sample sha256 digests in index order): `9d175437907e323cbcb3c8cb9f6559c282e018a8e6d7c74c4a218fc88a3b71cc`
- **Strict v2:** verdict OK.
  - best_bf 33.63, top op `zl.sparse_num`, production gap −3.93%.
  - Nearest family: `nist_belltest_2015_timetagger_find_sync_timetags_u64` (fdist 0.365, d_bf 1.42, c_top3 1.50).
  - No redundant series, sibling clones, fill warnings or interleave warnings.

## Judge checks

- **Mechanics:** `gate.py` PASS, no warnings.
- **Reproducibility:**
  - I ran `verify.sh` myself: verify_ok, byte-exact re-derivation of all 357 samples, 41.6 s.
  - `build.sh` uses only local files; the scripts contain no network, subprocess or urllib calls.
- **Bytes:** I decoded 12 samples with `struct`.
  - Within each sample the deltas are non-negative except the 65 resets. All 65 coincide with 570–2,236 s gaps on 2026-03-24, which confirms that rows are grouped correctly.
  - Increments are bursty: 105-byte IPoIB quanta, about 1 KB/s on idle bond0, up to about 1 GB/s on storage IB.
  - No identical delta prefixes. IB ports share up to about 58% of their nonzero deltas because of the common 105-byte background; these are not duplicates.
  - Mode share is 0.0001.
- **Rights:** I read the local DataCite JSON (cc-by-4.0, net-table title, matching DOI) and the pinned HF README.
  - zenodo.org returned 403 to my metadata probe, so the files could not be checksum-compared with Zenodo.
  - The QuestDB export metadata matches an operator-origin file.
- **Novelty:** `novelty.py --url` for the DOI, the HF repository and the Zenodo record, with terms ORFEO, areasciencepark, Pasianotto, bytes_recv and net_io_counters, matched only this staging recipe.
  - The tool crashes on a malformed URL in another recipe, so I ran it through a /tmp wrapper that tolerates bad URLs.
  - `--type traffic_counts` lists CESNET and Tor among 6 same-type families. Same instrument line and same archive returned none.
  - No downstream NIC counter family exists.
- **Homogeneity:** one quantity, unit, collector and cadence. The throughput spread inside the IB group (median delta about 10^2 to 10^7) matches the spread across interface types, so splitting by type would not make the family more homogeneous.
- **Main caveat:** this is a dense cumulative curve, which the criteria call weak material. I accepted it because:
  - it is the instrument's native 1 Hz output, the same kind of counter that monitoring time-series databases store and compress;
  - its increments carry real entropy;
  - there is direct precedent in the accepted Backblaze cumulative counters;
  - Strict v2 measures it as novel.
