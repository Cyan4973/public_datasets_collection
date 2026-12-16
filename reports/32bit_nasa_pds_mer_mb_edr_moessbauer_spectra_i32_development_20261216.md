# MER MIMOS II Moessbauer EDR spectra int32 development

## Outcome

Accepted `nasa_pds_mer_mb_edr_moessbauer_spectra_i32`. It holds the raw 57Fe Moessbauer count spectra from both Mars Exploration Rovers (Opportunity/MER-1 and Spirit/MER-2), taken from the PDS Geosciences Node EDR volumes. It is the first Moessbauer family at any width, locally or downstream. Strict v2 measured breadth OK: the backscatter series' nearest family has fdist 0.236, the reference series' nearest has fdist 0.343, and there are no clones.

## Source and rights

- Source: PDS Geosciences Node, `mer1-m-mb-2-edr-ops-v1/mer1mb_0xxx` (doi:10.17189/1518979) and `mer2-m-mb-2-edr-ops-v1/mer2mb_0xxx` (doi:10.17189/1518976)
- Selection: every `index/index.tab` row whose PRODUCT_ID type code is `EDR` (full 5-block, 163,840-byte product): 547 MER-1 (sols 2-2893) and 476 MER-2 (sols 2-2062), 1,023 in total
- Excluded: 988 `ED5` block-5-only products. EDR SIS sec. 3.2 states that the block-5 spectrum "is for backup (a copy of data from one of main temperature windows) and contains no new data".
- Pins:
  - metadata SHA-256: index tables `ba179211…` / `8fd00be4…`; volume MD5 manifests `mer1mb_0xxx_260807.md5` `1c77f040…`, `mer2mb_0xxx_260807.md5` `2234bd09…`
  - `sources.tsv` SHA-256 `9e2d79a32171b3d7df4913202303e8b57ec60342fb5e4500bcd01d4e992f916d`
  - per-file MD5 for every `.dat`/`.lbl`
- Download: 167,608,320 `.dat` bytes plus about 22 MB of labels (191,866,787 bytes on disk)
- License: CC0-1.0. The NASA SMD data license makes NASA-led mission data CC0 "unless the data file is marked with a restrictive notice or license". The labels name JPL MIPL as producer, and none of the 1,023 labels carries a restrictive notice.

## Shape and conversion

Each natural record is one EDR readout, a memory dump of the instrument. Readout layout and decoding:

- The two arrays `MOESSBAUER_SPECTRA_1` (6 windows × 5 counters × 512) and `_2` (7 × 5 × 512) are located from each label's `START_BYTE`.
- Values are 3-byte little-endian two's-complement, sign-extended to int32 without remapping.
- Channel 0 (lifetime) is split off as an auxiliary series. Unused all-zero windows are skipped.

The emitted series:

- `mb_backscatter_counts_i32`: all retained counter 1-4 spectra of the readout, as a `[n, 511]` matrix
- `mb_reference_counts_i32`: the counter 5 (internal reference-absorber transmission) spectra, as `[n, 511]`

The reference channel is a separate regime: median relative line depth 0.39 versus 0.064 for backscatter.

Retention:

- Dropped and logged, never patched:
  - spectra with non-positive lifetime but non-zero counts
  - spectra with any negative count
  - spectra with all-zero counts despite a positive lifetime
  - spectra whose maximum exceeds 8 × median + 64 (high-byte memory bit flips)
- A readout whose invalid spectra are at least as many as its valid ones is dropped whole (only `2B133516948`).
- Totals: 86 spectra dropped, 6 products yield no sample, 0 duplicate readouts.

## Accepted output

- Products validated: 1,023; products yielding samples: 1,017
- `mb_backscatter_counts_i32` (primary):
  - 1,017 samples, 10,759,105 values, 43,036,420 bytes
  - median 10,220 values per sample, min 2,044, max 22,484
  - maximum value 291,698; 347,823 values above 65,535
- `mb_reference_counts_i32` (primary):
  - 1,017 samples, 2,688,882 values, 10,755,528 bytes
  - median 2,555 values per sample, min 511
  - maximum value 231,992; 119,918 values above 65,535
- `mb_spectrum_lifetime_i32` (auxiliary): 1,017 samples, 26,317 values, 105,268 bytes
- Primary total: 2,034 samples, 13,447,987 values, 53,791,948 bytes

## Judge checks

- **Gate and verify:** `gate.py` PASS with no warnings. I re-ran `verify.sh` myself: OK, with `dropped_spectra=86` and `corrupted_readouts=1`, matching `build_summary.json`.
- **Independent decode:** my own `int.from_bytes` 3-byte decoder at offsets 11776 and 69632 reproduced the backscatter and reference samples of 5 random products byte-for-byte.
- **Readouts are independent, not cumulative:** I took 14,772 matching window/counter pairs from consecutive readouts of the same integration sequence. For every pair, the variance of the difference spectrum was about mean(cur)+mean(prev). That is independent Poisson noise; continued accumulation would give a variance near mean(cur−prev). Memory is cleared between readouts, so keeping every readout is correct.
- **Value statistics:**
  - Backscatter first-difference variance/mean has median 1.04 (Poisson).
  - All 26,317 primary rows are distinct.
  - No high-byte corruption remains: the worst kept spectrum is at 0.315 of the spike bound.
  - Reference rows show mirrored sextet absorption dips.
- **Width:** the third byte is genuinely used (18% of samples exceed u16). The top byte is always zero, as expected for native 24-bit data stored in int32; `earthscope_ta_hyperion_infrasound_bdf_i32` is the precedent.
- **Known residuals, left as genuine source material:**
  - 77 of 21,055 late-Spirit backscatter rows carry a periodic artifact of about +100 counts every 25 channels.
  - 16 late-Opportunity reference samples are very low-count (values 0-15).
- **Rights:** I opened the NASA license page, and grepped all labels for copyright, license, restrict and proprietary: no hits. No credentials appear in any script.
- **ED5 exclusion:** confirmed in `document/mb_edr_sis.htm`.
- **Novelty:** `novelty.py` found same-host hits only, no term hits, and 0 families of the same type or instrument. Labelled `new_quantity` rather than `new_modality`, because photon-count spectra already exist at other widths.
