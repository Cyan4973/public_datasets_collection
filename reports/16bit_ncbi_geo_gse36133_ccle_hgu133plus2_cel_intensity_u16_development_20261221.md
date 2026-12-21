# GEO GSE36133 CCLE HG-U133 Plus 2.0 CEL v4 intensity uint16 development

## Outcome

Accepted `ncbi_geo_gse36133_ccle_hgu133plus2_cel_intensity_u16`: raw per-feature probe intensities from 80 Affymetrix GeneChip HG-U133 Plus 2.0 arrays in the Cancer Cell Line Encyclopedia series GSE36133 on NCBI GEO.

It is the first Affymetrix CEL family in the corpus. The nearest local family with the same measurement type is `ncbi_geo_mm285_methylation_idat_mean_u16`, and it differs on three counts:

- **Platform:** Illumina bead-type means in IlluminaID order there, against in-situ photolithographic 25-mer features on a spatial 1164x1164 grid here.
- **Layout:** this grid has perfect-match/mismatch row alternation and a border checkerboard.
- **Value generation:** the 75th-percentile pixel of each feature's interior from a GeneChip Scanner 3000.

Strict v2 measures it as OK (novel):

| | Value |
|---|---|
| Nearest family | `idc_htan_hms_tcycif_rarecyte_channel_frames_u16` (fluorescence microscopy) |
| fdist | 0.176 |
| d_bf | 1.9% |
| c_top3 | 15.2%, above the 10% clone limit |
| Candidate gap | -6.19% |
| Nearest family's gap | -0.01% |

## Source and rights

- **Source:** official NCBI GEO FTP over HTTPS, one per-sample supplementary file each: `geo/samples/GSM88[67]nnn/<GSM>/suppl/<GSM>.CEL.gz`. The 4.6 GB `GSE36133_RAW.tar` is not fetched.
- **Download:**
  - 80 CEL.gz files, 409,290,763 bytes.
  - Names and sizes are pinned from `filelist.txt`.
  - Per-file SHA-256 values were recorded at first download and are enforced by download, build and verify.
- **Metadata:** the series-matrix header comes from a 1 MiB range prefix. It is used only to confirm the accession and Homo sapiens organism, and to annotate the index with cell line, primary site and histology.
- **License:** LicenseRef-NCBI-Public-Data.
  - The NCBI README.ftp on the same host (2,120 bytes, sha256 `ac6a8fc1098fac0e0f73ce1e5379427d2ec286c24f1c5190aa73c9fdad60e5e6`) states: "ALL DATA HERE IS PUBLIC, NON-SENSITIVE, UNRESTRICTED SCIENTIFIC DATA SHARING AMONG SCIENTIFIC COMMUNITIES. THESE SERVERS ARE INTENTIONALLY PUBLIC."
  - `download.sh` re-checks that sentence on every run.
  - This is the same basis as the accepted `ncbi_geo_mm285_methylation_idat_mean_u16` and `ncbi_geo_gpl5423_scanarray_cdna_scan_u16`. It carries the same caveat: GEO notes that submitters may claim IP rights, and no such claim is attached to GSE36133.
- **Citation:** Barretina et al., Nature 483:603-607 (2012).
- **Personal data:** the material is RNA from established, commercially distributed cancer cell lines, so there is none.

## Shape and conversion

**Format selection.** GSE36133 has 917 CEL files. A 4 KB header probe of every file classified them:

- 559 are GCOS CEL v4 binaries. All have the identical parameter string `Percentile:75;CellMargin:2;...;AlgVersion:6.0` and are 1164x1164 HG-U133_Plus_2.
- 358 are Calvin/AGCC command-console files. These are excluded for container homogeneity; they are interleaved through the GSM range rather than forming a cohort.

**Sample selection.** The 80 arrays are the v4 GSMs at indices `floor(i*559/80)` of the ascending accession list.

**Natural record.** One CEL file, i.e. one cell-line hybridization. Each sample is all 1,354,896 features in native CEL order (`x + 1164*y`, x fastest).

