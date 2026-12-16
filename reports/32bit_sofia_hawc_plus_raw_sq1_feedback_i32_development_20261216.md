# SOFIA HAWC+ raw SQ1 feedback int32 development

## Outcome

Accepted `sofia_hawc_plus_raw_sq1_feedback_i32`: the raw per-frame SQUID first-stage (SQ1) feedback readout of HAWC+, the far-infrared camera on the SOFIA airborne observatory. HAWC+ uses transition-edge-sensor (TES) bolometer arrays read out through a SQUID time-division multiplexer.

This is the corpus's first bolometer-array time-ordered readout, locally or downstream. The nearest neighbours are the CTF-275 MEG SQUID int32 channel streams (`openneuro_ds004212_things_meg_ctf_i32`) and the raw astronomical detector frames (`mast_tess_spoc_tpf_raw_cnts_i32`). Both are different material. On the bytes, Strict v2 rates the family STRONG: the nearest family is `census_pums_personal_income_i32` at fdist 0.746, and nothing is a clone.

## Source and rights

- **Source:** the NASA/IPAC Infrared Science Archive (IRSA) SOFIA HAWC+ Level-0 tree, `https://irsa.ipac.caltech.edu/data/SOFIA/HAWC_PLUS/<cycle>/<date_flight>/raw/<rN>/data/si/<date>/`. It is an anonymous HTTPS directory listing.
- **Pinned objects:** 10 `*_IMA_*_HAWA_HWPOpen_RAW.fits` files. `files.tsv` pins the URL, exact size, NAXIS2 and sha256 of each, the sha256 values recorded at the driver's download on 2026-12-16.
- **Download:** 1,331,467,200 bytes.
- **License:** CC0 1.0, per `https://science.data.nasa.gov/about/license`: "Unless the data file is marked with a restrictive notice or license, data that is provided from a NASA-led mission including observations, engineering, calibration, and auxiliary data are licensed as Creative Commons Zero."
  - SOFIA was NASA-led: an 80/20 NASA/DLR partnership, operated from NASA Ames and NASA Armstrong. HAWC+ is a NASA/JPL facility instrument.
  - 19 accepted recipes cite the same page, including the same-host `irsa_spherex_qr3_l2_spectral_image_f32`.
  - The IRSA SOFIA pages themselves carry no license text.
  - `download.sh` and `build.sh` scan every primary and extension header card for restrictive, proprietary, copyright, license, embargo or export-control wording and abort on any hit. There were none.

## Shape and conversion

- **Natural record:** one Level-0 RAW FITS file, i.e. one scan.
- **Decoding:** the parser walks the 2880-byte header blocks; the Configuration IMAGE header alone is about 0.86 MB. It locates the `Timestream` BINTABLE and finds `SQ1Feedback` by TTYPE: TFORM `5248J`, row offset 0, no TSCAL/TZERO, NAXIS1=31949 checked against the TFORM sum.
- **Output:** each row's 20,992-byte slice is byte-swapped to little-endian int32. The sample is frame-major `[NAXIS2, 5248]` (41 mux rows x 128 columns), with no arithmetic.
- **Not emitted:** FluxJumps (`5248I`) and the other 56 Timestream columns.
- **Kept as stored:** the 1,745 empty multiplexer slots (zero share 0.3325), stuck or railed channels, and Flag=3 between-scan frames.
- **Regime:** a single one in every file. INSTMODE=OTFMAP, SCNPATT=Lissajous, SPECTEL1=HAW_A (53 µm), SPECTEL2=HAW_HWP_Open, CHOPPING=F, INSTCFG=TOTAL_INTENSITY, SMPLFREQ=203.252 Hz. CAL, POL, chop-nod (C2N), other bands and other HWP settings are excluded.

## Accepted output

