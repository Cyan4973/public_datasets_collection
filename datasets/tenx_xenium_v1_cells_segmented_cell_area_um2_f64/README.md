# 10x Genomics Xenium V1 per-cell segmented cell area (um^2), float64

Xenium Onboard Analysis (XOA) segments each tissue section into cells. In
XOA 1.0.x it segments nuclei on the DAPI image, then expands each nucleus
outward (documented as up to 15 um, or until it touches a neighbour). For
every cell it writes the mask area in square micrometres to the `cell_area`
column of `<run>_cells.csv.gz`. This recipe collects that column as native
little-endian float64. There is one sample per Xenium run, with cells in
stored `cell_id` order.

## Scope

The scope is the same ten XOA 1.0.2 runs as the accepted
`tenx_xenium_v1_transcript_qv_f32`, which uses the same CC BY 4.0 pages
(`scripts/pages.tsv` is copied from it). That recipe reads a different file
(`transcripts.csv.gz`) and a different quantity (decoder qv).

| Run | Tissue / panel | Object bytes |
|---|---|---|
| `Xenium_V1_FFPE_Human_Breast_IDC_Big_1` | FFPE breast IDC, whole sample area | 38,980,532 |
| `Xenium_V1_FFPE_Human_Breast_IDC_Big_2` | same block, 2nd section | 38,382,020 |
| `Xenium_V1_FFPE_Human_Breast_IDC` | FFPE breast IDC, pre-designed panel | 25,248,726 |
| `Xenium_V1_FFPE_Human_Breast_ILC` | FFPE breast ILC, pre-designed panel | 15,387,337 |
| `Xenium_V1_FFPE_Human_Breast_IDC_With_Addon` | FFPE breast IDC, panel + add-on | 25,405,694 |
| `Xenium_V1_FFPE_Human_Breast_ILC_With_Addon` | FFPE breast ILC, panel + add-on | 15,914,133 |
| `Xenium_V1_FF_Mouse_Brain_MultiSection_1/2/3` | fresh-frozen mouse brain replicates | 7,578,293 / 7,222,521 / 7,382,457 |
| `Xenium_V1_FF_Mouse_Brain_Coronal` | fresh-frozen mouse brain coronal | 6,094,872 |

The download is 187,596,585 bytes of cells files plus about 1.2 MB of Wayback
pages. The ten runs are the whole reachable XOA 1.0.2 population; see the
sibling recipe's README for the excluded subset, 1.0.1 and 403 paths.

Excluded on purpose:
- Later XOA versions (1.3+, 2.x, 3.x). Their areas come from polygons or
  multimodal segmentation and are 100% off this lattice, so they are a
  different regime.
- `nucleus_area`, and every other column. Only one quantity is collected.
- An integer pixel-count variant. The source does not carry it (see below).

## Width honesty (why float64)

Each `cell_area` equals `k * 0.04515625` exactly, where k is the mask pixel
count and 0.04515625 um^2 = (0.2125 um)^2. Probes of the first 300 kB of
Coronal (6,349 cells) and IDC (6,761 cells) give these results:
- 100% of tokens are bit-exactly the IEEE-754 binary64 product
  `k * 0.04515625`, with the literal parsed as a double.
- About 28% of them are not the nearest double to the exact decimal product,
  e.g. `400.85203125000004` and `55.677656250000005`. So the file holds the
  rounded result of a binary64 multiplication, not a decimal.
- About 96% do not round-trip through float32.
- 0 tokens differ from Python's shortest `repr` of their double.

The stored float64 is therefore exactly what Onboard Analysis wrote. The
integer count can be recovered, but the file does not publish it. This is
still the main width objection a reviewer may raise. The build records the
per-run f32 failure fraction and the not-nearest fraction in
`filtered/<id>/ingest_stats.json`.

## Conversion

- Decode each complete file with `gzip` and `csv.reader`. Require the exact
  header
  `cell_id,x_centroid,y_centroid,transcript_counts,control_probe_counts,control_codeword_counts,total_counts,cell_area,nucleus_area`.
  `cell_area` is located by header name.
- `cell_id` must be a strictly increasing integer. The probes show 1..N
  consecutive. The build records whether that holds for each run.
- Each token must parse, be finite and > 0, and lie within 1e-6 of an integer
  multiple of 0.04515625. Its double must also equal `k * 0.04515625` exactly.
  Any violation is fatal, because an off-lattice value means a non-1.0.2
  file.
- `struct.pack('<d', float(token))`, in file order. One `.f64` file per run
  goes under `samples/<id>/xenium_cell_area_um2_f64/`.

`download.sh` takes these steps:
1. It checks each object's size and ETag against `scripts/runs.tsv`.
2. It fetches with `curl -fL -C - --speed-limit 1024 --speed-time 120` into
   `.part` and renames the file when complete.
