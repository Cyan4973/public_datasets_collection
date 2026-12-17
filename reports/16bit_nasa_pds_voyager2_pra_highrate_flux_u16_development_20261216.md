# Voyager 2 PRA high-rate Neptune-encounter flux, uint16: development report

## Outcome

Accepted `nasa_pds_voyager2_pra_highrate_flux_u16` from NASA PDS PPI data set `VG2-N-PRA-2-RDR-HIGHRATE-60MS-V1.0` (volume VG2_9060).

The data come from the Voyager 2 Planetary Radio Astronomy (PRA) receiver in its high-rate mode, which rode the imaging telemetry. The receiver measured two frequencies at once, one sample pair every 138.89 µs, in 60-ms lines of 400 pairs. A 48-s frame holds 400 lines of the 921.6/614.4 kHz pair, then 400 lines of the 614.4/307.2 kHz pair. The archive stores only the calibrated flux density, in millibels, as big-endian uint16.

This is the first PRA material in the corpus and the first 16-bit detected-radio-power family. Comparable detected radio power exists only at 8 bits:
- `radio_dynamic_spectrum`: Parkes UWL, RSTN SRS.
- `plasma_wave_spectral_density`: Voyager 1 PWS spectrum analyzer.

The novelty is therefore new content in a known modality, not a new modality.

## Source and rights

- **Source:** https://pds-ppi.igpp.ucla.edu/data/VG2-N-PRA-2-RDR-HIGHRATE-60MS-V1.0/
- **Frames:** 153 `DATA/C*XXXXX/C*.DAT` frames (1,280,028 bytes each) with detached `.LBL` labels. These are every `/DATA/` row of `INDEX/INDEX.TAB`.
- **Pinning:** each file is pinned in `sources.tsv` by size and by the upstream MD5 from the volume's `CHECKSUMS.TXT`, which is itself size/MD5-pinned.
- **Download:** 195,844,284 DAT bytes + 4,614,480 LBL bytes + 116,617 evidence bytes = 200,575,381 bytes.
- **License:** CC0 1.0. Voyager is a NASA-led mission. The NASA science data license (science.data.nasa.gov/about/license) puts NASA-led mission data under CC0 unless a file is marked with a restrictive notice, and none is.
  - The volume `AAREADME.TXT` has only a liability disclaimer.
  - Its Kluwer copyright notice covers the Space Science Reviews articles under `/DOCUMENT`, which are not fetched.
  - The manifest cites the NASA SMD scientific-information policy, the same basis as the accepted Voyager 1 PWS recipes.

## Shape and conversion

- **Natural record:** one 48-s frame file. Each frame yields two samples.

| series | source field | frequency | layout |
|---|---|---|---|
| `pra_f1_921khz_mb_u16` | `F1_F2_TIME_SERIES` item 1 (bytes 28.., even words) | 921.6 kHz, 200 kHz BW, first 24 s | uint16 LE `[400 lines, 400 samples]` |
| `pra_f4_307khz_mb_u16` | `F3_F4_TIME_SERIES` item 2 (bytes 640028.., odd words) | 307.2 kHz, 200 kHz BW, second 24 s | uint16 LE `[400, 400]` |

- **Conversion:** the archived pairs are de-interleaved and byte-swapped. There is no rescaling, no remapping, and no DN inversion; the archive publishes no DN table or DN product.
- **Not emitted:** the 28-byte header, and the 614.4 kHz F2/F3 copies (a sibling group).
- **Missing values:** `0` is the documented "unavailable data" value and is kept verbatim, so the line layout holds.
- **Emission rule (build and verify):** a channel sample is skipped if zero is at least 50 %, one value is at least 80 %, or there are fewer than 16 distinct values. Nothing was skipped.
- **Uranus volume excluded** (188 frames, 1985-10..1988-07). Its labels state that real-time commands set frequencies and bandwidths other than the header values, and that the true values were never folded into the archive.
- **Width:** each channel uses about 255 levels of one fixed, nonuniform DN-to-millibel table. That means about 8 bits of information, but the values span 1606..7969 mB and both bytes vary. This is the archive's only native representation, like the accepted Cassini CAPS ELS 256-level u16 lattice. It is not a ×256 hollow widening.

## Accepted output

