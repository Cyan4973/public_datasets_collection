# Westermo test-system host memory gauges uint64 development

## Outcome

Accepted `westermo_testsys_node_mem_available_cache_bytes_u64` from the Westermo test system performance data set (P E Strandberg and Y Marklund, Westermo Network Technologies AB, 2023).

The family has two Linux kernel memory-accounting gauges, read from `/proc/meminfo` by Prometheus node_exporter every 30 s for about 30 days on each of the 19 Ubuntu servers that drive Westermo's nightly hardware-in-the-loop tests:

| series | source column | meaning |
|---|---|---|
| `mem_available_bytes_u64` | `sys-mem-available` | MemAvailable, bytes |
| `mem_cache_bytes_u64` | `sys-mem-cache` | Cached (page cache), bytes |

No local or downstream family at any width carries host memory gauges in bytes. The nearest are VM CPU utilization percentages, per-instruction cluster ratios and cumulative SMART LBA counters, so the novelty kind is `new_quantity`. Strict v2 measured STRONG: the nearest families are at fdist 0.454 and 0.754, with no clone, sibling, fill or interleave flags.

## Source and rights

- Source: GitHub `westermo/test-system-performance-dataset`, pinned to commit `47e0ccdc10c30e86327d6eb828ed48d164469fd4` (2023-11-24) on raw.githubusercontent.com.
- Files: 19 per-server CSVs (`data/system-1.csv` .. `system-19.csv`), 379,186,945 bytes in total, plus `LICENSE` and `README.md`. All 21 files are pinned by size, git blob SHA-1 and SHA-256 in `resources.tsv`.
- License: CC BY 4.0. README section 9 says: "This data set is licensed with the Creative Commons Attribution 4.0 International." `LICENSE` contains the full "Attribution 4.0 International" legal code. Attribution: P E Strandberg and Y Marklund (2023), The Westermo test system performance data set.
- Safety: servers are anonymized as system-1..19 and timestamps count seconds from the start of collection. The README states that the release was approved by Westermo's information-security staff. There is no personal data.

## Shape and conversion

Each natural record is one server CSV, with about 86k rows at 30 s covering 0 to 2,592,000 s. A sample is that server's full column for one series, in timestamp order. Columns are located by header name. Two exact headers are accepted: 24 columns, or 23 without `sys-thermal` (systems 8, 11 and 17).

Cells must be pure decimal digits and are copied exactly into little-endian uint64. There is no float parsing, scaling, differencing, resampling or filling. These conditions stop the build:

- a value off the 4096-byte lattice
- a value above the row's `sys-mem-total`
- a decreasing timestamp
- a `sys-mem-total` change that is not a step of at most 1 MiB right after a timestamp gap

Observed: system-11 changes by +4096 and system-14 by -4096, each after a gap of about 600 s near t ≈ 2.28e6 s, which looks like a reboot. Both are recorded in the index. The 13 timestamp gaps are kept and counted. Rows with `server-up` ≤ 0 would be dropped under the README's rule, but none exist: `server-up` is 2 almost everywhere and 1 on every row of system-14. Free, buffered, swap and the constant columns are excluded on purpose.

## Accepted output

- Servers: 19 of 19 (the full release)
- Primary samples: 38 (19 per series)
- Primary values: 3,281,714 (1,640,857 per series)
- Primary bytes: 26,253,712 (13,126,856 per series)
- Sample size: 85,749 to 86,401 values, median 86,401
- Value range: 4.59e8 to 3.26e10 bytes
  - MemAvailable is above 2^32 on all 19 hosts, and on 17 of them for the whole month.
  - Cache exceeds 2^32 on 18 hosts.
- Zero-delta share: MemAvailable 0.1-6.5%, cache 34.5-95.5% (system-6 is the 95.5% case, with 2,447 distinct values)
- Aggregate SHA-256 of the sample bytes in index order: `e41ee9fb58c68cc13acffd65529e8351176b3f1278b8b2bd1ad97c54f3acb05f`

## Judge checks

- `gate.py`: PASS, no warnings. `verify.sh`, run by the judge: PASS. It re-checks all pins, runs the selftest, and re-derives all 38 samples byte-for-byte with an independent csv-module parser; it also compares the index, ingest stats and manifest counts. `build.sh` has no network access.
- Bytes, decoded with `struct` across all 38 samples:
  - zero values off the page lattice, and every value at or below MemTotal
  - MemTotal values are realistic (6,230,548,480, 8,095,801,344, 16,662,700,032 and 33,647,538,176 bytes), so the "obfuscation" did not rescale the memory values
  - 33-35 significant bits, so uint64 is the honest width
- Duplicates:
  - same-spec host pairs (5/10, 15/16/19, 3/4) share no MemAvailable 8-grams and at most 7 cache 8-grams
  - cache deltas of systems 2 and 13 correlate at 0.997, but that comes from one shared 10.6 GB cache drop on twin-spec hosts; only 6% of their nonzero deltas are equal
- Rights: I read the pinned README's section 9 and the head of `LICENSE` myself. There are no credentials in any script.
- Novelty:
  - `novelty.py --type/--instrument/--archive`: 0 matches each.
  - Term search found only this candidate.
  - The `github.com` URL query crashed inside novelty.py on another recipe's URL, which is a tool bug. The raw-host query found no matches.
  - Width listings at 8, 16, 32 and 64 bits show no host memory family.
- Weak points accepted: 19 samples per series is the whole population; the extraction ratio is 7% (26 MB from 380 MB of CSV), with no leaner source; the README does not say how the data were "obfuscated", but the lattice and MemTotal checks suggest the memory values were not changed.
