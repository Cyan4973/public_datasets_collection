# THEMIS-A SST L1 electron full-distribution compressed counts uint8 development

## Outcome

I accepted `themis_ssl_sst_l1_electron_fdf_compressed_counts_u8`. It holds the native 8-bit onboard log-compressed count codes of the THEMIS-A Solid State Telescope (SST) electron sensors, zVariable `tha_sef_064` of the THEMIS SOC Level-1 daily SST CDFs. Each record is one single-spin (~3 s) accumulation: 64 look directions x 16 energy channels, roughly 25 keV to 1 MeV electrons. There is one primary series and one sample per pinned UTC day.

THEMIS SST is a new source. It is a solid-state-telescope full angle x energy distribution from the THEMIS SSL archive, which no local, staging, registry or downstream family covers. The 8-bit particle-count modality itself already exists (FAST ESA raw counts, POES MEPED compressed codes, IMAP SWE quasi-log codes). Strict v2 measures the family as OK: nearest neighbour is DWD hourly sunshine minutes u8 at fdist 0.344, and FAST ESA and POES MEPED are not near.

## Source and rights

- Source: UC Berkeley SSL THEMIS data server, `https://themis.ssl.berkeley.edu/data/themis/tha/l1/sst/YYYY/tha_l1_sst_YYYYMMDD_v01.cdf`. Access is anonymous HTTPS with range requests.
- 36 days are pinned in `sources.tsv` with whole-file size, Apache ETag, Last-Modified, record counts and the SHA-256 of the decoded `tha_sef_064` bytes. `scripts/themis_sst.py` enforces the SHA-256 of `sources.tsv` itself (`5f212c84…`).
- Every ranged GET must return HTTP 206 with the exact `Content-Range` and the pinned ETag. One complete control file, 2017-01-08 (27,073,118 bytes), is fetched whole for a cross-check.
- License: CC0 1.0.
  - The NASA Science Data license page states that data from NASA-led missions are CC0 unless a restrictive notice is present.
  - The SPASE record `THEMIS/A/SST/PT3S` gives CC0-1.0 for "all publicly available NASA Heliophysics data products".
  - The DataCite record for DOI 10.48322/99yq-8g75 (THEMIS-A SST) has rightsIdentifier `cc0-1.0`. That DOI covers the derived SST product of the same instrument; the L1 files have no DOI of their own.
- In-file and team notices are not restrictive:
  - `Rules_of_use` reads "Open Data for Scientific Use", as in the accepted FAST ESA recipe.
  - The THEMIS "Data Policy and Credits" page asks for an acknowledgement and recommends consulting the PI.
  - The manifest citation carries the acknowledgement text.

## Shape and conversion

The reader is a pure-stdlib CDF v3 reader for NETWORK encoding. It walks CDR -> GDR -> zVDR chain -> VXR tree, including every entry, `VXRnext` chains and child VXRs, down to plain VVR leaves. Each file is checked for:

- identity attributes;
- `tha_sef_064` as CDF_UINT1 `[64,16]`, uncompressed (CPR -1), FILLVAL 255, UNITS `Ccounts`;
- aligned scalar support variables `_nspins`, `_atten`, `_config` and `_time`.

The stored bytes of kept records are copied unchanged in record x angle x energy order, energy fastest. There is no decompression, remap or widening.

The record policy keeps one instrument regime only:

- 2014-04..2025-12, when `atten` = 5 in every record;
- `nspins` = 1, which drops 64-spin accumulations holding about 64x the counts;
- `config` = 21761.

Records holding the FILLVAL code 255 are dropped whole. In practice 255 behaves as a saturated top code and always appears next to codes of 140-250.

Days were selected deterministically by `discover.py`. There are 36 targets spread evenly over the era, and for each the first nearby day is kept that is listed, passes all checks, has at least 10,000 policy records and has an estimated zero fraction of at most 0.75. This leans toward magnetotail and dawn/dusk seasons, and the README documents the bias.

The `CATDESC` "Ion FDF compressed counts" sits on every SST data variable (sef, sif, ser, sir, seb) in the control file, so it is a master-CDF copy-paste. `sef` is the electron full distribution.

## Accepted output

- Days pinned: 36 (2014-05-30 .. 2025-11-02, 2-4 per year, all 12 years 2014-2025); days skipped: 0
- Source records: 645,927; kept: 638,775
- Dropped: 7,134 (`nspins` != 1), 0 (attenuator), 0 (config), 18 (code 255; 528 values of 255)
- Primary samples: 36
- Primary values = bytes: 654,105,600
- Sample size: minimum 10,528,768, median 17,853,440, maximum 27,352,064 values
- Per-sample zero fraction 0.451-0.749 (value-weighted 0.643); max code 239; 76-119 distinct codes per sample; no 255
- Aggregate SHA-256 over the per-sample SHA-256 list in index order: `8c7d913581d5b8723c30365634a5f81f13cde72cb6c78a06e1c5d9acb47dfd14`
- Strict v2: OK. best_bf 6.10, top op `zl.sparse_num`, gap -0.64%, mode_share 0.725. Nearest is `tr_ood:sunshine_minutes_u8` (fdist 0.344, d_bf 0.69). No redundant, sibling, fill or interleave warnings.

## Judge checks

- **Mechanics.** `gate.py` passes with no warnings: 36 samples, 654,105,600 primary bytes, median 17,853,440 values, width 8.
- **Reproducibility.** I re-ran `verify.sh` myself: exit 0 in 17.8 s.
  - The selftest passed.
  - All 36 days were re-derived by the independent walker and byte-compared, and every index field was recomputed.
  - The skip list is empty, all twelve years are present and the manifest totals match.
  - Control day 20170108 decodes identically from the whole file and from the ranges.
  - `build.sh` and `verify.sh` read only `.data/downloads`. Network access is only in `download.sh` (curl) and the authoring-only `discover.py`.
- **Bytes.** I used stdlib Python on 5 samples spanning 2014-2025.
  - The histogram decays monotonically with step-ups at codes 16 and 24, the signature of a log-compression code.
  - Energy channel 0 has the highest mean, decaying to about 0 at channel 11, with a separate high-energy group in channels 12-15.
  - Zero fraction is near-uniform across all 64 look directions, so no dead angles.
  - Every inspected sample has all-distinct records, 0 consecutive duplicates and 0 all-zero records.
  - uint8 is the native width.
- **Conversion.** Native stored values, with whole-record drops that are counted per sample. The "Ion" CATDESC is a copy-paste, confirmed across all SST variables in the control file.
- **Rights.** I opened the downloaded NASA license page, SPASE record and DataCite JSON, and fetched the THEMIS roadrules page myself. CC0 is stated and the notices are not restrictive. No credentials and no personal data.
- **Novelty.**
  - `novelty.py` with the SSL host URL finds no URL matches. Passing the full https URL crashes the tool with an "Invalid IPv6 URL" error, which is a tool issue.
  - `themis` matches only the unrelated Mars Odyssey IR mosaic.
  - The type, instrument and archive breadth keys match 0 families.
  - The vocabulary shows the 8-bit particle-count modality already exists, so the label is `new_source`, not `new_modality`.
- **Homogeneity.** One variable, layout, compression code, attenuator state, configuration and accumulation length.
- **Volume.**
  - 36 natural day samples, 654 MB, under the 1 GB cap.
  - The download is close to the kept bytes, roughly 43% of the whole files.
  - Remaining caveat: content-based day selection (estimated zero fraction at most 0.75) excludes the sparsest dayside-apogee days. It is documented, deterministic and acceptable.