- **Frames:** 153 (1989-05-25T06:58 .. 1989-09-27T17:51, 95 distinct days). Dropped: 0.
- **Primary samples:** 306, 153 per series, each 160,000 values (320,000 bytes).
- **Primary values:** 48,960,000.
- **Primary bytes:** 97,920,000.
- **F1 (921.6 kHz):**
  - Zero fraction 2.1649 % (per-frame maximum 38 %).
  - 254 distinct nonzero levels, 1682..7581 mB.
  - Distinct values per frame: min 36, median 44, max 223.
  - Entropy 4.547 bits per value.
  - Frame medians 3239..3962 mB; the median frame sits at 3946.
  - Strict v2: best_bf 3.72, top op `zl.sparse_num`, gap −1.22 %. Nearest family `physionet_tappy_keystroke_hold_time_u16` at fdist 0.364.
- **F4 (307.2 kHz):**
  - Zero fraction 0.3783 %.
  - 255 distinct nonzero levels, 1606..7969 mB. The top table level 7969 occurs 1,245 times (0.005 %).
  - Distinct values per frame: min 33, median 39, max 216.
  - Entropy 4.381 bits per value.
  - Frame medians 3139..3356 mB.
  - Strict v2: best_bf 3.72, top op `zl.tokenize_numeric`, gap −0.69 %. Nearest family `tr_ood:sff_flowgram_u16` at fdist 0.361.
- **Strict v2 overall:** verdict OK; no redundant series, no sibling clones, no fill warnings.
- **Out-of-range nonzero values:** 0.
- **Content:** most frames are receiver background plus the 2.4 kHz spacecraft power-supply interference, which repeats every 3 samples. Neptune emission is clearly visible in F4 only in C1138856/C1138857 (1989-08-25T02:51) and C1139153 (05:12), near closest approach.
- **Aggregate SHA-256** of the samples in index order: `c184287925a674f5f5ff379d50805d163f24e4a302b5fdf10d0db2075cd21550`

## Judge checks

- **Gate:** `python3 tools/autocollect/gate.py staging/nasa_pds_voyager2_pra_highrate_flux_u16` passes with no warnings.
- **Reproducibility:**
  - I ran `bash staging/.../verify.sh` myself: `verify ok samples=306 bytes=97920000` in 7.7 s.
  - verify.py uses an independent struct decoder, compares bytes, and re-checks DAT MD5s.
  - build.py reads only local files; neither script makes any network call.
- **Bytes:**
  - I decoded F1 and F4 for C1022711, C1138857 and C863405 straight from the big-endian DATs. All match the samples exactly.
  - The pair order (f1 first) matches the label's data-object diagram.
  - Lattice stability: the first and second halves of the encounter share 252/254 (F1) and 248/255 (F4) levels. Values on levels seen in fewer than 10 frames are 0.002 % (F1) and 0.05 % (F4), almost all in the emission frames.
- **Interleave advisory:** the lag-3 warning is physical.
  - Mean |Δ| ratios are about 0.5 at L=3 and L=6 and about 1.0 at every other lag.
  - The i%3 phase means show one low phase. That is the 2.4 kHz interference at 7.2 kHz sampling.
  - F1 lag-2 is about 1.0, so the series is a single component and the pair split is correct.
- **Homogeneity:** I confirmed the Uranus-exclusion text ("real-time commands were issued which set frequencies to values other than those in the MITS header") in the pinned Uranus label. A Neptune label has no such caveat.
- **Rights:** I read the NASA science-data license page and the pinned AAREADME myself. The scripts use no credentials.
- **Novelty:**
  - `novelty.py` crashed on an unrelated malformed corpus URL (a known tool bug), so I re-ran it through a scratch wrapper that skips unparseable URLs.
  - There is no PRA match in recipes, registry or downstream.
  - `--type`, `--instrument` and `--archive` each return 0 matches.
  - The modality exists only at 8 bits.
- **Caveat recorded:** the manifest's semantic text lists Neptunian emission first among the content. The bytes are dominated by receiver background and interference; emission is clear in only about 3 of 153 frames. These are independent, high-entropy noise realizations on one lattice, not near-duplicates, and Strict v2 rates the family distinct from the corpus. The archive's own label NOTE wrongly says "Uranus encounter" (a copy-paste error); `MISSION_PHASE_NAME` is NEPTUNE ENCOUNTER.
