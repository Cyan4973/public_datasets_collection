# Adastra GENOA single-node job node power traces (float64)

Each sample is one Slurm job that ran on one AMD EPYC GENOA node of **Adastra**, the French
national supercomputer that CINES operates for GENCI. The sample holds the node's electrical
power in watts, one value per 20 s step from job start to job end. Values are stored as
little-endian IEEE 754 float64, exactly as the source parquet holds them as DOUBLE values.

- Dataset: Cirou (2026), *Adastra jobs MI250 mixed GENOA 90days with telemetry*, v1.0,
  Zenodo, doi:[10.5281/zenodo.21834931](https://doi.org/10.5281/zenodo.21834931).
- Access path: the Hugging Face mirror
  [Zenodo-ML/Adastra-MI250-GENOA-90days-Telemetry](https://huggingface.co/datasets/Zenodo-ML/Adastra-MI250-GENOA-90days-Telemetry),
  pinned at revision `0a69007017d743716080c1f890a268307b116d62`, file
  `AdastaJobsMix_90days.parquet`: 1,330,883,394 B, LFS sha256 `a7146111…cbf27`.
  Zenodo itself returns 403 through this environment's proxy.
- License: **CC BY 4.0**. Evidence is the DataCite record
  <https://api.datacite.org/dois/10.5281/zenodo.21834931>, whose rightsList holds
  `Creative Commons Attribution 4.0 International`, rightsIdentifier `cc-by-4.0`.
  The HF mirror's YAML says `license: other`, but its body says
  `Original License: cc-by-4.0`. This recipe follows the DataCite record of the original deposit.

## Source description

The publisher describes the data as about 90 days of job data with power telemetry for each
job, resampled every 20 seconds, with wrong values recalculated. The raw energy data comes from
CRAY pm_counters. One parquet row is one job: Slurm accounting columns plus three
`LIST<DOUBLE>` power traces, `node_power_consumption`, `mem_power_consumption` and
`cpu_power_consumption`. There are 110,644 rows: 70,250 on the GENOA CPU partition and
40,394 on the MI250 GPU partition.

## Selection (one coherent regime)

| condition | why |
|---|---|
| `partition == 'genoa'` | one node type; MI250 GPU nodes are a different power regime |
| `num_nodes_alloc == 1` | the trace is one physical node, with no multi-node aggregation |
| list length ≥ 1000 steps (about 5.5 h or longer) | coherent long-job subset; the median job is only 182 steps, so this threshold is what meets the 1000-value median floor |
| non-null, non-empty, no null element, all values finite with 0 < v < 5000 W, not constant | missing-value policy: excluded whole and counted, never filled |

Every job that passes is taken, with no cap. Only `node_power_consumption` is emitted. The
mem/cpu sub-node siblings are not mixed in, and they are never downloaded.

Probe on row groups 0 and 20, two of the 24 genoa row groups: 803 jobs kept from 4,430
genoa single-node rows, with 1,002–4,324 values per job (median 3,868) and 2.53 M values in total.
Values span 153.7–1425.9 W. About 0.1% are float32-exact and almost none are integers;
about 18% repeat the previous step exactly.

Realized build over all 24 genoa row groups: 53,433 genoa single-node rows; 41,868 dropped
as shorter than 1000 steps, 10 dropped as constant, **11,555 jobs kept**. Kept jobs have
1,000–4,324 values (median 3,244), 33,918,799 values in total, 271,350,392 B, and values span
150.02–1646.31 W. These numbers are recorded in `filtered/<id>/build_stats.json` and in the manifest.

## Download: footer-driven range projection (269,204,867 B)

`download.sh` never fetches the 1.33 GB object. It does the following:

1. Checks `X-Linked-Size` and `X-Linked-ETag`, the LFS sha256, on the pinned resolve URL.
2. Range-GETs the 8-byte trailer and the 242,403-byte footer, and checks the footer's pinned sha256.
3. Range-GETs the `partition`, `num_nodes_alloc` and `job_id` chunks of all 40 row groups
   (120 chunks, 334,612 B).
4. Decodes the partition chunks, then range-GETs `node_power_consumption.list.element` for
   every row group that contains genoa rows. That is row groups 0–23: 24 chunks, 268,627,844 B.
5. Fully decodes everything and runs the selection (`adastra_power.py check`).

Every range must return HTTP 206 with the exact length and with `Content-Range …/1330883394`.
The plan totals are pinned. Re-runs keep complete chunks.

## Build and verify

- `scripts/adastra_pq.py` is a pure-stdlib parquet column-chunk reader adapted from the accepted
  CESNET-TLS reader: Thrift compact, ZSTD via `compression.zstd`, PLAIN and RLE_DICTIONARY
  pages, DATA_PAGE v1/v2, and RLE/bit-packed repetition and definition levels for
  INT64, DOUBLE and BYTE_ARRAY. DOUBLE pages are copied bit-exactly with `array('d').frombytes`.
- `scripts/selftest_adastra_pq.py` builds a synthetic parquet file covering every page kind and
  every exclusion path. It checks bit-exact float64 output and rejection of malformed input.
  It runs in download, build and verify.
- `scripts/adastra_power.py build` writes
  `samples/<id>/node_power_w_f64/job<job_id>.bin` and `index/<id>/samples.jsonl`. Index
  fields include `job_id`, `row_group`, `row_in_row_group`, min/max of the stored float64,
  and `sha256`. It also writes `filtered/<id>/build_stats.json`.
- `scripts/verify_power.py` re-decodes the chunks, walks the levels independently and applies
  the selection again. It compares every sample byte for byte and every index field, rejects
  extra files and constant samples, and checks the manifest totals, the floors and the 1 GB cap.

## Caveats

- The values come out of the publisher's processing: differences of energy counters,
  resampled to 20 s, with bad values recalculated. Near-identical consecutive values such as
  `727.6052502870559` and `727.6052502632141` are resampling artifacts present in the source.
  They are kept as published.
- The 1000-step threshold is a stated subset choice. It keeps long jobs only.
- Strict v2 may find this close to other piecewise-constant float64 telemetry; see the gate
  report.
