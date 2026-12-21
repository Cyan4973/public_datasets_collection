# Google Thesios HDD I/O request file-offset uint32 development

## Outcome

Accepted `google_thesios_hdd_io_disk_time_ns_u32`, which emits a single primary series, `file_offset_u32`. Each value is the byte offset within the targeted local file of one I/O request, from Google's Thesios storage-server I/O traces (ASPLOS '24).

The dataset_id is historical. The recipe first also emitted `disk_time_ns_u32` (measured HDD read time in ns). In repair cycle 1 that series was dropped, because Strict v2 measured it as a full clone of the accepted `fermi_lat_weekly_photon_events_f32:lat_photon_phi_f32` (fdist 0.034, d_bf 1.1%). The manifest, README and processing notes all say this. The pipeline cannot rename a recipe, because gate.py requires the manifest id to match the directory name.

This family is distinct from:
- `alibaba_ebs2020_block_io_offsets_u64`: block-device LBA offsets at 64-bit, from a different publisher.
- `meta_cachelib_tectonic_block_io_size_u32`: request sizes, not positions.

## Source and rights

- Source: public GCS bucket `gs://thesios-io-traces` (https://github.com/google-research-datasets/thesios), read anonymously via `https://storage.googleapis.com/`. The storage class is NEARLINE and the bucket is not requester-pays.
- Selection, pinned in `scripts/shards.tsv`:
  - clusters `cluster1_16TB` and `cluster2_16TB` (same 16 TB HDD class; `cluster3_18TB`, a different disk model, is excluded)
  - every other day from 2024-01-15 to 2024-03-15 (31 days)
  - one shard per cluster-day, rotating through shard indices 00010/00030/00050/00070/00090 so the samples cover the diurnal cycle
- Pinning: each of the 62 objects is pinned by GCS generation (`x-goog-if-generation-match`), size and md5Hash. Total download is 1,908,272,966 bytes.
- License: CC BY 4.0.
  - The bucket `README.md` documents the trace CSVs and states: "This work is licensed under the Creative Commons Attribution 4.0 International License".
  - The bucket `LICENSE` object is the full "Attribution 4.0 International" legal text.
  - `download.sh` re-checks both, and also checks that `file_offset` is still listed under the README's *collected fields*.
- Citation: Phothilimthana et al., *Thesios: Synthesizing Accurate Counterfactual I/O Traces from I/O Samples*, ASPLOS '24, doi:10.1145/3620666.3651337.

## Shape and conversion

- **Natural record:** one whole upstream CSV shard (`{cluster}/{yyyymmdd}/data-000NN-of-00100`), a time-contiguous slice of about 14 minutes of one synthesized single-HDD day trace, with rows in `start_time` order. Nothing is byte-range-cut or concatenated.
- **Conversion:** `int(file_offset)` is written unchanged as raw little-endian uint32 for every row (reads and writes, cache hits and misses), in file order. Any value above 2^32-1 is fatal.
- **Not emitted:** the synthesized fields `simulated_disk_start_time` and `simulated_latency`, the size columns, and `disk_time`. The build still parses disk_time exactly, but only as an integrity cross-check: nonzero values must coincide with op_type=READ and cache_hit=0, and there were 0 mismatches.
- **Caveat:** Thesios composes each day trace from down-sampled real I/O samples across many disks. Each offset is a collected value, but the order of rows within a shard is the synthesized interleaving.

## Accepted output

| Item | Value |
| --- | --- |
| Series | `file_offset_u32` (primary, native_numeric, uint32 LE) |
| Samples | 62 (31 per cluster; 31 days) |
| Values | 7,620,453 |
| Bytes | 30,481,812 |
| Values per sample | min 77,424, median 117,786.5, max 177,222 |
| Range | 0 to 267,909,120 |

Distribution over all 62 samples:

| Measure | Share of values |
| --- | --- |
| Zero | 9.34% |
| Equal to the preceding value | 18.43% |
| Nonzero multiple of 1,050,624 B (1 MiB + 2 KiB) | 28.14% |
| 4 KiB-aligned, zeros included | 39.35% |
| Above 65535 | 89.79% |
| Above 2^24 | 0.52% |

- Distinct values per sample: 42,652 to 60,358 in cluster1, 7,030 to 39,247 in cluster2.
- Maximum mode share in any sample: 0.126.
- Strict v2 verdict: OK.
  - Nearest family: `local:bts_t100_segment_monthly_payload_lb_u32`, at fdist 0.26, d_bf 4.1% and c_top3 0.10.
  - Production gap: -3.68%; best_bf 2.94; top operation `zl.sparse_num`.
  - The redundant-series, sibling-clone, fill and interleave lists are all empty.

## Judge checks

- **Gate:** `gate.py staging/google_thesios_hdd_io_disk_time_ns_u32` passed with no warnings.
- **Verify:** I ran `verify.sh` myself and got VERIFY OK. All 62 samples were re-derived byte-identically by the independent parser (split on `,`, `struct '<I'`), and every index field matched.
- **Local-only build:** `build.sh` and the scripts it calls contain no network calls and read only the local pinned shards. No credentials appear in any script.
- **Bytes:** I unpacked all 62 samples with `struct` and recomputed every documented share. Each matches the manifest exactly.
  - Quantiles: p50 is about 3.1-3.7 MB and p99 about 8.2-8.3 MB. The top values follow a k×1,050,624 lattice (k=1..7) plus multiples of 1 MiB, consistent with chunked files of about 8 MB.
- **Source rows**, checked on two shards:
  - no fully duplicated rows, and start_time never decreases in any shard
  - consecutive equal offsets are mostly WRITE/WRITE pairs on the same file (a zero-size request then a data request, with distinct timestamps), so they are source structure
- **Near-duplicates:** cluster1 and cluster2 shards from the same day share 0 hashed filenames, and the 8-gram overlap of offset sequences between samples is below 0.1%.
- **Width:** honest. The native file offset does not fit u16, and u32 is the smallest standard width that holds every value. It is not a widened code; 89.8% of values use byte 2.
- **Rights:** I read the downloaded bucket README (CC BY 4.0 statement, `file_offset` under collected fields) and the head of the LICENSE object myself.
- **Novelty:**
  - `novelty.py --terms` (thesios, file offset, file_offset) found no matches outside this candidate.
  - `--url` crashes on an existing recipe URL ("Invalid IPv6 URL", a tool bug), so I grepped all manifests by hand: none references the thesios bucket or repository.
  - `--type/--instrument/--archive` returned 0/0/0.
  - The nearest vocabulary entries are `block_io_request_offsets` (alibaba, u64) and `memory_access_address_trace` (u64).
  - I labelled it `new_source`, not `new_modality`.
- **Homogeneity:** one collected column, one unit, one disk class. Both clusters share the same lattice and similar quantiles; they differ only in traffic mix.
- **Outstanding notes, not blocking:**
  - The historical dataset_id mentions disk_time even though the recipe emits file_offset only.
  - The 1.6% extraction ratio is tolerable because the output is raw per-request values and no leaner source exists.
