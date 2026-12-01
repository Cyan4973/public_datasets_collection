# MetaboLights MTBLS13943 GC-EI-MS ion-abundance codes uint16 development

## Outcome

Accepted `metabolights_mtbls13943_agilent_gcms_abundance_codes_u16`. This is the first 16-bit mass-spectrometry ion-abundance family. Mass-spectrum peak intensities already exist at 32 bits (`zenodo_marine_dom_positive_ms1_f32` locally, `zenodo_marine_dom_intensity_f32` downstream), so it is labelled new content in a known modality.

What sets this family apart:
- The instrument class is GC with electron-ionization single-quadrupole detection, unlike the LC-QTOF and FT-MS families.
- The representation is the instrument's own packed 16-bit abundance word, not a float array from mzML.

The only other MetaboLights family, `metabolights_mtbls12824_maxis_centroid_mz_f64`, is a different study, instrument, quantity (m/z) and width.

## Source and rights

- **Study:** EMBL-EBI MetaboLights MTBLS13943, "A defined community of core gut microbiota members promotes cognitive performance in honey bees".
- **Files:** `https://ftp.ebi.ac.uk/pub/databases/metabolights/studies/public/MTBLS13943/FILES/RAW_FILES/<run>.D.zip`. There are 110 Agilent `.D` archives, Last-Modified 2026-02-27.
- **License:** CC0 1.0. `i_Investigation.txt` (Study Identifier `MTBLS13943`) carries `Comment[License]<TAB>CC0 1.0 Universal`. `download.sh` re-fetches the file and fails unless that exact line is present.
- **Instrument:**
  - The assay table names `Agilent 8890 GC` and `Agilent 5977B GC/MSD`.
  - The data.ms header names MS model `5977B`.
  - The scout card's "7890" is wrong; the README records this.
- **Fetch:** one exact HTTP byte range per run, covering only the `<run>.D\data.ms` ZIP member: 622,277,442 bytes in total. Offsets, sizes, CRC32 and archive sizes are pinned in `members.tsv` (sha256 `4e6f4a36…f0e4`).

## Shape and conversion

- **Natural record:** one GC-MS injection, i.e. the full-scan `data.ms` of one `.D` folder. It is a time x m/z chromatogram of 4,019 consecutive, dependent EI scans. This matches accepted per-acquisition spectral stacks such as ChemCam, BATSE, RSTN and 454 SFF.
- **Decoding:**
  - The member is inflated and checked against its CRC32 and size.
  - ChemStation GC/MS v2 scan records are decoded strictly, big-endian.
  - Every abundance word (the second u16 of each pair) is written bit-exact as little-endian uint16.
  - Order is scans in time order, peaks in the stored descending-m/z order.
- **Code semantics:** `abundance = (v & 0x3FFF) * 8**(v >> 14)`.
  - The stored per-scan TIC confirms the decoding.
  - The codes are normalized and monotone in abundance, so they carry magnitude and ordering.
  - Decoded values would need 32 bits (realized maximum 6,171,648).
- **Auxiliary series:** aligned m/z x 20 codes, per-scan pair counts, and retention times in ms. None counts toward acceptance, and none is interleaved with the primary.
- **Exclusions:**
  - Blanks BL-01..03.
  - D-20 and H-14, whose data.ms is zero-filled at the source from 0x480000 and 0x400000 respectively. Their per-scan index is zeroed and their CRC is consistent, so the files were archived that way.
  - The SIM channel `dataSim.ms`, the MassHunter `AcqData/*.bin` files, and the derived mzML files.

## Accepted output

| Item | Value |
|---|---|
| Primary samples | 105 |
| Primary values | 185,185,436 |
| Primary bytes | 370,370,872 |
| Sample size (min / median / max) | 1,690,416 / 1,769,375 / 1,792,670 values |
| Scans per run | 4,019 (18–19 empty) |
| Code range | 10 to 61,206 |
| Distinct codes per run | 18,128–29,243 (median 23,461) |
| Exponent-0 share | 97.57%–99.55% (median 98.94%) |
| Maximum decoded abundance per run | 1,609,728–6,171,648 |
| Acquisitions | 06 Dec 2023 – 10 Dec 2023; all runs method `ScanSIM_Trp_MSTFA_2`, model `5977B`, data name = run |

| Auxiliary series | Size |
|---|---|
| `mass_codes_u16` | 370,370,872 B |
| `scan_pair_counts_u16` | 843,990 B (421,995 values) |
| `scan_retention_ms_u32` | 1,687,980 B |

- Aggregate primary SHA-256 (sample bytes concatenated in run order): `8c1527f097d0391e9868b4ca5d4b36084fd779059f8fb69943dd704e083310b5`.
- Measured breadth (zlsim): OK. The nearest family is `ncbi_geo_gpl5423_scanarray_cdna_scan_u16:scanarray_cy3_scan_u16`, at distance 0.0715.

## Judge checks

- **Gate:** `gate.py` PASS with no warnings.
- **verify.sh:** I re-ran it and it passed in 77 s. Its decoder is independent of the build parser: it walks the trailing scan index and matches the SHA-256 of all 420 sample files, every index field and the manifest totals. build.sh, `build_samples.py` and `verify_samples.py` make no network calls.
- **Own decoder:** a struct decoder I wrote reproduced the primary bytes exactly for A-03, E-09 and H-35.
  - Decoded-sum/TIC lay between 0.99976 and 1.00033 in every non-empty scan.
  - The header's base-peak field disagrees with the argmax pair only by one mantissa unit at the same m/z, which is a rounding difference.
- **Code shape:** sorted distinct codes map to strictly increasing decoded values; 0 codes in A-03 and 1 in I-33 are unnormalized. The top code takes at most about 1.6% of a run (no fill), and all 105 sample hashes are distinct.
- **Redundancy:** zstd -19 compresses runs to 0.70–0.76. Concatenating two runs saves only 0.3%, so the runs are not near-duplicates.
- **Scope probe:** the RAW_FILES listing has 110 runs, which matches 105 kept + 3 blanks + 2 damaged. ZIP central-directory tails show compressed/uncompressed ratios of 0.531 (D-20) and 0.471 (H-14) against 0.811 (A-03), consistent with the documented zero-fill.
- **Rights:** I read the license line and the instrument lines in the downloaded `i_Investigation.txt` myself. No credentials appear in any script, and the samples are from honey bees, so there is no personal data.
- **Novelty:** `novelty.py` with the URL, terms, vocabulary and type/instrument/archive queries found no prior GC-MS or ion-abundance family at any width, and no prior use of this study or source.
- **Wording note (not blocking):** the manifest says decoded abundances "reach ~8.4e6". That is the code's representable maximum (16,383 x 8^3). The realized maximum is 6,171,648.
