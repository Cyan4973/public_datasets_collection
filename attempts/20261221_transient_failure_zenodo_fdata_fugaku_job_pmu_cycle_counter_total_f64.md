# zenodo_fdata_fugaku_job_pmu_cycle_counter_total_f64

- Date: 2026-12-21
- Status: transient_failure
- Candidate dataset: F-DATA Fugaku workload dataset. The perf1 column (A64FX execution-cycle total per job) from each of the 38 monthly YY_MM.parquet files, kept as native float64.
- Source: https://doi.org/10.5281/zenodo.11467483 (Zenodo record 11467483, CC BY 4.0 according to DataCite)
- Why it looked promising: The corpus has no PMU cycle-counter totals at any width. The data comes from one machine, one collection pipeline and one unit, and has a documented schema (feature_list.csv lists perf1 as float). The planned size was about 24M values (~192 MB), fetched with parquet column projection through range GETs, far under the cap.
- Failure class: source unreachable (rate limit or IP block)
- What happened: Following the screener's instructions, the builder sent a one-byte range GET (`curl -sSL -r 0-0`) to https://zenodo.org/records/11467483/files/21_04.parquet. The proxy CONNECT succeeded (200), then Zenodo answered `HTTP/1.1 403 Forbidden`, `content-type: text/html`, length 772, with the body "Access to this resource has been restricted due to unusual traffic from your network." The page offers an interactive "/unblock?t=..." link. https://zenodo.org/api/records/11467483 and https://zenodo.org/ also returned 403, and a retry after 60 s still returned 403. The scout saw the same block earlier the same day. No other public copy exists: a Hugging Face dataset search for "fugaku" is empty, and the GitHub repository francescoantici/F-DATA holds only documentation.
- Evidence: Saved 403 body (reference dcc7a63a5cb5c52be756f659b182ec2f, timestamp 2026-12-22T07:02:56+01:00) under /tmp/autocollect/zenodo_fdata_fugaku_job_pmu_cycle_counter_total_f64/b0. DataCite still lists the record (cc-by-4.0, v1.0), and the Sci Data paper PMC12311113 (Table 1) describes the 38 files and 28 GB total.
- Logs: none. download.sh was never written or run.
- Decision: Abandoned as transient_failure. The recipe must not be built against an HTML body, and the parquet footer (dtype, codec, encodings, null rate) cannot be inspected while the block lasts.
- Retry conditions: Retry when `curl -sSL -r 0-0 https://zenodo.org/records/11467483/files/21_04.parquet` from the pipeline host returns 206 with byte 0x50 ('P', the first byte of the PAR1 magic). Then read the footer: if perf1 is FLOAT, drop the candidate at 64-bit; if it is ZSTD or BROTLI compressed, record needs_tooling unless the zstd CLI pattern applies.