- **Source files:** 10, from 10 flights in 8 observing cycles (OC5N, OC6K, OC7F x2, OC7J, OC8E, OC9D x2, OC9R, OC9W; 2017-10-18 to 2022-09-21).
- **Frames:** 41,400, contiguous at 4.92 ms. F776 has one internal 2,601-frame counter gap.
- **Primary series:** `hawc_band_a_sq1_feedback_i32`, int32 little-endian.
- **Primary samples:** 10.
- **Primary values:** 217,267,200.
- **Primary bytes:** 869,068,800.
- **Sample sizes:**

| Sample | Frames | Values | Bytes |
|---|---|---|---|
| Smallest (F916) | 1,000 | 5,248,000 | 20,992,000 |
| Median | — | 19,417,600 | — |
| Largest (F895) | 8,000 | 41,984,000 | 167,936,000 |

- **Value range:**
  - Rails sit at about ±5.64-5.67e6.
  - Rare excursions, at most 2e-4 of values, reach -16,777,216 = -2^24 and +16,531,456 (both in F776) and 9,633,906 (F656).
  - About 50% of non-zero values exceed 16 bits; about 92% fit in 20 bits.
- **Dynamics:** on live channels, the median absolute frame-to-frame change is 186-252 counts and the 99th percentile is 1,143-1,525.

## Known caveats

- **Sample count.** 10 samples is below the ~20 guidance, but the 1 GB cap binds. Typical band-A scan files are about 561 MB, about 367 MB of SQ1Feedback each. The builder therefore picked short scans. Seven of the 10 are shorter than their EXPTIME (aborted or tail files; for example F441_124 is the 86 MB last file after four 561 MB files of the same AOR). The readout texture matches across files.
- **F776 frame 1250** is a single native readout-card dropout: columns 40-63 of every mux row read -1 for one frame. It is kept as stored.
- **README wording:**
  - It lists the extremes as 9,633,906 and -2^24 and omits the larger +16,531,456 in F776; the manifest has it right.
  - "always read 0" is strictly true except for that one glitch frame.

## Judge checks

- **Gate:** `gate.py staging/sofia_hawc_plus_raw_sq1_feedback_i32` passed with no warnings.
- **Verify:** I ran `verify.sh`; ok in 11.6 s. It checks the source sha256 against the files.tsv pins, independently decodes every frame and byte-compares it to the sample, and checks the index, min/max and zero fraction, the fill limit and the manifest totals.
- **Local-only build:** no network calls in `build.sh`, `verify.sh`, `hawc_raw.py` or `verify_hawc.py`.
- **Timestream columns:** listed all 57 and read the `Flag` column of every file. Flag is 0, or 3 (between scans; 600 frames each in F507, F776 and F895). There are no IV-sweep (Flag=2) frames.
- **Primary headers:** dumped the regime keywords of all 10 files and found them identical, apart from a scan rate of 100 or 200 arcsec/s and one flux-standard target.
- **FrameCounter and Timestamp:** contiguous at 203.25 Hz.
- **Byte statistics (stdlib `array`, all 10 samples):**
  - per-channel classification: zero, constant or live;
  - low-7-bit histogram: uniform, so no packed flux-jump counter;
  - magnitude and top-byte distribution: sign-extended 25-bit feedback, a native honest width;
  - delta quantiles and distinct values per frame;
  - frame-by-frame search, which found the single glitch frame.
- **Rights:** fetched the NASA license page. IRSA's SOFIA pages carry no license text, contrary to the card's claim; the README correctly does not rely on them.
- **Novelty:**
  - `novelty.py --terms` found no SOFIA, HAWC or bolometer family.
  - `--type`, `--instrument` and `--archive` returned 0 matches each.
  - `--url` crashes on a malformed URL in an existing recipe (a tool bug), so I grepped `datasets/` and `attempts/dataset_status.tsv` for the host by hand: only the unrelated SPHEREx image recipe matches.
  - The downstream `transformer/source_data/le-u32` has no matching family.
- **Strict v2 (driver):** STRONG, best_bf 2.58, gap_pct -2.72, nearest fdist 0.746. No redundant series, siblings, fill or interleave warnings.
