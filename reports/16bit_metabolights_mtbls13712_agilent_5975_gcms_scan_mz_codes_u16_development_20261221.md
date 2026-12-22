# MetaboLights MTBLS13712 GC-EI-MS centroid m/z words uint16 development

## Outcome

Accepted `metabolights_mtbls13712_agilent_5975_gcms_scan_mz_codes_u16`.

- **What it is:** the first 16-bit mass-spectrum peak-position family. Each sample holds the instrument-native ChemStation m/z words (m/z x 20) of every ion detected in every electron-impact full scan of one GC-MS injection.
- **Novelty label:** centroid m/z arrays already exist at 64 bits (`metabolights_mtbls12824_maxis_centroid_mz_f64`, LC-QTOF float64 from mzML). Peak positions also appear at 32 bits as TOF indices (`pride_pxd087434_timstof_ms1_tof_index_u32`). So the family is labelled new content in a known modality; the manifest's `new_quantity` overstates it.

What sets this family apart:

- The values are unit-resolution quadrupole centroids on a 0.05-Th integer lattice. They are strictly descending within each scan and cluster near nominal masses, with a chemistry-dependent mass-defect offset.
- Strict v2 finds nothing comparable at 16 bits: the nearest family is at fdist 0.98, and the production model gap is -21%.

**Relation to MTBLS13943.** `metabolights_mtbls13943_agilent_gcms_abundance_codes_u16` stores the same kind of word as an *auxiliary* series.

- Its judge labelled the word alignment metadata next to that recipe's abundance primary. That was a per-recipe design choice, not a ruling that m/z words cannot be primary.
- The corpus already treats MS peak positions as primary measurements (MTBLS12824, PXD077146, PXD087434).
- This recipe uses a different study, different files and a different instrument generation.
- It deliberately does not emit the abundance words, which would be a format clone of the 13943 primary.
- Promoting the 13943 auxiliary mass codes to primary later would likely make it a clone of this family.

## Source and rights

- **Study:** EMBL-EBI MetaboLights MTBLS13712, "Cuticular hydrocarbon profiles of Formica sanguinea and their Formica fusca slaves over the colony development".
- **Files:** `https://ftp.ebi.ac.uk/pub/databases/metabolights/studies/public/MTBLS13712/FILES/RAW_FILES/<run>.zip`. There are 342 archives: 333 `TW*` experimental runs and 9 `STDH*` alkane standards. The standards are excluded.
- **License:** CC0 1.0. `i_Investigation.txt` carries `Comment[License]<TAB>CC0 1.0 Universal`. `download.sh` re-fetches it and fails unless that line is present, the Study Identifier is MTBLS13712, and the Study Design Type lists `Agilent 6890 GC` and `Agilent 5975 MSD`.
- **Fetch:**
  - One exact HTTP byte range per run, covering only the `<run>.D/DATA.MS` ZIP member: 570,229,493 bytes in total (790,099,456 bytes inflated).
  - Offsets, sizes, CRC32, member name and archive size are pinned in `members.tsv` (sha256 `e1bd5991…6eab`).
  - HTTPS is tried first, with a plain-HTTP fallback for proxy CONNECT 503s. Integrity rests on Content-Range, CRC32 and the strict decode.

## Shape and conversion

- **Natural record:** one GC-MS injection, i.e. the full-scan `DATA.MS` of one run: 8,473 consecutive EI scans at about 0.38 s spacing, scanning m/z 40–600.
- **Decoding:**
  - Raw DEFLATE inflate with a CRC32 and size check.
  - The big-endian ChemStation 'GC / MS DATA FILE' structure is decoded strictly. Header offsets are re-checked per run: data start from 0x10A, scan count from 0x116, index start from 0x104.
  - Every record must consume exactly 14 + 2·npairs words, with fixed header and trailer words.
  - Retention times must strictly increase.
  - m/z words must strictly descend within each scan and stay within 800..12000.
  - The decoded abundance sum must match the stored TIC within 1%.
  - The scan chain must end at the index start, both N×12-byte index tables must agree, and only zero padding (under 512 bytes) may follow.
