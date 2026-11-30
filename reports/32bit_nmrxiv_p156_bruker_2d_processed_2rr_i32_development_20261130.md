# nmrXiv P156 Bruker processed 2-D NMR spectra (2rr) int32 development

## Outcome

Accepted `nmrxiv_p156_bruker_2d_processed_2rr_i32`: Bruker TopSpin processed two-dimensional NMR spectra (`pdata/1/2rr`, the real-real part after Fourier transform, windowing and phase or magnitude calculation) from nmrXiv project P156. They are stored as TopSpin's native little-endian int32.

This family is distinct from the accepted `nmrxiv_p90_bruker_1h_fid_f64`, which holds raw 1-D time-domain free-induction decays (float64) from a different nmrXiv project archive on a 600 MHz instrument. This recipe holds processed 2-D frequency-domain matrices: sparse cross peaks, diagonal ridges and t1-noise streaks on a signed noise floor, with up to about 30 bits of dynamic range. It is a new quantity in a known domain (NMR) and a known archive (nmrXiv).

## Source and rights

- Source: nmrXiv project NMRXIV:P156, *Chemistry of Herbarumin I, Stagonolide A and Structurally Related Phytotoxic Ten-Membered Lactones* (owner A. Fedorov), released 2026-01-05, DOI 10.57992/nmrxiv.p156
- Archive: `https://s3.uni-jena.de/nmrxiv/production/archive/f358a381-.../chemistry-of-herbarumin-i-...-dimerization.zip`
- Archive bytes: 1,316,317,490; ETag `797086cac0493135d2456a4bf5128c60`; Last-Modified 2026-01-05T10:42:03Z
- Central directory: 6,215 entries, 699,777 B at offset 1,315,617,691, SHA-256 `d175beb4d718680a8f39e8f7fca793d1bd932da818b5b394dcf56245eaeb3ac5`
- License: CC BY 4.0. The nmrXiv public API project record declares `license.spdx_id = CC-BY-4.0` (legalcode URL), `is_public = true` and `is_published = true`, and gives the pinned archive as `download_url`. `download.sh` re-checks all of these on every run.

The archive is never fetched whole. The recipe range-reads the EOCD and the central directory, then the 516 parameter files (`acqus`, `acqu2s`, `pdata/1/procs`, `pdata/1/proc2s`) of all 129 2-D experiments, then the 120 selected `2rr` members, each by its exact local-record range. About 490 MB are transferred.

## Shape and conversion

One natural record is one 2-D experiment's `pdata/1/2rr` file, and one record is one sample. Each member is inflated with raw DEFLATE and checked against the central-directory CRC32 and size and its data descriptor. It is then decoded as little-endian int32 and written unchanged. NC_proc (the 2^NC_proc intensity scale) is recorded per sample in the index and not applied.

