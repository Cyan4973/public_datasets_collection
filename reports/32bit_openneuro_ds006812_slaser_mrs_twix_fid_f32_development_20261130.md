# OpenNeuro ds006812 sLASER MRS raw FID float32 development

## Outcome

Accepted `openneuro_ds006812_slaser_mrs_twix_fid_f32`. It is the corpus's first family of in-vivo magnetic-resonance spectroscopy, collected from a clinical scanner. Each sample is one raw, coil-uncombined, water-suppressed 1H sLASER transient from a Siemens MAGNETOM Prisma 3T, stored as native little-endian float32 complex pairs exactly as the scanner wrote them to its TWIX `.dat` files.

The nearest existing material comes in two kinds:

- The nmrXiv chemistry free-induction decays (`nmrxiv_p62_bruker_800mhz_fid_i32` and `nmrxiv_p90_bruker_1h_fid_f64`) are high-field, liquid-state, single-coil Bruker data.
- The M4Raw low-field imaging k-space (`hf_m4raw_lowfield_gre_brain_kspace_f32`) is imaging data, not a spectroscopic time-domain decay.

The family is therefore labelled `new_source`: NMR free-induction decays already exist at other widths, so this is not a new modality. zlsim measured breadth OK; the nearest family is `downstream:cms Tau_dz`, at distance 0.0739.

## Source and rights

