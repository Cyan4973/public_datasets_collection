# BioImage Archive S-BIAD2418 fast-FLIM lifetime uint16 development

## Outcome

`bia_sbiad2418_falcon_flim_lifetime_u16` is accepted. It collects the fast-FLIM lifetime plane (plane 1) of whole-section TCSPC scans of SiR-DNA-stained triple-negative breast cancer core biopsies. The scans were made on one Leica STELLARIS 8 FALCON acquisition protocol and are kept as native little-endian uint16 exactly as LAS X exported them.

This is the first fluorescence-lifetime (photon arrival-time) material in the corpus at any width. The nearest local microscopy families (BBBC widefield intensity, two-photon movies) record photon-count intensity, which is a different quantity. Measured breadth is OK: the nearest family is `mpc_aster_l1t_tir_u16` at 0.1116.

## Source and rights

- Study: BioImage Archive S-BIAD2418, DOI 10.6019/S-BIAD2418, released 2025-11-30. Deposited by King's College London and Ben-Gurion University (Wellcome Leap DeltaTissue).
- Licence: the study-level attribute `License = CC BY 4.0`, with URL https://creativecommons.org/licenses/by/4.0/legalcode, in `S-BIAD2418.json`. BioImage Archive licences apply to every file in the deposit. `download.sh` re-checks the licence, DOI, imaging method (FLIM) and instrument (Leica Stellaris FALCON) on every run.
- Access: public anonymous HTTPS on `ftp.ebi.ac.uk/biostudies/fire/`. Byte ranges are honoured and ETags are pinned per file.
- Safety: human FFPE tumour tissue identified only by pseudonymous LEAP codes. Only pixel lifetimes are emitted. The manifest sets `contains_sensitive_data = true` and `contains_personal_data = false`, the same as the accepted TCIA, PhysioNet and OpenNeuro recipes.

## Shape and conversion

- Natural record: one raw TIFF per tissue sample. The sample is that TIFF's complete lifetime plane (H×W), with no tiling.
- File layout: each raw TIFF is a classic little-endian ImageJ 1.48v hyperstack (`images=2 channels=2`), uncompressed, 16-bit. Plane 0 (photon counts) sits at `[8, 8+W·H·2)`, plane 1 (lifetime) at `[8+W·H·2, 8+2·W·H·2)`, and both IFDs at the file tail.
- What is fetched: `download.sh` fetches the header, the IFD tail (SHA-256 pinned) and the LAS X properties XML (SHA-256 pinned, regime checked). It then fetches exactly the plane-1 byte range in 16 MiB chunks; each chunk must return HTTP 206 with the exact Content-Range and the pinned ETag. Plane digests are pinned too. Plane 0 is never fetched.
- Conversion: the bytes are copied unchanged.
- Selection: the 85 raw TIFFs include 51 STELLARIS 8 / LAS X 4.4.0.24861 / 10x / FrameRepetitions 5 / MaximumPhotonCounts 100 cores; 24 of those have a lifetime plane of at most 80 MiB. Those 24 are sorted by name and every 2nd is taken: 12 cores, 5 non-responder and 7 responder/pCR.
- Exclusions: TCS SP8 / LAS X 3.5.7 files are a different regime. Resection planes are 470 MB to 1.09 GB each.
- Missing values: 0 means no photons (lifetime undefined), 65535 is saturation; both are kept in place. A plane with more than 50% zeros would be dropped; none was.

## Accepted output

- Primary series: `falcon_flim_fast_lifetime_u16` (uint16, little-endian, native_numeric).
- Samples: 12, all selected planes emitted, 0 dropped.
- Primary values: 267,105,128.
- Primary bytes: 534,210,256.
- Smallest sample: LEAP129, 2322×5099 = 11,839,878 values.
- Median sample: 23,462,205 values.
- Largest sample: LEAP110, 2269×13363 = 30,320,647 values.
- Zero share per plane: 0.145–0.426.
- 65535 share: at most 0.00001.
- Distinct codes per plane: 2,781–5,569.
- Nonzero median per plane: 166–3,002.
- Download: about 536 MB (534,210,256 plane bytes + 637,040 tail bytes + 96 header bytes + 1,193,039 XML bytes + JSON).

## Judge checks

- **Gate:** `gate.py` PASS with no warnings.
- **verify.sh:** I re-ran it; 12/12 ok and `verify_summary samples=12 dropped=0 total_bytes=534210256`. The verifier has its own IFD walker and byte-compares every sample against the IFD1 strip range.
- **Local-only build:** build and verify read only local files; I found no network calls.
- **Credentials:** none in any script.
- **Value distribution:** I read all 12 samples with stdlib `array('H')`. Values run 50–8,000, with a nuclear mode at 2,000–3,500 and a dim-tissue short mode at 150–500. Zeros form contiguous background regions (no isolated zeros).
- **Shared code lattice:** codes 1–49 never occur, so 50 is a floor clamp. The same periodic blocks of odd codes are missing in every plane (for example 2001–2019, 2065–2103, 2147–2185). One deterministic quantizer and one generation process produced the whole family.
- **Plane identity:** I range-fetched about 340–380 KB of plane-0 rows for LEAP048 and LEAP090 (HTTP 206, pinned ETags).
  - Plane 0 is small integer photon counts (max 966 and 877).
  - Every plane-1 zero falls on a plane-0 zero.
  - Plane-1 values follow photon count the way an arrival-time estimator should: low-count pixels go to the floor or to short values, high-count pixels to the nuclear mode.
- **Image-specific special codes:** each plane has one code far more frequent than its neighbours, for example LEAP110 2732 at 12.3% of pixels, LEAP048 2746 at 11.8%, LEAP090 395 at 3.6%. They are scattered single pixels (82–98% of runs have length 1) across all rows, not fill rectangles. This is native LAS X behaviour, kept in place, and no fill warning was raised.
- **Documentation corrections** (not repaired; recorded here):
  - The plane-1 zeros are a strict subset of the plane-0 zeros, not an exact match. About 5% (LEAP048) and 1.8% (LEAP090) of zero-count pixels carry a nonzero lifetime, mostly the image's special code.
  - The README does not mention the 50 floor or the per-image special code.
  - The unit stays unverified: the XML ChannelDescription has empty `Unit` and `NameOfMeasuredQuantity`, which I confirmed.
- **Rights:** I read the study JSON myself (a fresh fetch was byte-identical): CC BY 4.0 at study level, with the DOI, imaging method and instrument as claimed.
- **Novelty:** `novelty.py --url`, `--terms` (FLIM, lifetime, TCSPC, Stellaris, SiR-DNA) and the `--type`/`--instrument`/`--archive` checks all found no local, registry, ledger or downstream FLIM material. "falcon" hits only the unrelated EMPIAR Falcon II cryo-EM recipe. I label this new_quantity rather than new_modality, because fluorescence microscopy rasters already exist.
- **Volume:** 12 samples is under the soft ~20 guidance, but the 1 GB cap binds. All 24 eligible small cores would come to about 1.1–1.2 GB, and every sample is a whole section from a distinct patient.
- **LEAP129:** the XML is the `50countthreshold` properties file (width 2321 against 2322 in the TIFF). The regime fields match and its codes sit on the shared lattice.
