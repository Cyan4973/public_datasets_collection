# Twitter production cache traces: per-request key size (uint8)

Source: Twitter's open production traces of its in-memory cache clusters
(Twemcache/Pelikan, one week in March 2020, 54 clusters), released with
Yang, Yue and Rashmi, *A large scale analysis of hundreds of in-memory cache
clusters at Twitter*, OSDI 2020. Documentation, statistics and license are at
<https://github.com/twitter/cache-trace>. The traces are hosted at the CMU PDL
mirror <https://ftp.pdl.cmu.edu/pub/datasets/twemcacheWorkload/open_source/>.

License: CC BY 4.0. The upstream README says: "The data and trace
documentation are made available under the CC-BY license." Attribute Twitter
and cite the OSDI'20 paper.

## What is collected

Each trace row is
`timestamp,anonymized_key,key_size,value_size,client_id,operation,TTL`.
The recipe emits only `key_size`, the byte footprint of the requested
key. This published workload field, together with the value size, sets the
item's memory and slab sizing. `stat/2020Mar.md` reports its mean per cluster,
from 10 to 122 B. Memcached keys are at most 250 bytes, so uint8 is the native
width. One sample is one cluster's request stream, in trace (timestamp) order.

Value size (a u32 quantity), operation, client id and TTL are not emitted.

## Bounded scope

The full traces are 1.08 to 119.5 GB compressed each (2.8 TB in total), so
each sample is a deterministic, time-contiguous prefix of one cluster's
natural record: the first **12,582,912 bytes (12 MiB)** of `clusterN.sort.zst`,
the same for every cluster. Decoded, that is only the first 86 s to 94 min of
the week (median about 5 min across kept clusters), 0.81 to 3.19 million
requests per kept cluster. The trailing partial row is dropped. Samples
therefore do not cover diurnal or weekly variation.

## Exclusion rule (fixed before the build)

A cluster is excluded when its most frequent key size covers **more than 80%**
of the parsed prefix rows. Such streams are near-constant: many clusters use a
single fixed-length key template, for example 44-byte base64 hashes or 100% of
keys at 22 B in cluster10. The rule is applied mechanically to all 54
clusters, and `filtered/<id>/selection.tsv` records each cluster's statistics
and decision.

Realized result on the full 12 MiB prefixes (identical to the 256 KiB probe):
**31 kept, 23 excluded**. Excluded clusters: 3, 10, 12, 13, 22, 25, 30, 31,
32, 35, 36, 38, 39, 40, 41, 42, 43, 45, 46, 47, 48, 49, 51. Their modal shares
range from 0.848 (cluster25) to 1.000. Twelve of them (10, 12, 13, 35, 40,
41, 43, 46, 47, 48, 49, 51) have a single key size, mostly 44 B base64 hashes.
Kept clusters have modal shares from 0.053 (cluster27) to 0.697 (cluster44)
and 4 to 204 distinct key sizes. cluster5 has `N/A` statistics upstream, but
its prefix parses cleanly: 1,063,631 rows, 66 distinct sizes, modal share
0.387. It is kept under the same rule. No malformed rows were found in any
cluster, and timestamps never decrease within a prefix.

Realized output: 31 samples, 49,317,263 uint8 values (= bytes), median
1,517,545 values per sample.

## Parsing

- The truncated zstd frame is decoded incrementally with Python 3.14 stdlib
  `compression.zstd.ZstdDecompressor`. No end-of-frame is expected.
  Multi-frame files are handled.
- Rows are split from the right (`rsplit(',', 5)`), because a few anonymized
  keys contain commas (2 rows in the cluster25 probe). Upstream
  anonymization preserves key length, and the build checks
  `len(key) == key_size` on every row.
- Malformed rows are dropped and counted. More than 0.1% malformed rows in a
  cluster fails the build. A `key_size` outside 1..250 is fatal.
- `verify.sh` re-decodes with an independent left-split parser, re-applies the
  rule to all clusters, byte-compares every sample, checks the index,
  manifest counts and floors, and rejects constant streams.

## Pins

- `scripts/clusters.tsv` pins each full object's size and SHA-1. The size is
  checked against the range response's `Content-Range`. The SHA-1 is checked
  against the published `sha1sum` list, for provenance only.
- `scripts/prefix_sha256.tsv` pins each 12 MiB prefix's SHA-256. It is written
  from the first download, then enforced by `download.sh`, `build.sh` and
  `verify.sh`.

## Files

- `download.sh` fetches the metadata and license files, checks them, then
  fetches 54 range prefixes (679,477,248 bytes) and checks that they decode.
- `build.sh` runs `scripts/build_key_sizes.py`.
- `verify.sh` runs `scripts/verify_key_sizes.py`.
