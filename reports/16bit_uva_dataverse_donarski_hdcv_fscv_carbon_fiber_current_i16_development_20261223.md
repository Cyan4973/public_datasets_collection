# UVA Dataverse Donarski HDCV fast-scan cyclic voltammetry current int16 development

## Outcome

Accepted `uva_dataverse_donarski_hdcv_fscv_carbon_fiber_current_i16`: raw fast-scan cyclic voltammetry (FSCV) recordings from the University of Virginia Dataverse deposit doi:10.18130/V3/CSSH1Y (Donarski, 2026, version 1.0). The signal is carbon-fibre microelectrode working-electrode current sampled at 100 kHz under a -0.4 to +1.3 V triangle at 400 V/s, repeated every 100 ms (850 points per scan).

This is the first electrochemical voltammetry family in the corpus at any width, locally or downstream. The nearest families are a different process:
- whole-cell voltage-clamp current (`dataverse_yiqibu_voltage_clamp_current_i16`);
- extracellular ephys (`zenodo_open_ephys_continuous_i16`, Strict v2 nearest, fdist 0.343);
- nanopore ionic current;
- battery EIS spectra.

## Source and rights

- Source: UVA Libra Dataverse, doi:10.18130/V3/CSSH1Y, version 1.0, RELEASED 2026-03-06.
- Holdings: 659 files, of which 574 are `.hdcv` raw recordings totalling 1,815,634,170 bytes.
- License: CC0 1.0. The license is set at dataset-version level (`latestVersion.license.rightsIdentifier = "CC0-1.0"`, SPDX), with no `termsOfUse`, 0 restricted files and no embargo.
- Access: anonymous `GET /api/access/datafile/<id>`.
- Pins: `download.sh` re-checks the DOI, title, version 1.0 RELEASED and CC0. It also checks each pinned file's size, Dataverse MD5, label and unrestricted status, then the HDCV structure, gain-1000 config and scan count.

## Shape and conversion

The HDCV format is big-endian LabVIEW flattened data. It has no public specification; the layout was reverse-engineered. Its parts, in order:
- a preamble `9990, 65`;
- a u32-length INI config block;
- three 10,000-point waveforms: the applied triangle with attribute `RealPoints = 850`, then two all-zero waveforms;
- a dims triple `(n_scans, 1, 850)`;
- `n_scans × 850` float32 current values in nA, running exactly to EOF.

The parser requires a unique dims triple whose payload ends at EOF.

Selection:
- Only files with SampRate 100000, CVF 10, a -0.4/1.3 V triangle at 400 V/s, 850 points per scan, one analog input and Analog-in-0 gain 1000 are kept: 511 of the 574 files.
- The 63 gain-200 files use a 0.0644 nA lattice and are excluded.
- From each of the 16 experiment-day directories, an evenly spaced subset in label order is taken under a 25 MB budget.

Conversion:
- The float32 values are an exact image of 16-bit DAQ codes through the card's cubic scaling polynomial. A per-file affine fit leaves a smooth cubic residual of up to 0.011 code.
- One polynomial is pinned for the whole dataset: `current_nA = 0.07110841831474085 + 0.3222329302722376·code − 4.9235537379052435e-12·code² + 2.713123882687501e-15·code³`.
- Each distinct value is inverted by Newton iteration and rounded to the nearest code. The residual must be under 0.01 code and the value→code map must be strictly increasing.
- Codes are absolute and consistent across files, up to at most one dataset-wide offset from the raw ADC word.
- Output is little-endian int16, one sample per acquisition run, scans in stored scan-major order.
- The applied waveform and config text are not emitted.

## Accepted output

- Pinned source files: 192 (363,086,436 download bytes), 16 directories, 6 No-Tissue flow-cell runs, 186 slice runs
- Scans: 99,825 × 850 points
- Primary samples: 192
- Primary values: 84,851,250
- Primary bytes: 169,702,500
- Minimum sample: 14,450 values; median 255,000; maximum 2,040,000
- Code range: −14,514..15,293; distinct codes per file 4,945–22,576
- Worst pinned-polynomial residual: 0.00076 code, which is float32 rounding
- Per-file linear slope: 0.32223296–0.32223330 nA per code
- Aggregate SHA-256: `bc953032f58f65c88c4893cdf04bb451a3b749da096309d292cee430d06725f1`
- Strict v2: OK. best_bf 4.37 (`zl.range_pack`), nearest fdist 0.343 (`zenodo_open_ephys_continuous_i16`), gap_pct −5.86, mode share 0.28%, no redundant, sibling, fill or interleave flags.

## Judge checks

- **Gate:** `gate.py` passed with no warnings.
- **Verify:** `verify.sh` was re-run and succeeded with the same sha256, per-file free-cubic drift 0.00000 code against the pinned polynomial, and matching manifest totals. The parser self-test passes standalone. `build.sh` reads only `.data/downloads`.
- **Bytes** (stdlib `struct`/`array`, 5 spread files plus the 9 extreme-span files):
  - The source values sit on a 0.32223 nA lattice; distinct-value gaps are whole steps within 0.0007 code.
  - Each scan traces a cyclic voltammogram: about −1215 codes (−390 nA) at the −0.4 V hold, up to the anodic vertex, then back.
  - Scan-to-scan mean absolute difference is about 2.5 codes; low-byte entropy is about 7.97 bits.
  - The 20251111 session shows a background about 3× larger on the same lattice, with no clipping: the extreme codes occur 1–2 times each.
- **Duplicates:** hashing all 99,825 scans found no duplicate within or across files, and all 192 sample hashes are distinct, so there are no cropped or copied re-saves.
- **Rights:** the Dataverse JSON was re-fetched live: CC0-1.0, version 1.0 RELEASED, 659 files with 0 restricted, no termsOfUse. No credentials appear in the scripts, and no personal data is emitted (the config text with the experimenter name is skipped).
- **Novelty:**
  - `novelty.py --terms` (voltammetry, fscv, hdcv, dopamine, carbon-fiber, amperometry, CSSH1Y, donarski) found nothing beyond this candidate's own staging recipe and ledger row.
  - `--type fast_scan_cyclic_voltammetry_current` and `--instrument "UNC HDCV"` each return 0. `--archive uva_libra_dataverse` matches only the LoRaWAN recipe, which is a different DOI (V3/RFTICK).
  - `novelty.py --url` crashed on a malformed URL elsewhere in the corpus. This is a tool bug unrelated to this candidate, so the host and DOI were grepped by hand across `datasets/` and `staging/` manifests.
- **Homogeneity:** one quantity, one gain lattice and one waveform config, enforced per file in download, build and verify.
