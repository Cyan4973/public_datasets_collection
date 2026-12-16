# 10x Genomics Xenium V1 per-transcript decoding quality (qv), float32

The 10x Genomics Xenium Analyzer images fluorescent probes cycle by cycle and
decodes each optical spot into a gene codeword. For every decoded transcript,
the on-instrument pipeline (Xenium Onboard Analysis) writes a Phred-scaled
quality value, `qv`, capped at 40.0, to `transcripts.csv.gz`. This recipe
collects that column as native little-endian float32, with one sample per
Xenium run.

## Scope

The scope is ten distinct Xenium V1 runs, all processed with **Onboard
Analysis 1.0.2**. Each run is listed on a 10x dataset page that carries the
CC BY 4.0 statement:

| Run | Tissue / panel | Dataset page (Wayback snapshot) |
|---|---|---|
| `Xenium_V1_FFPE_Human_Breast_IDC_Big_1` | FFPE breast IDC, whole sample area | `ffpe-human-breast-using-the-entire-sample-area-1-standard` @20260722203012 |
| `Xenium_V1_FFPE_Human_Breast_IDC_Big_2` | same block, 2nd section | same |
| `Xenium_V1_FFPE_Human_Breast_IDC` | FFPE breast IDC, pre-designed panel | `ffpe-human-breast-with-pre-designed-panel-1-standard` @20260521131937 |
| `Xenium_V1_FFPE_Human_Breast_ILC` | FFPE breast ILC, pre-designed panel | same |
| `Xenium_V1_FFPE_Human_Breast_IDC_With_Addon` | FFPE breast IDC, panel + add-on | `ffpe-human-breast-with-custom-add-on-panel-1-standard` @20260813125350 |
| `Xenium_V1_FFPE_Human_Breast_ILC_With_Addon` | FFPE breast ILC, panel + add-on | same |
| `Xenium_V1_FF_Mouse_Brain_MultiSection_1/2/3` | fresh-frozen mouse brain replicates | `fresh-frozen-mouse-brain-replicates-1-standard` @20260618110835 |
| `Xenium_V1_FF_Mouse_Brain_Coronal` | fresh-frozen mouse brain coronal | `fresh-frozen-mouse-brain-for-xenium-explorer-demo-1-standard` @20260615145500 |

Excluded:
- `Xenium_V1_FF_Mouse_Brain_Coronal_Subset_CTX_HP` is a cropped subset of the
  Coronal run, so it would duplicate it.
- The 1.0.1 runs `Xenium_FFPE_Human_Breast_Cancer_Rep1/Rep2` are left out to
  keep a single software version.
- Later Onboard versions (1.3+, multimodal segmentation) are left out.
- Other 1.0.2 paths that the scout found returning 403 (TgCRND8, wildtype, `FF_Mouse_Brain`,
  `Mouse_Brain_Partial`) are left out.

## Bounded prefix

The whole files are 1.38 to 4.08 GB each, about 24.7 GB for the ten runs. Each
sample is therefore built from a fixed leading byte range of the run's
`transcripts.csv.gz`, bytes 0 to 149,999,999. This follows the
`bam_read_mapq_u8` precedent. Rows are ordered by `transcript_id`, which
follows the field-of-view tiling. A prefix therefore covers a contiguous set
of leading FOVs, roughly the first 4 to 5 million transcripts of each run.

`download.sh` takes these steps:
1. It checks each object's total size and ETag against `scripts/runs.tsv`, so
   the prefix bytes are reproducible.
2. It fetches the range with resumable range requests and requires HTTP 206.
3. It checks the exact length, the gzip magic, the exact CSV header and the qv
   tokens of the leading 8 MB, and the pinned prefix SHA-256.
4. It downloads the five Wayback snapshots. It requires the CC BY 4.0 sentence
   and link, the run directory link, and "Onboard Analysis 1.0.2" on each one.

## Conversion

- Stream-inflate each prefix with `zlib.decompressobj(31)` and drop the
  trailing partial line.
- Parse with `csv.reader` and require the exact header
  `transcript_id,cell_id,overlaps_nucleus,feature_name,x_location,y_location,z_location,qv`.
  qv is located by header name.