3. It runs the full semantic check above on every file and checks the pinned
   SHA-256 once pinned.
4. It checks the five Wayback pages for the CC BY 4.0 sentence and link, the
   run directory, and "Onboard Analysis 1.0.2".

`verify.sh` re-derives every sample through an independent path: a
`zlib.decompressobj(47)` inflate, a byte split with field 8 taken directly,
and no gzip or csv module. It requires byte equality and a complete gzip
stream, and checks the following:
- sample and source SHA-256 values
- index fields
- stored-dtype min, max and median
- at least 1,000 distinct values and 10,000 values per run
- a mode fraction below 0.80
- no duplicate leading content between runs
- manifest totals

## Homogeneity

The family has one quantity, one pipeline (XOA 1.0.2 nucleus expansion), one
pixel size and one lattice. The tissue differs between runs. In the probes,
the median area is about 108 um^2 for breast IDC and about 344 um^2 for the
mouse brain coronal run. That is a shift of about 3x within the same unit and
lattice, with heavily overlapping ranges, not a change of scale regime. The
build reports each run's median, and the realized table below lists them.

## Realized output

Built 2026-12-24: 10 samples, 4,255,822 cells, 34,046,576 bytes of float64.
Every run has consecutive cell_id 1..N, 0 off-lattice values, 0 tokens that
differ from the `repr` of their double, and a mode fraction of at most 0.00046.

| Run | Cells | Bytes | Min | Median | Max | Distinct | f32 fail | Not nearest |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| IDC_Big_1 | 892,966 | 7,143,728 | 4.43 | 155.6 | 1598.7 | 22,797 | 0.960 | 0.280 |
| IDC_Big_2 | 885,523 | 7,084,184 | 3.97 | 155.3 | 1647.2 | 22,687 | 0.960 | 0.279 |
| IDC | 574,852 | 4,598,816 | 2.94 | 99.3 | 1493.2 | 15,377 | 0.960 | 0.280 |
| ILC | 356,746 | 2,853,968 | 4.24 | 98.8 | 1910.3 | 18,024 | 0.961 | 0.281 |
| IDC_With_Addon | 574,527 | 4,596,216 | 4.61 | 101.4 | 1396.5 | 15,514 | 0.960 | 0.279 |
| ILC_With_Addon | 365,604 | 2,924,832 | 4.61 | 97.6 | 1544.8 | 18,191 | 0.960 | 0.280 |
| Mouse MultiSection_1 | 162,033 | 1,296,264 | 5.37 | 250.6 | 1490.6 | 18,769 | 0.960 | 0.279 |
| Mouse MultiSection_2 | 154,654 | 1,237,232 | 5.42 | 262.7 | 1468.4 | 19,151 | 0.960 | 0.278 |
| Mouse MultiSection_3 | 158,047 | 1,264,376 | 4.74 | 254.8 | 1480.7 | 18,886 | 0.960 | 0.280 |
| Mouse Coronal | 130,870 | 1,046,960 | 6.28 | 319.1 | 1495.2 | 19,942 | 0.960 | 0.279 |

"f32 fail" is the fraction of values that change after a float32 round trip.
"Not nearest" is the fraction that are not the nearest double to the exact
decimal `k * 0.04515625`. Breast medians are 98 to 156 um^2 and mouse brain
medians are 251 to 319 um^2. All runs share the same lattice, unit, upper
range (about 1,400 to 1,900 um^2) and minimum (a few um^2).

Strict v2 redundancy check (`tools/autocollect/strict_v2.py gate`, 2026-12-24)
gave the verdict OK, with no sibling clones. The best OpenZL ratio is 4.68
(`zl.tokenize_numeric_sorted`) with a gap of 0.56%. The nearest 64-bit
families are NASA POWER daily wind ws10m (fdist 0.065, d_bf 0.37), qv2m
(0.083, 0.33), ws50m (0.085, 0.31) and ws2m (0.113, 0.44). Each is close in
features but far apart in compression ratio (clone threshold d_bf < 0.05).

## Run

```bash
bash staging/tenx_xenium_v1_cells_segmented_cell_area_um2_f64/download.sh
bash staging/tenx_xenium_v1_cells_segmented_cell_area_um2_f64/build.sh
bash staging/tenx_xenium_v1_cells_segmented_cell_area_um2_f64/verify.sh
```

Logs are written to `.data/logs/tenx_xenium_v1_cells_segmented_cell_area_um2_f64/`.

## License

CC BY 4.0. Each page states: "This dataset is licensed under the Creative
Commons Attribution 4.0 International (CC BY 4.0) license." The live pages
sit behind a browser checkpoint, so the evidence is the pinned raw Wayback
snapshots in `scripts/pages.tsv`. `cells.csv.gz` is served from the same
1.0.2 run directory as the `outs.zip` linked on each page.
