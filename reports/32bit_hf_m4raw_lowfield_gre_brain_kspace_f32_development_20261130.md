# M4Raw low-field GRE raw k-space float32 development

## Outcome

Accepted `hf_m4raw_lowfield_gre_brain_kspace_f32` from the M4Raw Brain v1.6 release, pinned on the official Hugging Face repository `mylyu/M4Raw_brain` at revision `46cb84455c0d6653b3b4afe27d56b10fbd4cd424`.

This is the corpus's first raw MR signal family. The data is multicoil complex k-space, recorded in the spatial-frequency domain before any image reconstruction. The existing MRI families are all image-domain: OpenNeuro T1w f32, BOLD i16, AOMIC DTI f32 and cortical thickness. No k-space material exists locally or downstream at any width.

## Source and rights

- Source: Hugging Face dataset `mylyu/M4Raw_brain` v1.6. It is the authors' repository (first author M. Lyu), and its H5 files are byte-identical to Zenodo record 8056074.
- Paper: Lyu et al., *Scientific Data* 10:264 (2023), doi:10.1038/s41597-023-02181-4.
- License: CC BY 4.0.
  - The HF API at the pinned sha reports `license:cc-by-4.0`, `gated=False` and `private=False`.
  - The card states "The dataset is licensed under Creative Commons Attribution 4.0 International. See `LICENSE`."
  - `LICENSE` is the full Attribution 4.0 legal code. It is sha256-pinned (`f5b745ef…`) and re-checked by `download.sh`.
- Ethics: `DATA_CARD.md` records IRB approval (Shenzhen Technology University, SZTULL012021005) and written informed consent, including consent for anonymized public release.
- Safety: `contains_sensitive_data = true` and `contains_personal_data = false`, following the accepted precedent for de-identified human MRI (openneuro_ds000030 and others). The hashed `patient_id`, the ISMRMRD XML header and `reconstruction_rss` are not emitted.
- Download: 24 H5 files totalling 329,523,438 bytes, plus about 0.8 MB of pinned metadata. Every file is checked against the sha256 from `file_inventory.tsv` and the Zenodo zip-member CRC-32 from `acquisitions.tsv`.

## Shape and conversion

Each natural record is one GRE acquisition of one participant: the complete `kspace` dataset, `[18 slice, 4 coil, 256, 256]` complex64.

- **Decode:** a pure-stdlib reader handles superblock v0, the symbol-table root, v1 object headers, the compound `{r@0, i@4} <f4` datatype, a deflate-only pipeline and the chunk B-tree of 256 `[18,4,256,1]` column chunks. Chunks are placed by key offset. Unsupported features are rejected, and an 18-case synthetic self-test runs before each build.
- **Output:** the decoded bytes are written unchanged as interleaved re/im IEEE binary32 little-endian, in native C order.
- **Selection:** GRE, repetition 01 (183 participants). Only files in the phase-corrected regime are kept: 85 of the 183. The publisher applied a per-file off-centre phase ramp, which leaves 94–99% of nonzero values non-integral. The 98 uncorrected files hold exact small-integer ADC values (a 16-bit quantity in float32) and are excluded, enforced on content by both build and verify. The recipe takes the first 24 in `acquisitions.tsv` order, which keeps the output under the 1 GB cap.

## Accepted output

- Primary samples: 24 (24 distinct participants)
- Values per sample: 9,437,184 (37,748,736 bytes)
- Primary values: 226,492,416
- Primary bytes: 905,969,664
- Exact-zero fraction: 0.2445 (native upstream zero rows, 61 of 256 along dim 2)
- Non-integral share of nonzero values: 0.9421–0.9857 per file
- Peak |x|: 5,439.92. RMS is about 15–16, and the coil-noise floor is |x| ~ 1–10.
- Mean byte-lane entropy: [6.64, 6.63, 6.71, 3.06] bits
- Upstream deflate ratio: 3.97
- Aggregate decoded SHA-256, samples in index order: `90ffe5eab83932f0a4df5be2499115e5998c6859aa0b94635a73bb3ebe1f6176`
- Measured breadth (zlsim): OK. The nearest family is downstream `h1_pelec._0`, at distance 0.0568 with loss +0.142.

## Judge checks

- `gate.py staging/hf_m4raw_lowfield_gre_brain_kspace_f32`: PASS, no warnings.
- `verify.sh`, run by the judge: exit 0, 24/24.
  - It re-derived the selection and re-checked the sha256 and CRC-32 of every file.
  - It re-inflated all 256 chunks per file and compared them lane by lane with the samples.
  - It recomputed bit-level statistics, the floors, the cap and the manifest scope.
- `build.sh` reads only `.data/downloads`. `download.sh` uses curl only and contains no credentials.
- Bytes, inspected with stdlib `array` on 4 samples:
  - zero layout: exactly 61 zero rows along dim 2
  - magnitude histogram
  - exponent spread from about 2^-5 to 2^12
  - peak at dim2 = 127, dim3 = 174–175
- Integral-line structure: integral lines appear on exactly 4, 8 or 16 PE lines. This matches each file's header `offCenterCorrection_mm` y = 0.9375 or 1.875 mm (d = 1 or 2 px at 240 mm / 256) and the per-file non-integral groups (0.9856, 0.9712, 0.942).
- Semantic decode check: pure-Python 2-D inverse FFT plus RSS over 4 coils, on slice 9 of 2022061002 and slice 4 of 2022062504. Both give clean, distinct axial brain images, which confirms the decode, placement and axis order.
- Rights: confirmed with the HF API, card, LICENSE and DATA_CARD at the pinned revision. A cross-check against the Zenodo API returned HTTP 403 (rate limit), so it was not repeated.
- Novelty:
  - `novelty.py --url` and `--terms` found only this recipe.
  - `--type mri_kspace`, `--instrument` and `--archive` each return 0.
  - The downstream registry has image-domain MRI only.
- Caveat, documentation only (no effect on the bytes): the GRE zero-filled rows lie along dim 2, and the partly templated header gives `kspace_encoding_step_1` 0..195 with centre 97. The publisher's `[FE, PE]` labels and `acquired_pe_lines=256` for GRE may therefore be swapped relative to the physical acquisition. The recipe follows the publisher's documented axis contract (`H5_FORMAT.md`) and honestly reports the 61 zero rows per readout.
