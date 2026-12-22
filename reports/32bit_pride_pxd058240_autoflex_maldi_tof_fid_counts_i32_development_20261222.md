# PRIDE PXD058240 autoflex MALDI-TOF raw fid int32 development

## Outcome

Accepted `pride_pxd058240_autoflex_maldi_tof_fid_counts_i32`. It holds raw, uncalibrated time-of-flight ion-detector transients (Bruker flex `fid`) from one Bruker autoflex MALDI-TOF. Each sample is one MALDI target spot: the summed digitizer counts of 10,000 laser shots over 177,152 time bins of 0.2 ns, stored as native little-endian int32.

The local corpus and the downstream corpus have no raw MALDI/TOF digitizer transient at 32 bits. The nearest relatives are:
- TOF digitizer waveforms at 8/16 bits: IMAP IDEX and Stardust CIDA dust-impact spectra.
- 32-bit mass-spectrum abundances: GC-TOF ANDI intensity i32, timsTOF TOF index u32, Orbitrap profile intensity f32.

This is therefore new content in a known modality, not a new modality. Strict v2 measured it as OK (novel).

## Source and rights

- Source: PRIDE Archive project PXD058240, "Novel activity assay for botulotoxin A1 detection using functionalized chips and MALDI mass spectrometry" (Kalaninova, Pompach et al., Expert Rev. Proteomics 2025, doi:10.1080/14789450.2025.2482933). Published 2025-03-21.
- Files: six RAW zips, `BoNTA-{A1688,HcA78,neutravidin}-{buffer,food}.zip`, 178,159,008 bytes in total, served over plain http from `ftp.pride.ebi.ac.uk/pride/data/archive/2025/03/PXD058240/`.
- License: the PRIDE v3 project record states `"license" : "Creative Commons Public Domain (CC0)"`. That project-level license covers all 12 submitted files, including the six RAW zips. `download.sh` re-validates accession, license and instrument on every run.
- Integrity: PRIDE publishes no checksums. Each zip is instead pinned by size, central-directory offset, size, entry count and SHA-256, and fid-member count. Every member passes a CRC-32 check.
- Safety: the material is an in vitro toxin-activity assay (C. botulinum substrate peptide, buffer and dog-food matrices), with no human subjects. Operator and method strings in `acqus` are not emitted.

## Shape and conversion

Each zip holds `<sample>_<replicate>/0_<spot>/1/1Ref/{acqus,fid,pdata/1/1r,...}`. A fid is kept only when its sibling `acqus` matches eight pinned parameters:

| Parameter | Pinned value |
| --- | --- |
| BYTORDA | 0 |
| TD | 177152 |
| DW | 0.2 |
| NoSHOTS | 10000 |
| INSTRUM | `<C71AUTOFLEX>` |
| InstrID | `<8264320.00736>` |
| DIGTYP | 16 |
| DELAY | 32932 |

All 290 fids conform. Each fid is inflated, its length is checked at 4 × 177,152 bytes, and it is written unchanged as LE int32, with no rescaling or offset.

`pdata/1/1r` is byte-identical to `fid` in all 290 spots and is skipped. Parameter files, analysis XML and the results CSVs are excluded.

Four fids are byte-identical copies of the same spot ID re-saved under the next replicate folder 7 to 39 s later:
- HcA78-food 10ngmL_04/N1
- HcA78-food 1ngmL_05/N4
- neutravidin-food 01ngmL_04/M7
- neutravidin-food 1ngmL_06/N4

The first occurrence of each is kept and the copies are listed with `duplicate_of` in `ingest_stats.json`.

## Accepted output

- Series: `autoflex_maldi_tof_fid_counts_i32` (primary, native_numeric, int32 LE)
- Samples: 286 in total. Per zip: A1688-buffer 49, A1688-food 48, HcA78-buffer 48, HcA78-food 48, neutravidin-buffer 47, neutravidin-food 46.
- Values: 50,665,472 (177,152 per sample)
- Bytes: 202,661,888 (708,608 per sample)
- Value range: global min 0 and max 938,812, with no negatives.
- Per-sample baseline: medians run from 216 to 1,410.
- Per-sample maxima: smallest 38,255, median 499,448. 285 of 286 samples exceed 65,535, and 1.17% of all values exceed 32,767.
- AQ_mod: 2 for 283 samples and 1 for 3, with statistically indistinguishable content.
- Aggregate SHA-256 of samples in index order: `02e1914610d7cf390b1d722be5d506cdb57d600e023fd4c3138adf0cc77cf673`

## Judge checks

- **Gate:** `gate.py` passed. I traced its single hollow-width warning (range 2..4643) to the prefix scan: the first value above 10,000 appears at points 22,989 to 70,070. Over full samples, the third byte is non-zero in 0.1 to 1.2% of points and peaks reach 20 bits. The int32 width is native to the Bruker fid format.
- **verify.sh:** I ran it myself and it passed (286 samples, distinct_sha256 = 286, 4 duplicates dropped). Its reader is struct+zlib only, independent of the build's zipfile path, and it byte-compares every sample with the source. `build.sh` contains no network access.
- **Bytes:** I decoded 7 samples across all zips with `struct`.
  - The trace is a plausible summed-shot TOF signal: a baseline of 10^2 to 10^3 counts with sparse tall peaks.
  - The dominant peak sits at point ~166,9xx on the antibody surfaces and ~145,8xx on neutravidin.
  - gcd is 1 and residues mod 4 are uniform, so there is no quantization. The top byte is always 0.
- **Near-duplicates:** replicate spots correlate at about 0.995 but match on at most 0.5% of positions. Joint-LZMA gain is under 1%, so they are natural replicates, not byte near-duplicates.
- **Rights:** I read the downloaded PRIDE v3 `project.json` myself: accession PXD058240, license "Creative Commons Public Domain (CC0)", instrument autoflex. `files.json` lists all six zips as RAW at the pinned sizes.
- **Novelty:** `novelty.py --terms` and `--type/--instrument/--archive` find no MALDI or TOF raw-transient family locally or downstream. The only related registry entries are the blocked MassIVE autoflex attempt (a different dataset, whose retry condition invites PRIDE-hosted material) and the rejected Dataverse MALDI MSI float32 profiles.
  - `novelty.py --url` crashes with "Invalid IPv6 URL" on every input (a tool bug), so I grepped instead: the PRIDE FTP path appears only in other PRIDE projects, with different instruments and quantities.
- **Strict v2:** OK. Nearest is `ia_downloads` at fdist 0.2521, d_bf 2.4%, c_top3 14.95%. gap_pct is 0.04. Redundant, sibling, fill and interleave lists are all empty.
- **Homogeneity:** one ACQMETH value across all samples, identical acquisition parameters, one unit, lattice and process.
