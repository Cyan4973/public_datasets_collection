# Alibaba Cloud Elastic Block Service 2020 Production I/O Traces (1000 Ultra-Disk Virtual Disks, Beijing): Per-Request Byte Offsets, Native UInt64

- Candidate id: `alibaba_ebs2020_block_io_offsets_u64`
- Width: uint64
- Quantity: Byte offset on the virtual disk of each read/write request (io_traces.csv column 'offset', documented uint64 bytes). Values are multiples of 4096 up to device capacity (~4e10 to 5e12), so they really use 5-6 bytes. One series: offsets in arrival order, split per virtual disk.
- Source: https://github.com/alibaba/block-traces
- Resources: https://cache-datasets.s3.amazonaws.com/cache_dataset_txt/2020_alibabaBlock/alibabaBlock2020.csv.zst, https://raw.githubusercontent.com/alibaba/block-traces/master/README.md, https://raw.githubusercontent.com/cacheMon/cache_dataset/main/README.md
- License: CC-BY-4.0
- License evidence: https://raw.githubusercontent.com/alibaba/block-traces/master/README.md
- License quote: ## License The trace data and document are licensed under [CC-4.0](https://creativecommons.org/licenses/by/4.0/). (Mirror cacheMon/cache_dataset README: 'This work is licensed under the Creative Commons Attribution 4.0 International Public License (CC BY 4.0)'.)
- Natural record: One virtual disk's (device_id 0-999) sequence of request offsets within a pinned leading time window of the time-sorted January 2020 trace.
- Estimated samples: 700
- Estimated primary values: 28,000,000
- Estimated download bytes: 210,000,000
- Estimated primary bytes: 224,000,000
- Decode path: download.sh range-GETs a fixed prefix (e.g. bytes 0-209715199) of the single 150.4 GB zstd CSV from the public S3 mirror with curl -C - and stall limits. build.sh streams it through `zstd -dc` (zstd CLI at /usr/bin/zstd), tolerating the truncated final frame, and stops at the last complete line. It parses device_id,opcode,offset,length,timestamp with csv/str.split and groups offsets by device_id into little-endian u64 via struct/array('Q'). Devices with fewer than 1000 requests in the window are dropped. Probe: 4 MB compressed gave 560,448 rows (about 61 s of trace) and 798 active devices with a median of 136 rows per minute, so a 200 MB prefix covers about 50 min and gives a median of about 7k offsets per device.
- Novelty kind: new_quantity
- Measurement type: block_io_request_offsets
- Instrument line: alibaba_ebs_ultra_disk_trace
- Archive collection: cachemon_cache_datasets_s3
- Novelty evidence: novelty.py --url on the S3 object: no URL match; terms 'block trace', 'io offset': no recipe, registry, ledger or downstream hits ('alibaba' only matches an unrelated VAE-latent recipe). --type block_io_trace and --archive cache-datasets: 0 and 0. No storage or block-I/O family exists in datasets/ or the vocabulary. The nearest types are traffic_counts and vm_telemetry, which hold utilisation and counts, not device addresses.
- Homogeneity: Single quantity (request byte offset), single unit (bytes), single production cluster (Alibaba EBS ultra disks, Beijing), one collection process. Every value seen is 4096-aligned. Per-device magnitude is bounded by that disk's capacity (device_size.csv is in the same tarball upstream, but not in the mirror's txt). Reads and writes are kept together in arrival order. The builder could split R and W if the judge prefers, but they share one address space.
- Risks: (1) The judge may read disk offsets as addresses or IDs rather than magnitudes. Counter-argument: byte position on a linear device, with real ordering and locality (sequential runs, strides), like a coordinate. (2) Upstream download at alibaba is survey-gated. We use the CC BY 4.0 cacheMon public mirror, which relays the original CC BY 4.0 data. (3) Prefix-of-zstd-stream download: build must handle the truncated last frame and line. It must also pin the prefix length plus a checksum of the decoded first N lines, not the whole object. (4) A time-window subset: claimed scope must say 'first ~50 minutes of 2020-01-01 UTC+8'. (5) May sit close to another address-like u64 family in zlsim if one gets accepted first (e.g. the Google memtrace candidate in this batch); the 4096-alignment pattern is distinct.
- Probe evidence: curl -r 0-0 on the .zst object returned 206, 1 byte. S3 ListObjectsV2 shows the single key cache_dataset_txt/2020_alibabaBlock/alibabaBlock2020.csv.zst, Size 150421221737. A 4 MB range decompressed with zstd -dc to 560,448 lines like '0,R,126703661056,4096,1577808000000046', time-sorted. 100% of the offsets for the busiest device were multiples of 4096, max 40,803,299,328.

Proposed by the autocollect scout on 2026-11-30 (transcript `.data/pipeline/logs/scout_64bit/scout.20261130_064217_105210.jsonl`).