- **Primary:** the first u16 of each (mass, abundance) pair, emitted bit-exact as little-endian uint16. Order is scans in time order, then peaks in the stored descending m/z order. m/z = v / 20.
- **Not emitted:** the abundance words, which are decoded only to validate the pair framing against the TIC.
- **Auxiliary series:** `scan_pair_counts_u16` (npairs per scan, including empty scans) and `scan_retention_ms_u32`.
- **Excluded:** the 9 STDH alkane-standard injections, the other archive members, and the derived mzML files.

## Accepted output

| Item | Value |
|---|---|
| Primary samples | 333 |
| Primary values | 160,343,392 |
| Primary bytes | 320,686,784 |
| Sample size (min / median / max) | 69,154 / 420,032 / 1,773,508 values |
| Scans per run | 8,473 (224 empty scans in total, at most 124 in one run) |
| Code range | 800 to 12,000 (m/z 40.0–600.0) |
| Distinct codes per run (min / median / max) | 699 / 2,109 / 4,790 |
| Share of codes with mod 20 in {0, 18, 2} | 51.4%–93.9% (median 86.2%) |
| xz -6 ratio (12 spread runs) | 3.24–3.98x |
| Acquisitions | 2018–2022; all runs method `TH_STD_AUTO`, model `MSD`, data name = run |

| Auxiliary series | Size |
|---|---|
| `scan_pair_counts_u16` | 5,643,018 B (2,821,509 values) |
| `scan_retention_ms_u32` | 11,286,036 B |

- Aggregate primary SHA-256 (sample bytes concatenated in `members.tsv` order, TW003 … TW472): `33de5df07852fdb015aaa13b9e676fb7d95f951a67e1530ba94f7595d87579f5`.
- Measured breadth (Strict v2): STRONG.
  - Nearest family: `covertype_uci:cov_col_06`, at fdist 0.9808.
  - Other measures: best_bf 3.35, top op `zl.divide_by_gcd`, gap_pct -21.08, mode share 5.2%.
  - No redundant, sibling, fill or interleave flags.

## Judge checks

- **Gate:** `gate.py` PASS with no warnings.
- **verify.sh:** I re-ran it and it passed in 81 s. Its decoder is independent of the build parser: it walks index table 1 rather than the length chain, and matches the SHA-256 of all 999 sample files, every index field and the manifest totals. build.sh, `build_samples.py` and `verify_samples.py` make no network calls.
- **Own decoder:** a struct decoder I wrote (length-chain walk) reproduced the primary bytes exactly for TW003, TW108 (largest) and TW322 (smallest).
  - Decoded-abundance/TIC lay between 0.9957 and 1.0000.
  - The stored base-peak m/z equals the argmax pair in 8473/8473, 8472/8473 and 8365/8373 non-empty scans.
- **Value semantics:** frequent codes 880, 820 and 4140 (m/z 44, 41 and 207: CO2, hydrocarbon fragment, siloxane column bleed) are physically plausible.
  - The hydrocarbon-rich TW108 shifts mod 20 toward 2/4/6/8, the expected positive mass defect of long-chain alkanes.
  - Within-scan deltas are mostly 20/18/22, then 40/42/38.
- **Redundancy:** all 333 sample hashes and value counts differ, and no base run appears with and without an `a` suffix. Joint xz of consecutive runs saves only 0.6–2.6%, so the runs are not near-duplicates.
- **Homogeneity:** one instrument, one method and one lattice. All runs have 8473 scans and the same retention-time window. Two operators and five calendar years introduce only natural chemistry-driven spread.
- **Rights:** I read the license, study-identifier and instrument lines in the downloaded `i_Investigation.txt` myself. No credentials appear in any script. The material is ant cuticle extracts, so there are no human subjects.
  - Non-blocking: the DATA.MS operator first name (in the public upstream header) is copied into the gitignored local `filtered/run_stats.json`. It never reaches a sample.
- **Novelty:** the repo `novelty.py` crashes on an unrelated recipe URL ('Invalid IPv6 URL'), so I ran a patched copy in /tmp with the URL, terms, vocabulary and type/instrument/archive queries.
  - There is no prior use of MTBLS13712.
  - `mass_spectrum_peak_mz` exists only at 64 bits.
  - The only same-format family (MTBLS13943) emits this word as auxiliary only.
- **Documentation notes (not blocking):**
  - The ISA assay table says scan m/z range 40–1000, while acqmeth.txt and every observed word say 40–600. The README records this, and the decoder enforces 40–600.
  - The manifest's `novelty_kind = "new_quantity"` should read new_content_same_modality.
