# MINFLUX kinesin localisation x,y float64 development

## Outcome

Accepted `bia_sbiad608_minflux_kinesin_localization_xy_f64` from BioImage Archive
study S-BIAD608 (Deguchi et al., *Direct observation of motor protein stepping in
living cells using MINFLUX*, Science 2023).

This is the first single-molecule localisation-microscopy family in the corpus.
Each value is a MINFLUX maximum-likelihood position estimate of one fluorophore
on a HaloTag-labelled kinesin-1 motor. Consecutive values show nm-scale stepping
on a µm-scale field offset. The corpus already has 64-bit coordinate trajectories
(vehicle ECEF, vessel lon/lat), so the novelty is labelled `new_source`, not
`new_modality`. The measured zlsim breadth is OK: the nearest family,
`tern_ozflux_l3_eddy_covariance_fluxes_f64`, sits at 0.0617, with 12.6%
compression loss.

## Source and rights

- Source: EMBL-EBI BioStudies FIRE storage,
  `https://ftp.ebi.ac.uk/biostudies/fire/S-BIAD/608/S-BIAD608/Files/Astra_upload_files/`
- Set zips (size, SHA-256):
  - `06_FullLength.zip`: 125,764,435 B, `863ab41a…7ed9`
  - `07_K560N_U2OS.zip`: 1,293,711,355 B, `3ac1821b…1e33`
  - `08_K560N_neuron.zip`: 91,107,697 B, `9c088a01…7c61`
  - `09_K560C_U2OS_8nm_steps.zip`: 39,160,622 B, `cb8b31c5…87c4`
- Download total: 1,549,744,109 bytes. The study JSON and the 2-D live file
  list are fetched for scope and license evidence.
- License: CC0 1.0. The study-section attribute `License: CC0` appears in
  `S-BIAD608.json` and in `https://www.ebi.ac.uk/biostudies/api/v1/studies/S-BIAD608`
  (released 2023-04-30). `download.sh` re-checks the accession, license and
  title on every run.
- No personal data: the cells are the U2OS cell line and primary mouse neurons.

## Shape and conversion

- Natural record: one Imspector `.npy` acquisition export. One sample holds the
  interleaved `[x0, y0, x1, y1, …]` little-endian IEEE-754 float64 values
  (metres) of that file's valid localisations, in acquisition order.
- Scope: the study component "2D tracking in living cells", 187 npy files in
  total:
  - 06 full-length KIF5B in U2OS: 10 files
  - 07 K560N in U2OS: 160 files (30 in the 2021 schema, 130 in the 2022 schema)
  - 08 K560N in mouse neurons: 9 files
  - 09 K560C in U2OS: 8 files
- Excluded as other regimes: motor-PAINT fixed-cell sets 01–05, 3-D sets 10–12,
  `_sml.mat` tables and confocal TIFFs.
- Decoding: the zip members (Deflate) are streamed and never extracted. The npy
  header is parsed with `ast.literal_eval`, and field offsets come from each
  file's own nested `descr`, so the 2021 (718 B, no `lnc`, `tic` u4) and 2022
  (830 B) Imspector schemas go through the same code.
- Kept field: `itr[3].loc[0:2]`, copied bit-exactly. z is asserted to be 0.0
  and dropped. `itr[3].itr == 3` is asserted for every record.
- Filtering: records with `vld == False` are dropped. These are failed attempts
  with NaN positions, or CFR-filter rejections (`cfr > 0.9`, `sta = 4098`).
  The 2022 exporter keeps only valid records, so the same population is kept
  in both schemas.
- Not emitted: `tim`/`tic` (widened integer clock), `tid`, efo/efc/cfr/dcr
  diagnostics and iterations 0–2.

## Accepted output

- Source npy files validated: 187 (10,852,008 records, 318,208 track ids)
- Files dropped: 0
- Primary samples: 187
- Valid localisations: 7,962,339
- Primary values: 15,924,678
- Primary bytes: 127,397,424
- Values per sample: minimum 5,346, median 58,672, maximum 445,778
- Value range: −8.881e-06 to 9.165e-06 m
- Aggregate SHA-256 of the samples, concatenated in index order:
  `965d841250e1733980df382f2241c7ccbdde4bd11a7c79d89ae519abfdcae1ea`

## Judge checks

- **Gate:** `gate.py` passes with no warnings.
- **verify.sh:** my own run passes. It re-derives every sample with a separate
  parser and byte-compares it, then checks counts, finiteness, |v| < 1e-3 m,
  that x and y are not constant, the stored-dtype min/max, sha256 and the
  manifest totals.
- **Separate decode:** I wrote my own decoder (full member read, own descr walk)
  and ran it on five members from sets 06, 07 (both schemas) and 09. All five
  are byte-identical to the samples.
  - `loc == lnc` in 2022 files, so `loc` carries no correction and means the
    same in both schemas.
  - `tim` is strictly increasing.
- **Byte statistics** (11 samples):
  - median step 2.3–3.3 nm, p99 step 0.5–4 µm
  - 99.5–99.98% of values are distinct
  - 0% round-trip exactly through float32, and all low-mantissa byte values
    occur, so the float64 width is genuine
  - the 187 sample hashes are unique, and the mode share is 0.0004
- **Rights:** I checked the CC0 attribute in both the FTP JSON and the live API.
  No credentials appear in any script, and `build.sh` uses local files only.
- **Novelty:** `novelty.py` found no MINFLUX, kinesin, SMLM or particle-tracking
  family in recipes, registry, ledger or downstream. `--type`/`--instrument`/
  `--archive` returned 0/0/0.
- **Known trade-off:** the recipe keeps about 8% of the download, because Deflate
  members must be read in full and each record keeps 16 of its 718–830 bytes.
  That is acceptable: 127 MB of genuine signal is kept, and the official deposit
  is offered only as these zips.
