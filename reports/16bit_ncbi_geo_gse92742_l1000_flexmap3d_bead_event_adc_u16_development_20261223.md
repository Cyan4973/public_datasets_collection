# GEO GSE92742 LINCS L1000 Luminex FLEXMAP 3D bead-event ADC uint16 development

## Outcome

Accepted `ncbi_geo_gse92742_l1000_flexmap3d_bead_event_adc_u16`. It holds the raw per-bead list-mode events of the LINCS L1000 assay (Broad Institute Connectivity Map, Phase I), as recorded by Luminex FLEXMAP 3D xMAP bead-array readers. Each well yields two event-aligned primary series:

- `cl1_classification_adc_u16`: the CL1 classification-dye fluorescence (FCS parameter P7).
- `rp1att_reporter_adc_u16`: the RP1ATT attenuated-reporter (phycoerythrin) fluorescence (FCS parameter P6).

Both are native 15-bit ADC parameters ($PnR = 32768), stored losslessly as little-endian uint16.

This is the first Luminex/xMAP bead-reader family and the first L1000 material in the corpus. The only other cytometry family is `zenodo_metaclean_fcs_u32`: a 32-bit, 64-channel conventional flow cytometer, wired downstream as an interleaved OOD table. Novelty kind: `new_source`. Per-event cytometry fluorescence already exists at 32-bit, so this is not labelled a new modality.

## Source and rights

- Source: NCBI GEO GSE92742, `GSE92742_Broad_LINCS_Level1_LXB_n1403502.tar.gz`. It is 1,305,567,214,133 bytes (Last-Modified 2016-12-28), one gzip member holding 1,403,502 LXB files.
- Fetched scope: bytes 0..671,088,639 (640 MiB), in 64 MiB ranged windows. Each window must return 206 with an exact Content-Range; an HTTP 200 full-body response is refused.
- Prefix pins:
  - full prefix sha256: `2905c4ac52a43e5f64e6328706d84ec13b6103e581fc23a57fe199080bdd8782`
  - first 4 MiB sha256: `728a2cd0f5fb33790fe4d6227858f9067f90d644b0eeee014c60a4ef933e6cd3`
- `GSE92742_Broad_LINCS_inst_info.txt.gz` is SHA-512 checked against the submitter's `GSE92742_SHA512SUMS.txt.gz`. It is used for index annotation only.
- License: NCBI public data (`LicenseRef-NCBI-Public-Data`), the same basis as the six accepted `ncbi_geo_*` recipes.
  - README.ftp on the same host: "ALL DATA HERE IS PUBLIC, NON-SENSITIVE, UNRESTRICTED SCIENTIFIC DATA SHARING AMONG SCIENTIFIC COMMUNITIES". The sentence is checked on every download.
  - GEO disclaimer: "NCBI itself places no restrictions on the use or distribution of the data".
  - The GSE92742 series record (public since 2017-03-03, NIH LINCS program) carries no reuse restriction.
  - The Broad CLUE portal (academic-use terms) is never contacted.
- Citation: GEO GSE92742; Subramanian et al., Cell 171:1437-1452 (2017).

## Shape and conversion

Each natural record is one LXB file: one FLEXMAP 3D acquisition of one 384-well-plate well. It is an FCS 3.0 list-mode file with 11 uint32 parameters per event (RID, DDG, DBL, DD, RP1, RP1ATT, CL1, CL2, CL3, Aux1, TIME).

The build:

1. Stream-decompresses the prefix and walks tar headers with checksums checked.
2. Parses the FCS HEADER and TEXT, and requires all of:
   - `$DATATYPE=I`, `$MODE=L`, `$BYTEORD=1,2,3,4`, `$CYT=NextGen`
   - the exact 11 parameter names, every `$PnB=32`
   - `$P6R=$P7R=32768`
   - DATA length = `$TOT`×44
3. Takes columns P7 and P6 in acquisition order.
4. Asserts every value is < 32768 (any violation is fatal), then narrows to uint16.

All events are kept, including unclassified (RID 0) and doublet-flagged beads. The partial trailing tar member is dropped.

Excluded columns:

- RP1: range 2^30, values above 65535.
- DD: near-uniform.
- CL2/CL3: sibling classification channels.
- RID, DDG/DBL: label and flags.
- Aux1, TIME: auxiliary channels.

