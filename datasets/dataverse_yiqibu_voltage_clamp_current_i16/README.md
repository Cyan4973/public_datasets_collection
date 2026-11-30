# dataverse_yiqibu_voltage_clamp_current_i16

Native int16 ADC codes of whole-cell voltage-clamp membrane current from
Harvard Dataverse dataset [doi:10.7910/DVN/YIQIBU](https://dataverse.harvard.edu/dataset.xhtml?persistentId=doi:10.7910/DVN/YIQIBU)
("AHA SDG", Carie Boychuk, version 1.0, released 2024-04-19, CC0 1.0).

## Material

The deposit holds the raw pCLAMP recordings behind two papers from the
Boychuk lab, both on mouse brainstem slices of the dorsal vagal complex:

- Littlejohn et al. 2019, *J Neurophysiol* 122:2130-2141: tonic and phasic
  GABA-A currents in DMV neurons of female mice
  (files tagged "LIttlejohn et al, 2019").
- Boychuk et al. 2019, *Sci Rep*, "A hindbrain inhibitory microcircuit
  mediates vagally-coordinated glucose regulation" (vGAT-Cre mice, DREADD/CNO)
  (files tagged "Boychuk et al, 2019").

The dataset page itself names no species. The species comes from those
papers' abstracts and methods. Conditions are encoded in the file names
(`mmddyy-<cell>-<condition>.abf`): `con`/`before`, `bic` (bicuculline), `thip`
(gaboxadol), `allo`, `cno`, `kyn` (kynurenate), `nacsf`, `washout`.

Each kept file is one gap-free recording, mostly about 120 s, ranging from 60 s
to 600 s. The single ADC channel is the amplifier's primary current output
(`Im_primary`, pA), sampled every 100 us (10 kHz), and it is stored as signed
16-bit codes. One file is one sample. The int16 data section is copied
verbatim, with no scaling or tiling.

## Selection (resolved by `discover.sh`, pinned in `sources.tsv` / `excluded.tsv`)

The deposit holds 930 `.abf` files. The 517 auto-named `YYYY_MM_DD_NNNN.abf`
files are ABF2 recordings of other protocols and are skipped by name. The
6144-byte headers of the remaining 413 files were range-probed and filtered on
header fields, not names:

| step | files left | dropped |
|---|---|---|
| non-auto-named `.abf` | 413 | 27 numbered ABF2 files (`157xx00N`, `16xxx00N`, multi-MB, other protocols) |
| ABF1 1.83/1.84, opmode 3 (gap-free), 1 channel, int16, 100 us, channel `Im_prim*`, units `pA` | 242 | 104 `Im_primaJ` channels labelled **mV**, 39 Im_CRB / Vm_primID files at 200 us (5 kHz), 1 two-channel float32 file |
| single gain regime 0.0305176 pA/code (telegraph gain 20) | 188 | 50 files at gain 2 (0.305 pA/code), 4 at gain 1 (0.610 pA/code) |
| recording identity | 179 | 5 `*filtered*` Clampfit re-saves, `cno.abf`/`kyn.abf` (no date-cell label, one uncategorised), 2 data-section copies |
| no partial overlap (full data sections, repair 1) | 174 | 5 cropped re-saves of a longer kept recording |

Notes on the choices:

- **Gain.** For every kept file the scale is fADCRange 10 V / lADCResolution
  32768 / (fInstrumentScaleFactor 0.5 mV/pA × fSignalGain 1 ×
  fADCProgrammableGain 1 × telegraph gain 20) = 0.0305176 pA per code. The
  gain-2 and gain-1 files use a 10× and 20× coarser lattice, so they would be a
  different compression regime and are left out. The per-file gain fields are
  logged in `filtered/<id>/abf_header_gains.jsonl` and the scale is in each
  index row. Codes are never rescaled.
- **Cell-attached.** All 18 `oncell` recordings, including
  `102314-2-on cell.abf`, whose name contains a space, are at gain 2 and are
  excluded by the gain rule, so every kept file is whole-cell.
- **Duplicates.** Dataverse MD5s are all distinct. A 4096-byte data window,
  probed at the same offset in every candidate, found two files whose data is
  a copy of another file with only header bytes changed:
  `91615-2-thip-real.abf` copies `91615-2-thip.abf`, and `91615-2-bic.abf`
  copies `91615-1-bic.abf`, a mislabel, since the real `91615-2-bic-real.abf`
  exists. build/verify also refuse any identical full data section.
- **Partial overlaps (repair 1).** A fixed window cannot catch cropped
  re-saves, so the full data sections were compared. Every even byte offset
  whose byte is `0x5a` starts a 64-byte key (32 int16 values), skipping keys
  of 32 equal values, in both the raw codes and their int16 first
  differences. Two files sharing any key overlap. The rule flagged exactly
  five pairs among the 179, and the shorter file of each pair is excluded.
  The count is the number of the dropped file's values that equal the
  partner at the matching alignment:

  | dropped | kept partner | equal values |
  |---|---|---|
  | `70716-2-before-real` | `70716-2-before` (offset 333,300) | 1,200,137 of 1,200,139 |
  | `90117-1-kyn-real` | `90117-1-kyn` (offset 906,731) | 1,189,561 of 1,200,148 (rest within ±1) |
  | `90117-1-2nd-cno` | `90117-1-cno` (shift 214,076) | 991,363 of 1,201,350 |
  | `40716-1-cno-3min` | `40716-1-cno` (its last 949,477 values) | 949,477 of 1,800,052 |
  | `53116-2-cno` | `53116-2-cno-real` (shift 299,789) | 1,504,305 of 1,804,095 |

  So "-real", "-2nd" and "-3min" names do not reliably mean a new recording.
  After the exclusion, the 174 kept samples share no key in either domain,
  and `verify.sh` enforces this. The remaining `-1` / `-real` files
  (for example `70716-2-before-1`, `53116-2-cno-real`, `91615-2-bic-real`)
  pass the check, so their data does not overlap any other kept file.
- **Channel name.** The stored name is `Im_primaJ` (153 files) or `Im_primaJB`
  (26 files, sessions 100715, 112515, 40716 and the September 2017 kynurenate/CNO series). That is the 10-byte
  `Im_primary` field with legacy bytes. Both carry pA units, the same gain
  and the same sampling rate.
- **Amplifier filter.** The telegraphed lowpass cutoff (`fTelegraphFilter`,
  header offset 4640, logged per file in `abf_header_gains.jsonl`) is 3 kHz
  for 158 files. It is 1 kHz for the 16 files of sessions 40716-1, 53116-2,
  90417-1/2/3, 90517-1 and 91916-2. Both sets use the same 0.0305176 pA/code
  lattice and 10 kHz sampling. The 1 kHz traces are only smoother, so they
  are kept and documented here.
- **Rail codes.** The observed clip value is -32766, not -32768, so rail
  codes are counted as |code| >= 32766. Six files touch the rail. The worst
  is `20515-2-bic`, with 626 codes (0.052%), under the 0.1% limit.

## Rights

The dataset version JSON declares `license: CC0 1.0`
(`rightsIdentifier: CC0-1.0`). Every pinned file has `restricted: false`, and
the access API serves it anonymously through a presigned S3 redirect. The
deposit also contains copyrighted third-party PDFs and a personal flight
reservation that the CC0 dedication cannot meaningfully cover. The recipe
never downloads any non-ABF file. The ABF recordings are the depositor's own
laboratory measurements.

## Scripts

- `download.sh` fetches the version JSON, then checks version 1.0 RELEASED,
  CC0, and the filename, size and MD5 of each pinned id. It fetches the 174
  files by datafile id (`curl -L -C -` with a stall check) and re-validates
  each one by size, MD5 and ABF1 header against its `sources.tsv` row. The
  total is 434,296,320 bytes. It then deletes any `.abf` in the download
  directory that is no longer pinned (the five files dropped in repair 1).
- `build.sh` works from local files only. For each file it re-checks the
  header and gain, copies `lActualAcqLength` int16 codes from
  `lDataSectionPtr*512`, and writes
  `samples/<id>/voltage_clamp_im_i16/<stem>.bin` and
  `index/<id>/samples.jsonl`. Index rows carry min/max, distinct-code count,
  saturated-code count, sha256 and source provenance.
- `verify.sh` re-decodes headers with independent code
  (`scripts/verify_samples.py`) and compares every sample byte-for-byte to
  its ABF data section. It checks the index and manifest totals, and rejects
  constant traces, fewer than 50 distinct codes, one code covering over half
  a trace, more than 0.1% rail codes (|code| >= 32766), identical data
  sections, and any partial overlap between samples (the 64-byte anchor-key
  rule above, in the raw and first-difference domains).
- `discover.sh` documents how the file list was resolved (about 2.6 MB of
  range requests). Its third pass (`discover.py --refine-existing
  --abf-dir`) applies the partial-overlap rule to the full downloaded
  candidates. It is not part of the acceptance path.
- `scripts/abf1.py` holds the ABF1 header parser and selection rule, with a
  synthetic-file self-test that runs at the start of download and build.

## Realized scope

174 samples, 216,601,175 int16 values, 433,202,350 bytes. The median sample
has about 1.2 M values (120 s); the range is 0.6 M to 6.0 M values.