- Every selected file must have BYTORDP=0 and DTYPP=0.
- F2 XDIM equals F2 SI in every file, so Bruker's XDIM submatrix stream is already row-major (rows = F1, columns = F2). This is enforced. A general de-tiling routine is self-tested on synthetic tiled matrices and reduces to the identity here.
- Selection reads PULPROG from `acqus`, not folder names (Compound 38's HMBC and HMQC folders are swapped). It also requires PARMODE=1, NUC1=1H, INSTRUM=spect and 400 ≤ BF1 < 401 MHz.
- Each series' F1 processing mode (MC2, PH_mod) is enforced.
- Excluded by the rule (9 of 129): 3 DIPSI TOCSY, 1 DQF-COSY, 1 non-edited HSQC, 1 HMQC, 1 ROESY, and 2 experiments from a separate Avance NEO 500.

## Accepted output

| series | pulse programs | shape (F1 x F2) | samples | bytes |
|---|---|---|---|---|
| `cosy_magnitude_2rr_i32` | cosygpppqf | 1024 x 1024 | 34 | 142,606,336 |
| `hmbc_magnitude_2rr_i32` | hmbcgpl2ndqf (30), hmbcgplpndqf (4) | 1024 x 2048 | 34 | 285,212,672 |
| `hsqc_edited_phase_2rr_i32` | hsqcetgpsi2 | 1024 x 1024 | 32 | 134,217,728 |
| `noesy_phase_2rr_i32` | noesygpphpp (18), noesygpph (2) | 1024 x 1024 | 20 | 83,886,080 |

- Primary samples: 120
- Primary values: 161,480,704
- Primary bytes: 645,922,816
- Minimum / median / maximum sample: 1,048,576 / 1,048,576 / 2,097,152 values
- NC_proc ranges: COSY -9..-2, HMBC -10..-6, HSQC -12..-7, NOESY -6..-2
- Share of values with |v| ≥ 2^16: COSY 5.7%, HMBC 81%, HSQC 87%, NOESY 3.6%. Peak maxima are 2.4e8 to 5.6e8 in every series.
- Every sample SHA-256 and every source CRC32 is distinct.

Known characteristics, documented in the README:
- In 5 of 20 NOESY spectra the authors phased the diagonal positive. They are kept as processed, with nothing flipped.
- Magnitude-mode COSY and HMBC still contain negative noise values, as TopSpin wrote them after baseline handling.
- Compound 45 was measured in both CDCl3 and acetone-d6, and both sets are kept.

## Judge checks

- **Gate:** `python3 tools/autocollect/gate.py staging/nmrxiv_p156_bruker_2d_processed_2rr_i32` passed with no warnings.
- **Verify:** I ran `bash staging/.../verify.sh` myself: exit 0 in 61 s, `verify ok`. Per-series totals match the manifest, and the top byte is 0x00 for 55.0% of values and 0xFF for 44.9% (sign extension).
- **Independence:** `verify_2rr.py` does not import the build module. It uses its own JCAMP reader, its own selection rule, a struct decode and its own de-tiling, and it byte-compares every sample against the decoded source. `build.sh` reads only `.data/downloads`, with no network calls.
- **Rights:** my own live probe of the nmrXiv API (page 2) confirmed P156 is public and published under CC-BY-4.0 with the matching DOI and download_url. A HEAD request on the archive confirmed the pinned size and ETag. No credentials appear in any script, and there is no personal data in the output.
- **Byte inspection of all 120 samples (stdlib array/struct):**
  - Byte-lane entropies (byte 0 / 1 / 2 / 3, bits): COSY 8.0 / 7.5 / 1.5 / 1.0, HMBC 8.0 / 8.0 / 4.8 / 1.0, HSQC 8.0 / 8.0 / 5.6 / 1.0, NOESY 8.0 / 6.7 / 1.4 / 1.0.
  - Peaks are smooth Lorentzian profiles, e.g. the COSY Compound 7 maximum 377,530,011 at (933,933) on the diagonal.
  - Noise floors are signed and natural.
  - No fill: zero fraction at most 0.1%.
- **Orientation:** in an equal-window COSY the diagonal has mean |v| 3.8e6 against 1.6e4 off it, with transpose correlation up to 0.99. In HMBC the per-column profile is spikier than the per-row profile, which fits t1 ridges along F1. Spectra with low transpose correlation (Compounds 39 and 46 COSY, Compounds 17 and 22 NOESY) have different F1 and F2 SW_p/OFFSET in their procs files, so symmetry is not expected there.
- **Near-duplicates:** the highest within-series 32x32 block-max log-signature correlation is 0.78 (NOESY, Compounds 43 and 44, structurally related), so there are no duplicates.
- **Width:** int32 is TopSpin's stored DTYPP=0 form, and peaks reach 2^28–2^29. The COSY and NOESY noise floors are small, but the family is not hollow and not widened.
- **Novelty:** `novelty.py` URL and term checks match only P90, a different ZIP, a 1-D FID quantity and f64. `--type nmr_2d_spectrum` gives 0 hits, and downstream holds only the P90 FID mirror. zlsim breadth is STRONG (nearest 0.111–0.170, against unrelated families).