The degenerate-well policy excludes a well when any of these holds: TOT < 10,000; one value ≥ 80% of a column; fewer than 256 distinct CL1 or 32 distinct RP1ATT values; a constant column. No well was excluded.

## Accepted output

- Complete LXB members in the prefix: 719. Structurally skipped: 0. Degenerate: 0.
- Decompressed prefix: 1,700,157,114 bytes.
- Partial trailing member dropped: `CPC001_HA1E_24H_X1_B3_DUO52HI53LO_E02.lxb`.
- Plates (10 replicates, 3 cell lines):
  - ASG001 MCF7 24H X1 (60) and 6H X2 (16)
  - ASG001 PC3 24H X2/X4/X5 (16/23/27) and 6H X3/X4 (16/19)
  - CPC001 HA1E 24H X1/X2/X3 (181/179/182)
- Scanners: 5 FLEXMAP 3D serials.
- Wells: 556 trt_cp and 163 ctl_vehicle.
- Samples: 719 per series (1,438 in total).
- Events per series: 38,355,984. Per well: minimum 10,152, median 55,152, maximum 68,004.
- Bytes: 76,711,968 per series, 153,423,936 in total.
- CL1: global max 32,638; 53.4% of values > 255 and 8.8% > 4095. Aggregate sha256 `23f6ea42e2620ecf82c6b5169ed15dade5fae66e43473b17f6997d2e3665a1b1`.
- RP1ATT: global max 30,906; 0.47% of values > 255. Aggregate sha256 `b936296069d8df6acd4db33e005b3016e98fc03d2921d6ece4e140172c6f1072`.
- Strict v2: OK.
  - CL1: best_bf 1.46, gap -2.85%. Nearest is `ncbi_geo_mm285_methylation_idat_mean_u16:mm285_grn` at fdist 0.201 (d_bf 11.9%).
  - RP1ATT: best_bf 2.47, gap -0.03%. Nearest is `nasa_pds_msl_chemin_etr_raw_ccd_frame_u16` at fdist 0.156 (d_bf 0.06%, c_top3 0.8%), so it is not a clone but close.
  - No redundant series, sibling clones, fill or interleave warnings.

## Judge checks

- **Gate:** ran `gate.py`. PASS, no warnings.
- **verify.sh:** ran it myself. verify=ok: 719 wells re-decoded by the independent tarfile-based verifier and matched byte for byte; index statistics, archive order and manifest totals rechecked.
- **build.sh:** reads only local files; no network code in the build or verify scripts.
- **Bytes:** read real samples with stdlib `array`.
  - Ranges, entropy and quantiles fit the claimed quantities: CL1 H0 10.4–10.9 bits, log-spread, with a per-region dye lattice; RP1ATT H0 6.2–7.0 bits, heavy-tailed.
  - No parity artifacts, no duplicate sample hashes, highest mode share 16.5%.
- **Raw FCS spot checks** (wells 0, 300 and 700):
  - TIME is monotone, so events are in acquisition order.
  - CL1 per-region medians are consistent across scanners.
  - RP1/RP1ATT is about 23.3, but one RP1 value maps to several RP1ATT values. RP1ATT is therefore an independently digitized attenuated channel, stored natively by the instrument, not a remap.
- **Width honesty:** declared 15-bit range, lossless narrowing asserted. RP1ATT leaves the 8-bit range in 0.47% of values (per-well max up to 30,906), so uint8 would be lossy. It is a native width, but a sparse high byte.
- **Rights:** read README.ftp from the run and the GSE92742 SOFT series header myself. The disclaimer page is captcha-blocked here, as it was for the precedents. No credentials.
- **Novelty:** `novelty.py --url` crashes on an unrelated recipe URL containing brackets, so I ran it through a /tmp wrapper that skips unparseable URLs. It found no other GSE92742, L1000 or Luminex material locally, in the registry or downstream. `--type`, `--instrument` and `--archive` show only other GEO series on the same archive.
- **Minor stale wording, not material:** the README and manifest describe RP1ATT as "typically 0..~8,000"; realized per-well maxima have median 1,363 and global max 30,906. The plate mix is an archive-order prefix weighted towards CPC001 HA1E, and the documentation says so.
