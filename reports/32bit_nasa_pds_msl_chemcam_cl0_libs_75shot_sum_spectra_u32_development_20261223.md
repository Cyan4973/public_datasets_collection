# MSL ChemCam cl0 passive 75-exposure sum spectra uint32 development

## Outcome

Accepted `nasa_pds_msl_chemcam_cl0_libs_75shot_sum_spectra_u32` from the PDS
Geosciences Node ChemCam EDR volume `mslccm_0xxx`
(MSL-M-CHEMCAM-LIBS-2-EDR-V1.0).

The scout card described these products as laser-on LIBS 75-shot co-adds.
The builder found that this is wrong. Every kept cl0 product declares
`LASER_MODE "NO"`, and the spectra are smooth continua with no plasma
emission lines. The material is therefore **passive (laser-off) spectra: the
body unit sums 75 CCD exposures on board and stores the sum as uint32**.
Most observations are of the sky (508); a minority point at the ground (128).

The dataset id keeps "libs" and "75shot" because the products live in the
LIBS EDR volume and the label counts exposures as `N_SHOTS`. The manifest
name, description and series id (`chemcam_cl0_passive_75exp_sum_spectra_u32`)
describe the material correctly.

This family is distinct from the two accepted ChemCam recipes:
- `nasa_pds_msl_chemcam_libs_edr_spectra_u16` uses cl5 per-shot laser-on
  LIBS spectra (14-bit DN).
- `pds_msl_chemcam_libs_ccs_calibrated_spectra_f64` uses calibrated LIBS RDRs.

Neither recipe uses cl0 files or laser-off exposures.

## Source and rights

- Source: PDS Geosciences Node, `msl-m-chemcam-libs-2-edr-v1/mslccm_0xxx/data/solNNNNN/cl0_*.dat`
- Volume MD5 manifest: `mslccm_0xxx_261207.md5` (49,210,413 bytes, sha256
  `7243dcd3…b0b5`). It lists 17,841 cl0 products in 699 sol directories.
- Pinned plan: `sources.tsv`, 3,887 candidates in 1,383 half-sol slots, sha256
  `3ce443063255fa8e0273ed728e01c50a5b36185ab1dd9d86f5c5eace1be47491`
- Downloaded: 3,887 products, 200,630,649 bytes, every one checked against its
  volume MD5 and its attached ODL label
- License: CC0-1.0 plus a U.S. Government-work notice. The DataCite record of
  DOI 10.17189/1519439 (Site ID MSL-M-CHEMCAM-LIBS-2-EDR-V1.0) lists both
  rights statements.

## Shape and conversion

- **Natural record.** One cl0 EDR product (APID 140 CcamSpectra,
  SPEC_IMAGE_TYPE 3, header SPECTYPE 3), holding one `CCAM_LIBS_TABLE` row.
- **What is emitted.** The 6444 × `MSB_UNSIGNED_INTEGER` (4-byte)
  `CCAM_LIBS_SPECTRUM`. Pixels 0-2147, 2148-4295 and 4296-6443 are the UV,
  VIO and VNIR spectrometers, the same layout as the u16 sibling. The bytes
  are byte-swapped to little-endian and otherwise unchanged: no crop, no clip,
  no averaging.
- **Offsets.** Both offsets come from the label:
  - header at `(^CCAM_LIBS_TABLE − 1) × 2056 + START_BYTE − 1`;
  - spectrum at row byte 587 in the standard layout.
- **Selection.** Each sol's products are sorted by SCLK and split into two
  halves. Each half has up to three candidates, at positions m//2, m//6 and
  5m//6. Per slot, the first candidate that passes all of these is kept:
  - **label:** laser off, PRE_ONLY dark, NO_FOCUS, 75/75/0 shots, gain 0,
    COMPLETE_CHECKSUM_PASS, standard layout;
  - **binary header:** DATAID 0xDD, SPECTYPE 3, SNSHOTS 75, SNAVERGED 75,
    SSKIPPED 0, consistent byte counts;
  - **signal:** max ≤ 75 × 16383, at least 1000 distinct values,
    max ≥ 200,000.
