# Google Workload Traces v2 data-access virtual-address uint64 development

## Outcome

Accepted `google_workload_traces_v2_data_addresses_u64`: one primary series, `bravo_a_thread_data_access_vaddr_u64`.

Each sample is the program-order stream of data load and store virtual addresses from one thread of Google's published warehouse-scale workload trace `bravo.a`, captured with DynamoRIO drmemtrace.

It is the corpus's first CPU memory-reference address trace. The nearest local material is the Alibaba EBS block-I/O byte-offset family, accepted the same day. That family is a different address space and instrument, and it is 0.138 away in zlsim feature distance. The novelty label is therefore `new_source`, not `new_modality`.

## Source and rights

- Bucket: `gs://external-traces-v2`, read anonymously over `https://storage.googleapis.com/external-traces-v2/`. The layout dates from 2025-04-05, per the CHANGELOG April 4, 2025 entry.
- Workload `bravo.a`: 1,680 `<uuid>.<tid>.memtrace.zip` thread traces, uuid `13435184852517132636`.
- Pinned documents:

| File | Size | MD5 |
|---|---|---|
| `LICENSE.txt` | 1,477 B | `ed95029407f28130a515dc4cf5cc9d28` |
| `README.txt` | 9,506 B | `f526b1848dd6e45ee6e986d749540077` |
| `CHANGELOG.txt` | 571 B | `112ce42e003f9f552e5c989b85449cdd` |

- License: BSD-3-Clause, "Copyright (c) 2025 Google LLC".
  - The file sits at the root of the data bucket.
  - The bucket README lists it in the directory structure next to the `workload_name/trace/` objects, so it is the license attached to the traces.
  - The DynamoRIO project page states no other terms.
  - The recipe README reproduces the attribution and non-endorsement conditions.
- README: "Google is sharing instruction and memory address traces ... While memory accesses are left unchanged compared to the original trace, instructions follow the DR_ISA_REGDEPS synthetic ISA."
- No personal data and no credentials.

## Shape and conversion

- Natural record: one thread zip, whose `chunk.NNNN` members are inflated in numeric order.
- Records are packed `trace_entry_t` `'<HHQ'` (type, size, addr), 12 bytes each.
- Kept: `addr` where type is 0 (READ) or 1 (WRITE), copied unchanged to a little-endian uint64 array.
- Dropped:
  - instruction PCs (10–17, 48, 49)
  - DR_ISA_REGDEPS encodings (47)
  - markers (28)
  - prefetch and flush records
  - header, thread, pid and footer records
- Selection (bounded subset of an 88.6 GB workload): compressed size in [4,000,000, 8,000,000) bytes gives 106 threads. Sort them by tid and take index floor(j*106/60) for j = 0..59.
  - `sources.tsv` pins each name, size and GCS MD5.
  - `discover.sh` re-derives the list from the live listing.
- `download.sh` validates, for every zip:
  - MD5 and size
  - member CRCs
  - contiguous chunk numbering and 12-byte multiples
  - HEADER first, THREAD tid equal to the filename tid, FOOTER last

## Accepted output

| Measure | Value |
|---|---|
| Primary samples | 60 |
| Primary values | 50,564,170 |
| Primary bytes | 404,513,360 (from 352,080,468 compressed download bytes) |
| Sample size | 407,564 to 2,687,897 values (3,260,512 to 21,503,176 bytes) |
| Median sample | 751,350.5 values |
| Read share | 0.6761 |
| Zero addresses | 0 |
| Addresses at or above 2^47 | 0 |
| Address range | 0x3023d000000 to 0x7ffd3cbf41b8 |
| zlsim | OK; own ratio 38.39; nearest family `binance_usdm_futures_aggtrades_btc_eth_2024_w01:price` at 0.109 (loss 0.61); no compression-equivalent neighbour |

## Judge checks

- `gate.py staging/google_workload_traces_v2_data_addresses_u64`: PASS, no warnings.
- `verify.sh`, run by me: exit 0, 60/60 samples matched byte for byte by the independent ZIP/zlib/memoryview decoder. The summary agrees with the build log (values=50,564,170, read_share=0.6761, above_47bit=0).
- `discover.sh` with `DATA_DIR` under /tmp: the live listing (1,680 threads, 106 in band) reproduces `sources.tsv` exactly.
- Raw record inspection of tid 238091:
  - HEADER carries version 6, and THREAD addr 0x3a20b equals tid 238091.
  - The type histogram matches the DynamoRIO `trace_type_t` enum.
  - READ/WRITE size fields are only 1, 2, 4, 8, 16 or 32, which confirms record alignment.
  - Instruction PCs are at 0x5654d7ac…, with nearby data addresses at 0x5654df56….
- Byte statistics across 9 samples:

| Statistic | Range |
|---|---|
| Distinct fraction | 0.087–0.138 |
| Region 0x7f | 55–58% |
| Region 0x53 | 34–36% |
| Region 0x56 | 5–8% |
| Region 0x4e | 1–4% |
| 8-byte aligned | 85–89% |
| \|delta\| ≤ 64 | 32–49% |
| Cross-thread distinct-set Jaccard | ≤ 0.032 |

- Degeneracy scan over all 60 samples: the share of exactly-periodic (p ≤ 16) 256-value blocks is median 12% and maximum 30% (worker-thread polling loops). The maximum single-value share is 0.154, below the 0.8 fill threshold.
- Novelty:
  - `novelty.py` URL and term searches hit only this staging recipe.
  - Type, instrument and archive keys each returned 0.
  - I recomputed zlsim feature distance against all 801 64-bit library entries. The Alibaba EBS block-offset family (in the library since 07:40, before this gate's peer lookup) is at 0.138, rank 16, far from the 0.05 threshold.
- Rights: I read the pinned LICENSE.txt and README.txt myself, fetched the DynamoRIO page (no conflicting terms), and checked that no script contains credentials.
