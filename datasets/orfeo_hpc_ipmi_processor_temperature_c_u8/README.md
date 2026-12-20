# ORFEO HPC per-node BMC/IPMI CPU1 temperature at ~1 Hz (uint8, integer °C)

The CPU (processor 1) package temperature that each node's baseboard
management controller (BMC) reports over IPMI, in the ORFEO production HPC
datacenter (AREA Science Park / University of Trieste). The sensor is
`Processor_1_Temp`, unit `C`. The datacenter collector polls it about once per
second. One sample is one host's full UTC day of readings, stored as
little-endian `uint8` integer degrees Celsius.

## Source and license

- Original record: *HPC infrastructure measures dataset - ipmi_sensor table
  [6/13]*, Pasianotto, Cozzini, Tosato, Zenodo 2026,
  [10.5281/zenodo.19454147](https://doi.org/10.5281/zenodo.19454147). The
  13-part index is [10.5281/zenodo.19468082](https://doi.org/10.5281/zenodo.19468082).
- License: **CC BY 4.0**. The DataCite `rightsList` of 10.5281/zenodo.19454147
  says "Creative Commons Attribution 4.0 International", with
  `rightsIdentifier` `cc-by-4.0`. `download.sh` fetches the DataCite record and
  re-checks this field.
- Access: zenodo.org answers HTTP 403 to the collection network. The files
  therefore come from the Hugging Face mirror
  [Zenodo-ML/HPC-Infrastructure-Measures-IPMI-Sensor-Table](https://huggingface.co/datasets/Zenodo-ML/HPC-Infrastructure-Measures-IPMI-Sensor-Table)
  at the pinned revision `8a0d205bec09c992d48d345e81e1f143021fe015`. Each
  file is pinned by its LFS SHA-256 and size (`resources.tsv`).
- The mirror card's YAML header says `license: other`. Its body says
  "Original License: cc-by-4.0" and links the CC BY 4.0 legalcode. The grant
  comes from the Zenodo deposit (DataCite record), not from the mirror.
- Attribution: cite the authors and the DOI above.

## Scope

- Nine whole UTC days out of the 27 published (2026-03-02 .. 2026-03-28):
  every third day from 2026-03-02 to 2026-03-26. Together they cover all seven
  weekdays.
- The download is 965.6 MB: nine files of 100-111 MB. Only ~3% of rows are
  kept (one of ~223 sensor names).
- Realized output (build of 2026-12-20): 60 hosts on every day (23 Ceph
  storage, 7 EPYC, 13 Genoa, 2 fat, 4 thin compute, 4 GPU, 3 DGX, 3 Kubernetes
  dev nodes and the OnDemand portal), 540 samples, 46,501,392 values = bytes.
  The median sample holds 86,400 readings. The shortest is genoa004 on
  2026-03-26 with 7,124 readings, with no internal gaps, so the host reported
  for only part of that day. Values span 26-96 °C. dgx002 is excluded on 8 of
  9 days because it uses another naming scheme, and is absent from the
  2026-03-02 file. 87 exact duplicate timestamps were dropped (all on
  2026-03-05, none with conflicting values). No null values occurred. No
  host-day reached the 99% one-value drop rule. The per-sample mode fraction
  is below 0.50 for 515 samples and in 0.50-0.80 for 25; none is at 0.80 or
  more.

Probe (file of 2026-03-10, row group 0, 480 s):

- 61 hosts, 223 (name, unit) pairs, units RPM/V/C/A/W.
- 28,847 `Processor_1_Temp` rows, about 481 per host. Timestamps have
  millisecond resolution and steps of 0.36-1.67 s. There are no exact
  duplicate timestamps and no unsorted rows.
- Every value is integral. The range is 17-86 °C.
- 60 hosts report `Processor_1_Temp`. The exception is `dgx002`, whose BMC
  uses another naming scheme (`Processor_0_TEMP_CPU0`/`Processor_1_TEMP_CPU1`).
  It is excluded, not mapped.
- The series sit on plateaus. For example, ceph16 reads 49 °C in 456 of 481
  polls, and genoa011 spans 66-78 °C.

## Selection rules (same in build and verify)

1. `name == 'Processor_1_Temp'` and `unit == 'C'`. Rows with the target name
   but another unit are counted (none are expected).
2. Null values are dropped and counted per day. The footer reports zero nulls
   in the value column.
3. Rows are grouped per host and stable-sorted by timestamp. When a host has
   the same exact timestamp more than once, only the first row in file order
   is kept. The count is recorded per sample (`duplicate_timestamps_dropped`).
   Gaps are never interpolated.
4. Every value must be an integer in 0..127, otherwise the build fails. There
   is no clipping.
5. A host-day needs at least 3,600 readings (one hour).
6. Host-days where a single value fills 99% or more of the readings are
   dropped. These are idle nodes on a flat plateau. They are listed with
   their mode fraction in `ingest_stats.json`.

`ingest_stats.json` also records per day the hosts without the sensor, row
counts, null and unit drops, and a histogram of the per-sample mode fraction.
The histogram makes the fill distribution visible: many idle hosts sit above
80% one-value fill.

## Conversion

- `scripts/orfeopq.py` is a pure-stdlib Parquet reader copied from the
  accepted recipe `orfeo_hpc_net_interface_cumulative_bytes_recv_u64` and
  extended with the DOUBLE physical type. It handles the Thrift compact
  footer, ZSTD via Python 3.14 `compression.zstd`, dictionary and data pages,
  and RLE/bit-packed hybrid streams.
- `scripts/ipmisel.py` is the build path. It decodes the `name` chunk to
  dictionary indices only and finds the target rows. For the usual 8-bit
  index the bit-packed runs are already one byte per row, so this runs at C
  speed. It then extracts unit, host, timestamp and value only at those rows,
  walking the hybrid runs and honouring definition levels.
- `scripts/verify_samples.py` is the verify path. It decodes every row of
  every column with the generic `orfeopq.decode_chunk`, filters on the decoded
  strings, and regroups with separately written code. Days run in parallel
  processes. It then compares sample bytes, every index field, the ingest
  stats and the manifest counts.
- `scripts/selftest_ipmi.py` writes a synthetic Parquet file with this schema
  and checks that both decoders and both grouping paths reproduce the
  generator's values. The file covers ZSTD and uncompressed chunks, PLAIN
  overflow pages, nulls including one on a target row, an 8-bit and a 7-bit
  name index, a second unit, duplicate and unsorted timestamps, and a host
  without the sensor. The test also checks that corrupted input is rejected.
- Values are cast exactly from DOUBLE to `uint8`. There is no resampling and
  no gap filling.

## Layout

```
samples/orfeo_hpc_ipmi_processor_temperature_c_u8/processor_1_temp_c_u8/<day>/<host>.bin
index/orfeo_hpc_ipmi_processor_temperature_c_u8/samples.jsonl
filtered/orfeo_hpc_ipmi_processor_temperature_c_u8/ingest_stats.json
```

## Novelty and nearest families

- New quantity. No local recipe, registry row or pipeline row covers server
  hardware or CPU temperature telemetry at any width.
- The accepted sibling `orfeo_hpc_net_interface_cumulative_bytes_recv_u64`
  uses a different Zenodo record (the net table, 19455362) and a different
  quantity: u64 cumulative NIC counters.
- Nearest 8-bit narrow-range integer physical series:
  - `noaa_asos_1min_pg2_temperature_dewpoint_i8`;
  - `vitaldb_solar8000_etco2_mmhg_u8`;
  - USCRN relative humidity u8.
- This stream is far more run-heavy than those. In the probe, 96% of
  consecutive deltas are 0 and nearly all others are ±1. Strict v2 separation
  is not proven until the gate runs on the full build.

## Caveats

- Many host-days are close to constant: idle storage nodes can sit at one
  degree for most of a day. Host-days at 99% or more one-value fill are
  dropped. The others are kept and may raise gate fill warnings at 80% or
  more; the histogram in `ingest_stats.json` reports how many.
- One series spans several node types and CPU generations (hostnames include
  ceph, thin, fat, gpu, dgx, epyc and genoa nodes). It is one sensor name, one
  unit, one integer-degree lattice and one collector cadence. Absolute levels differ by host load and
  model (about 28-86 °C).
- The same hosts appear on all nine days. The samples are distinct days, not
  copies.