**Decode.**
1. Gunzip the file and walk the v4 header (`<6i`, header text, algorithm and parameter strings, `<iIIi`).
2. Read the `<ffh>` cell records.
3. Keep the float32 MEAN. Under the Percentile algorithm it is an order statistic of 16-bit scanner pixels, so every value is asserted to be an exact integer in 0..65535.
4. Store it as little-endian uint16, which is lossless and restores the native width.

**What is left out.** STDV, NPIXELS and the outlier/masked coordinate lists are not emitted. Listed outlier features (24-423 per array) keep their values. No background correction, normalization or probe-set reordering is applied.

## Accepted output

- Series: `hgu133plus2_cel_mean_u16` (primary, native_numeric, uint16 LE)
- Samples: 80, one per array; 80 distinct cell lines across 20 primary sites
- Values per sample: 1,354,896 (1164 x 1164), 2,709,792 bytes each
- Primary values: 108,391,680
- Primary bytes: 216,783,360
- Download bytes: 409,290,763
- Global value range: 27..65,534; no 65535 and no zeros; 67 cells at or above 60,000
- Range of each per-array statistic across the 80 arrays:

  | Statistic | Range across arrays |
  |---|---|
  | Median | 95..218 |
  | p99 | 3,591..10,741 |
  | Distinct values | 10,494..18,959 |
  | Share above 255 | 12.5%..40.3% |

- Aggregate SHA-256 of the samples concatenated in pin order: `2ec8faf719d2ce72fc0588226461a01630c74e2556dd2d318197c119ba9a8c24`

## Judge checks

**Mechanics and reproducibility.**
- `gate.py` passed with no warnings.
- `verify.sh` passed for all 80 samples. It decodes every file again with an independent strided decoder, requires byte identity, recomputes statistics and degeneracy thresholds, and checks manifest totals.
- `build.sh` reads only local files.
- Applying `floor(i*559/80)` to the v4 rows of `header_probe.tsv` reproduces all 80 pinned GSMs and sizes exactly.

**Bytes.**
- I decoded GSM886835, GSM887154, GSM887427 and GSM887734 myself with `struct`. All 0 MEANs were non-integral, each sample was byte-identical to the emitted `.bin`, and the file length matched header + 10*ncells + 4*(outliers+masked) exactly.
- Parity and mod-4 classes are uniform, so the 16-bit lattice is fully used.
- The log2 histogram spans 2^5..2^15.
- Row 0 shows the checkerboard control pattern, and the even/odd row mean ratio of 0.42..0.46 reflects PM/MM alternation.
- All 80 full-file hashes are distinct.
- Cross-array log correlation is 0.92..0.96, the expected probe-affinity effect of one chip design, not duplication.

**Homogeneity.** Across all 80 headers:
- the full AlgorithmParameters string is byte-identical;
- the DatHeader has VE token `30 2.0` and scanner model `M10` throughout;
- DAT images are about 8,600 px square;
- NPIXELS is 25 for every cell;
- there are 0 masked cells and 0 subgrids.

**Rights.** I read README.ftp locally: the sentence is present and the hash matches the manifest. The GEO disclaimer page is captcha-blocked from here, as it was for the precedents. No credentials in any script.

**Novelty.**
- `novelty.py` crashed on an unrelated recipe URL (`https://www.exomol.com${links[0]}` fails urlparse), so I ran it through a scratch wrapper that skips unparseable URLs.
- No other recipe or downstream family uses GSE36133, CCLE, HG-U133 or GeneChip.
- The breadth keys find the same instrument line 0 times. The one same-type family is MM285 IDAT.

**Notes for maintainers.**
- **Builder summary errors:** the summary misstated per-array median and p99 ranges ("100-204", "4.3k-8.9k"; actual 95-218 and 3,591-10,741). The manifest and README do not repeat them.
- **`discover.sh` is author-time only:** rerunning it would rewrite the pin file with blank SHA-256 values, which the recipe treats as fatal.
- **`novelty.py` bug:** it should catch `ValueError` from `urlparse` on templated URLs.