- **Candidate skips:**
  - 5-, 40- or 1-exposure sums: 1,645
  - focus mode UNK: 196
  - focus mode BASELINE: 121
  - dark-like frames: 64
  - focus mode AF_OFFSET: 15
  - dark mode NONE: 12
- **Slots without a sample.** 747 of 1,383 slots have no passing candidate.
  No sol before 360 yields a sample, because those sols used 5-exposure sums.

## Accepted output

- Primary samples: 636, from 319 distinct sols (360-4960)
- Values per sample: 6444
- Primary values: 4,098,384
- Primary bytes: 16,393,536
- Chosen priority: 1 in 567 slots, 2 in 64, 3 in 5
- Pointing: sky 508, ground 128 (by the sign of INSTRUMENT_ELEVATION)
- Value range: 24,381 to 1,228,725. 46.65% of values exceed 65,535, and
  16,870 values (in 39 samples) sit at the 75 × 16383 saturation ceiling.
- Aggregate SHA-256 of the samples, concatenated in index order:
  `2550f2cf43e76c1d300379f38d610ad3de338ac8db14146201637c73464e788b`
- Strict v2: OK. own best_bf 2.214, top op `zl.range_pack`, gap −0.94%. The
  nearest family is `physionet_cogwear_galaxy_watch4_ppg_green_raw_u32`
  (fdist 0.235, d_bf 0.119, c_top3 0.153, not a clone). There are no
  redundant-series, sibling, fill or interleave warnings.

## Judge checks

- **Gate and verify.** `gate.py` passes with no warnings. `verify.sh` passes
  (636 samples, fraction above u16 0.4665). The verifier is independent: it
  does not import `cl0.py`, and it has its own ODL tree parser and
  `array('I')` byteswap decoder.
- **Raw bytes.** I decoded 4 random products independently from the raw
  `.dat` (offset 25258, `>6444I`); all 4 are equal to the samples. Their
  binary headers read 3/75/75/0. Each of the three 2148-pixel blocks starts at
  its own summed bias (~25-27k). The values use 21 bits, with uniform
  residues mod 75 and a 0.499 parity share, so they are not widened codes.
  There are no duplicate payloads.
- **Acquisition parameters.** I tabulated label parameters over all 636 kept
  products. Control byte, ADC, TIME_BETWEEN_SHOTS, IPBC, VNIR rows and
  SOURCE_ID are constant. ICT_DIVIDER (integration time) varies as
  auto-exposure would. The UV row window is 100-300 in 401 products and
  310-510 in 235, and both settings occur throughout the mission. I read
  this as exposure and scene variation of one passive-radiance measurement.
- **Dark cut.** Across all 1,875 label-and-header-passing candidates, the
  dark-like population clusters at 60-85k. The 200k cut sits in a dip, not a
  clean gap: 8 candidates lie at 120-200k, some of them low-light ground
  spectra. The cut only removes material.
- **Near-duplicates.** For the 619 slots with two or more passing candidates,
  I compared priority 1 with priority 2. The 25th percentile of their
  normalized shape difference (0.35e-4) is below the minimum over random
  pairs (0.91e-4). So the one-per-slot rule avoids real noise-level repeats.
  Same-sol h1 and h2 picks are as different as random pairs.
- **License.** I fetched the DataCite record for DOI 10.17189/1519439 myself
  and confirmed the CC0-1.0 and U.S. Government-work rights entries for this
  exact data set.
- **Novelty.** `novelty.py --terms` finds only the cl5 u16 and CCS f64
  siblings, plus downstream cl5 at 16 bits. The `--type`, `--instrument` and
  `--archive` queries find nothing. `novelty.py --url` crashes on an invalid
  IPv6 URL somewhere in the corpus (a tool bug), so I grepped manifests for
  the host and path instead: only the two siblings use the volume, and with
  other product files. `transformer/source_data/le-u32` has no ChemCam or
  spectrum family.
- **Documentation nits (not blocking):**
  - The `cl0.py` comment gives a dark peak of 0.07-0.08 M, while the
    manifest gives 0.07-0.12 M.
  - The UV/VIO/VNIR pixel order and the "UV hump" wording are taken from the
    accepted u16 sibling's layout. I did not verify them independently.