- Validate each token. It must parse, be finite, lie in [0, 40], and be the
  shortest round-trip decimal of its binary32 value. This proves the stored
  float32 equals what Onboard wrote. Any violation is fatal.
- Pack each value with `struct.pack('<f', float(token))`, in file order.

Every complete row is kept, including NegControlProbe, NegControlCodeword and
BLANK features. No qv threshold is applied. A literal `-0.0` occurs on a
negative-control codeword and is preserved bit-exact. Coordinates, cell ids,
gene names and transcript ids are never emitted.

`verify.sh` re-derives every sample through an independent path: a
`wbits=47` inflate, a byte split with qv taken after the last comma (the
header is checked to end with `qv`), and no csv module. It requires byte
equality and checks the following:
- SHA-256 values, index fields and statistics
- a fraction at 40.0 below 0.80
- at least 100 distinct values and at least 1,000,000 values per run
- no duplicate leading content between runs
- manifest totals

## Probe observations (2026-12-16)

These come from 4 MB and 25 MB prefixes:
- 40.0 holds between 0.08 and 0.80 of the values, depending on run and FOV
  region.
- Minima are about 5 to 8.6, and there are about 10k distinct values per 120k
  rows.
- Sub-cap values are essentially never f16-exact.
- The first FOVs of IDC_Big_2 show a plateau at 39.74052 across many genes.
  That is up to 44% of the first 25 MB, and it fades later.
- In the first 25 MB, IDC_Big_1 is at about 0.77 at the cap. The build fails
  rather than silently dropping a run if a 150 MB sample reaches 0.80.

## Realized output (build 2026-12-16)

The output is 10 samples, 46,152,342 values and 184,609,368 bytes. Each
sample holds 4.47 to 4.73 M values and 194k to 280k distinct values.

| Run | values | frac at 40.0 | frac < 20 | 2nd most common value |
|---|---|---|---|---|
| IDC_Big_1 | 4,725,736 | 0.722 | 0.139 | 31.67097 (0.3%) |
| IDC_Big_2 | 4,697,573 | 0.644 | 0.155 | 39.74052 (7.3%, plateau) |
| IDC | 4,531,527 | 0.565 | 0.227 | 37.76807 (1.6%) |
| ILC | 4,618,617 | 0.712 | 0.149 | 32.64935 (0.3%) |
| IDC_With_Addon | 4,467,251 | 0.499 | 0.233 | 38.49896 (1.9%) |
| ILC_With_Addon | 4,557,068 | 0.645 | 0.172 | 31.89802 (0.4%) |
| MultiSection_1 | 4,626,337 | 0.584 | 0.205 | 37.3061 (0.2%) |
| MultiSection_2 | 4,634,771 | 0.613 | 0.181 | 35.34754 (0.2%) |
| MultiSection_3 | 4,631,819 | 0.592 | 0.183 | 32.05307 (0.4%) |
| Coronal | 4,661,643 | 0.641 | 0.187 | 34.68698 (0.7%) |

- Across all runs there are 8 literal `-0.0` tokens, all on negative-control
  rows. They are kept bit-exact.
- The smallest positive minimum is 0.837.
- All ten prefix SHA-256 values are pinned in `scripts/runs.tsv`.

## Run

```bash
bash staging/tenx_xenium_v1_transcript_qv_f32/download.sh
bash staging/tenx_xenium_v1_transcript_qv_f32/build.sh
bash staging/tenx_xenium_v1_transcript_qv_f32/verify.sh
```

Logs are written to `.data/logs/tenx_xenium_v1_transcript_qv_f32/`. The
download is 1,501,241,751 bytes. The primary output is 184,609,368 bytes:
10 samples of about 4.6 M float32 values each.

## License

CC BY 4.0. Each page states: "This dataset is licensed under the Creative
Commons Attribution 4.0 International (CC BY 4.0) license. 10x citation
guidelines available here." The live pages are behind a browser checkpoint, so
the evidence is the pinned raw Wayback snapshots listed in `scripts/pages.tsv`.
`transcripts.csv.gz` is served from the same run directory as the `outs.zip`
linked on each page.
