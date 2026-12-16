# Twitter production cache traces: per-request key size uint8 development

## Outcome

Accepted `cmu_pdl_twemcache_2020_request_key_size_u8`. The series is the native per-request `key size` field of Twitter's open production in-memory cache traces: Twemcache/Pelikan, one week in March 2020, 54 clusters, released with Yang, Yue and Rashmi, OSDI 2020. There is one sample per cluster, taken from a pinned, bounded, time-contiguous prefix of that cluster's week-long trace.

This is the first in-memory key-value cache request trace in the local or downstream corpus at any width. The nearest systems families are `azure_functions_blob2020_blob_bytes_u32` (object access size, 32-bit), `alibaba_ebs2020_block_io_offsets_u64` and `google_workload_traces_v2_data_addresses_u64`. Each is another quantity at another width. It is labelled `new_source`.

## Source and rights

- Documentation, statistics and license: https://github.com/twitter/cache-trace (README.md, LICENSE, stat/2020Mar.md).
- Trace objects: https://ftp.pdl.cmu.edu/pub/datasets/twemcacheWorkload/open_source/cluster{1..54}.sort.zst. They are 1.08–119.5 GB each, about 2.8 TB in total. Each full object's size and published SHA-1 is pinned in `scripts/clusters.tsv`. The SHA-1 list (`sha1sum`, dated 2023-05-15) is checked on every download.
- License: CC BY 4.0. The upstream README says: "The data and trace documentation are made available under the CC-BY license", linking creativecommons.org/licenses/by/4.0. The repository LICENSE is the full "Attribution 4.0 International" text. The README names the CMU PDL path as the official download location. `download.sh` re-checks all three facts.
- Safety: keys are anonymized upstream, and neither keys nor client ids are emitted. No personal data.

## Shape and conversion

- Natural record: one cluster's one-week time-sorted CSV trace (`timestamp,anonymized key,key size,value size,client id,operation,TTL`).
- Bounded subset: one HTTP range GET of bytes 0–12,582,911 per cluster. Each response must be HTTP 206, carry the expected Content-Range against the pinned full size, start with the zstd magic, and match its SHA-256 pin in `scripts/prefix_sha256.tsv`.
- Decode: the truncated zstd stream is decoded incrementally with stdlib `compression.zstd`. The trailing partial row is dropped. Rows are parsed from the right, because a few anonymized keys contain commas.
- Per-row checks: integer fields, an alphabetic operation, and anonymized key length equal to `key_size`. `key_size` must be in 1..250. There were 0 malformed rows in all 54 clusters, and timestamps never decrease.
- Output: `int(key_size)` as one uint8 per request, in trace order. Twemcache's own item header stores key length as `uint8_t nkey`, so u8 is the native, machine-facing width.
- Exclusion rule, fixed before the build: drop a cluster when its modal key size covers more than 80% of rows. The rule excluded 23 clusters: 3, 10, 12, 13, 22, 25, 30, 31, 32, 35, 36, 38, 39, 40, 41, 42, 43, 45, 46, 47, 48, 49, 51.
  - 12 of them are single-valued, mostly 44 B hashes.
  - The rest have modal shares from 0.848 to 0.9999.
- Kept clusters have modal shares from 0.053 to 0.697 and 4 to 204 distinct sizes. cluster5 has `N/A` statistics upstream, but it parses cleanly and is kept.

## Accepted output

- Clusters examined: 54. Kept: 31. Excluded: 23.
- Primary samples: 31.
- Primary values (= bytes): 49,317,263.
- Minimum sample: 810,963 values (cluster37).
- Median sample: 1,517,545 values (cluster23).
- Maximum sample: 3,190,636 values (cluster2).
- Value range: 7–250, no zeros.
- Time covered per prefix: 86 s to 94 min of the week.
- Download: 679,545,691 bytes (54 × 12 MiB prefixes plus metadata).
- Aggregate decoded SHA-256 (samples concatenated in index order): `0b5e0fc12743c5d44d2a7a1f14a39135acf605c8856e76a04ae2762035787ee5`.
- Strict v2: OK.
  - best_bf 3.35, top op `zl.tokenize_numeric`, gap −0.28%.
  - Nearest family: `tr_ood:ena_fastq_phred_u8` (fdist 0.263, d_bf 0.169, c_top3 0.169).
  - No redundant, sibling, fill or interleave flags.

## Judge checks

- **Gate:** `gate.py` re-run: PASS, no warnings.
- **Verify:** `verify.sh` re-run: VERIFY OK in 66 s. It covers prefix pins, the independent left-split re-derivation, the exclusion rule re-applied to all 54 clusters, a byte-exact match on all 31 samples, and the index and manifest counts.
- **Raw rows:** the first cluster7 rows (`0,Kq/cccOCXYWOJmYmUYYcmc,22,...`, then key sizes 11, 10, 12) decode to exactly the sample's first bytes.
- **Upstream statistics:** per-cluster sample means match the upstream `stat/2020Mar.md` key-size column: c7 16.6/17, c8 23.0/23, c37 72.0/72, c26 116.7/122, c54 19.4/19. The larger gaps (c1 59.6/80, c28 55.7/45) come from minute-scale prefixes versus week-level statistics.
- **Per-sample statistics:** H0 1.0–5.7 bits, lag-1 conditional entropy ≈ H0 (near-iid draws from a cluster-specific marginal), zlib 1.39–6.52×. No duplicate or constant samples.
- **Proxy question:** `key_size` is a native, published trace field. It is tabulated upstream per cluster and stored by twemcache as `uint8_t nkey` to size items and pick slab classes. It is an operational byte footprint, not a recipe-derived text-length numericization.
- **Rights and safety:** license text read from the downloaded README and LICENSE. No credentials in any script. build.sh and verify.sh are local-only.
- **Novelty:** `novelty.py` URL, term, type, instrument and archive checks found no prior local, downstream, registry or ledger family.
- **Residual caveats, not blocking:**
  - Coverage is week-start minutes only, with no diurnal variation.
  - Streams are low-entropy and multimodal by nature.
  - The download-to-kept ratio is about 14:1, which is tolerated because the kept signal is large (49 MB) and no leaner source exists.