- Source: OpenNeuro ds006812, snapshot 1.0.1. Igwe, Landheer, Gajdošík, Juchem, *Constrained optimized water suppression for 1H MR spectroscopy*, MRM 2025, doi:10.1002/mrm.30550.
- Access: the anonymous public S3 bucket `s3://openneuro.org`. Every object is pinned by key, versionId, size and ETag in `selection.tsv`, and download.sh re-checks size and ETag with a HEAD request before fetching any range.
- License: CC0. The pinned `dataset_description.json` (versionId `.mql9e3uzn.otJ9FXIreXuAsNsC4W48I`, MD5 `7559769a72723aa440415f3b68ce2ac2`) declares `"License": "CC0"` and `DatasetDOI doi:10.18112/openneuro.ds006812.v1.0.1`. The OpenNeuro GraphQL API reports `public: true`, latest snapshot 1.0.1, License CC0. The license is dataset-level and covers the sourcedata `.dat` objects.
- Privacy: the data are de-identified human-participant data (Columbia IRB #0807009883), keyed by BIDS pseudonyms sub-01..sub-10. The text protocol header and the raid tables carry a masked patient name and body height, weight and sex. Both are parsed in a temporary directory and deleted; only whitelisted acquisition parameters are kept. Samples contain only channel sample payloads.

## Shape and conversion

- Population: all 90 `*_metab_*.dat` objects out of the dataset's 150 `.dat` files: 10 subjects x 3 voxels (PFL or PFC, Occipital, Parietal) x 3 water-suppression schemes (VAPOR, COWS7, COWS12).
- Excluded: the 60 macromolecule acquisitions (inversion-nulled, 64 transients; a different signal regime), the AdjCoilSens raid measurement, the single unsuppressed water-reference readout (Phs=0) and the ACQEND block.
- Natural record: one MDH readout, which is one transient across all 32 receive channels: 32 x 4096 complex points, shape `[32, 4096, 2]`, 262,144 float32 values, 1,048,576 bytes. Four transients per file (Ave 4, 12, 20, 28, the centres of four 8-transient blocks) are taken without looking at content.
- Protocol, asserted per file from MeasYaps: TE 26 ms, TR 2 s, 1H at 123.26 MHz, dwell 125 us (2x readout oversampling of a 2048-point / 4 kHz spectrum), 32 averages, 4 preparing scans, 1 automatic water-reference scan. The sequence binary must match the suppression tag in the file name.
- Readout classification, by a full MDH chain scan per file: 1 Phs=0 water reference, then Phs=1 Ave 0..31, then ACQEND exactly at the declared measurement length. Eval masks may only use ONLINE, FIRSTSCANINSLICE and LASTSCANINSLICE.
- Conversion: skip the 192-byte scan MDH and each 32-byte channel header, then copy the float32 re/im samples unchanged. There is no scaling, phasing, coil combination, oversampling removal or averaging.
- Download: range requests only. About 470 MB is transferred and about 378 MB kept, out of 6,352,266,748 bytes of whole objects.
- Header relocation: in one object (`sub-01_acq-06 ... vapor7_metab_Occipital`) the raid table's offset is stale. The measurement header is found 516 B earlier by a bounded 4 KB search that requires a unique candidate, and the MDH chain re-validates it end to end.

## Accepted output

- Series: `slaser_metab_fid_coil_uncombined_f32` (primary, native_numeric, float32 IEEE-754, little-endian)
- Source files: 90; transients per file: 4
- Primary samples: 360
- Primary values: 94,371,840
- Primary bytes: 377,487,360
- Sample size: 262,144 values (minimum, median and maximum)
- Value range: -4.367e-05 to 4.434e-05
- Distinct values per sample: 22,460 to 31,697
- Zero fraction per sample: at most 1.7e-4
- Channel order: one, ids 0,1,4,5,...,60,61, identical in every sample
- Coverage: 10 subjects; 120 samples per suppression scheme; 120 Occipital, 120 Parietal, 108 PFL, 12 PFC

### Representation, measured by the judge (corrects the recipe text)

Every stored value is an exact integer multiple of 2^-32; there are 0 exceptions in 94.4M values. The per-channel GCD of the integer codes is 1 in all 32 channels, so the samples sit on one global 2^-32 lattice, not on per-channel scales.

The codes reach |190,437|, a 19-bit signed quantity:

- 358 of 360 samples contain codes beyond the int16 range, though only a median of 0.024% of values (maximum 0.22%) do so.
- Float32 is the vendor's native storage, and no narrower standard width holds the values losslessly.
- The sign/exponent byte is fully used: about 17 binades.
- At least 7 low mantissa bits are always zero.

Two magnitude statements in the recipe text need correcting:

- The README and `representation_notes` describe "per-channel quantized lattices (integer ADC codes times a channel scale)". That wording is inaccurate.
- The text gives typical magnitudes "around 1e-5". That describes the FID onset. The noise floor is about 9e-7 RMS (about 3,860 codes).

### Signal content

RMS over 40 samples x 32 channels, in 2^-32 codes:

| time | RMS (codes) |
|---|---|
| t = 0 to 0.6 ms | 27k to 32k |
| 12.5 ms | 8.5k |
| 50 ms | 6.2k |
| 500 ms | 5.3k |

A real decaying FID is present over thermal receiver noise. Over the last 1,024 points the noise RMS is 3,660 to 4,350 codes for every suppression scheme, with medians of 3,857 to 3,858. Median RMS over the first 64 points is 9,581 for VAPOR, 10,507 for COWS7 and 10,256 for COWS12. Two transients of the same file correlate 0.51 in the early window and 0.13 to 0.15 overall, so they are not near-duplicates; all 360 sha256 values are distinct.

## Judge checks

- `python3 tools/autocollect/gate.py staging/openneuro_ds006812_slaser_mrs_twix_fid_f32`: PASS, no warnings. The output is 94,371,840 values in 377,487,360 bytes over 360 samples, with a median of 262,144 values per sample, at width 32.
- `bash staging/openneuro_ds006812_slaser_mrs_twix_fid_f32/verify.sh`, run by the judge: OK. The verifier is independent: it re-walks every MDH chain, re-strips every readout and compares the bytes to the samples, the index, ingest_stats and the manifest.
- `build.sh` reads only `.data/downloads/`. The download and build logs show 90/90 files, the -516 B header note and `audit ok: 360 readouts from 90 files, all distinct`.
- Byte inspection: stdlib `struct` scripts under `/tmp/autocollect/openneuro_ds006812_slaser_mrs_twix_fid_f32/scripts/` measured the lattice, code range, int16 overflow, exponent and mantissa usage, FID profile, per-scheme amplitude, within-file correlation and channel order (all figures above).
- Rights: the judge fetched the pinned `dataset_description.json` (MD5 matches, CC0, v1.0.1 DOI) and queried the OpenNeuro GraphQL API (public, snapshot 1.0.1, CC0).
- Scripts: no credentials. All network I/O is curl to the official bucket.
- Download cache: holds only the 360 readout blocks, 90 MDH files and whitelisted JSON/TSV. A grep for Patient*/flPatientHeight fields found nothing.
- Novelty:
  - `novelty.py --url` matched only same-host OpenNeuro recipes (T1w, BOLD, DTI, cortical thickness, MEG, EEG, fNIRS).
  - `--terms` (ds006812, spectroscopy, sLASER, twix, MRS, COWS, Prisma, "free induction") matched only unrelated XRF, LIBS and EIS recipes, with no downstream hit.
  - `--type mrs_free_induction_decay` found 0 recipes.
  - `--type nmr_free_induction_decay` found only the two nmrXiv chemistry FID families.
- Breadth: the driver's zlsim gate measured OK (nearest 0.0739, mode share 0.0002); there were no fill warnings.
