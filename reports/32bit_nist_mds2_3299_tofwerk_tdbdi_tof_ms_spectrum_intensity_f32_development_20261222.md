# NIST mds2-3299 TOFWERK TD-DBDI TOF-MS zero-suppressed spectra float32 development

## Outcome

Accepted `nist_mds2_3299_tofwerk_tdbdi_tof_ms_spectrum_intensity_f32`. It holds raw time-of-flight mass spectra from NIST's transportable TOFWERK HRTOF mass spectrometer, which uses in-line thermal desorption and dielectric-barrier-discharge ionization (TD-DBDI-MS). The samples are wipes of RDX, HMX, TNT, tetryl, PETN, NG, black powder and substitutes, and post-blast debris, collected Jan 2024 by Forbes, Robinson and Sisco.

Each sample is one TofDaq acquisition-buffer spectrum, `/FullSpectra/TofData[write, buf, 0, :]`, copied bit-for-bit from its HDF5 deflate chunk. The digitizer zero-suppresses the spectra, so most bins are exact 0.0 and every non-zero bin is an integer multiple of one 14-bit ADC step.

This is a new source in a known measurement type. The corpus already has Orbitrap MS1 profile intensity at f32, plus TOF-MS material at u8, u16 and u32/i32 (CIDA, IDEX, timsTOF, MALDI fid). It had no TOFWERK or TofDaq material and no zero-suppressed float32 lattice spectra. Strict v2 measured breadth OK: nearest family `tr_train:air_rain` at fdist 0.3076, d_bf 0.656, c_top3 0.84, best_bf 132.6 with top op `zl.sparse_num`.

## Source and rights

- Record: NIST Public Data Repository ark:/88434/mds2-3299, version 1.0.0 (modified 2024-05-15), DOI 10.18434/mds2-3299
- Archive: `TD-DBDI-MS Explosives NIST Data Publication.zip`, 3,165,366,716 B, SHA-256 `8a52142ebbc98ee228a9ceacd4836a661d5d77caa5826976ee142cd96b18f1cb`
- Used members: the 22 raw `.h5` runs under `Raw MS Data Files (.h5 and .mzML)/`, 2,745,186,525 B of compressed payload, range-fetched and pinned in `scripts/members.tsv` (offsets, sizes, CRC-32)
- Metadata: `readme.txt` (SHA-256 `6c4a482f…8908`) and the zip `.sha256` file (SHA-256 `ff9a307f…5502`)
- License: the NERDm record sets `license = https://www.nist.gov/open/license`. Works by NIST employees fall under 17 U.S.C. 105. To the extent NIST holds copyright abroad, it grants a worldwide royalty-free right to publish, modify and distribute, with acknowledgement of NIST. All three authors are NIST employees, and the readme lists no restrictions. The citation is kept in the manifest.
- Excluded: mzML conversions, text exports, xlsx files, PeakData, SumSpectrum, BufTimes and housekeeping, and the sister drugs record mds2-3591.

## Shape and conversion

- **Fetch and inflate.** Each member is range-fetched as raw deflate and inflated in memory, with its size and CRC-32 checked.
- **Parse.** The 512-byte Tofwerk userblock is stripped and the superblock rebased (base 512 to 0, end-of-file made relative) in a private copy. The file is then walked with the unmodified repository reader `datasets/isis_sans2d_neutron_event_pixel_id_u32/scripts/isis_h5.py`.
- **Per-run validation:**
  - `NbrSamples=181440`, `NbrBufs=10`, `NbrSegments=1`.
  - TofData is LE float32 with dims `[W,10,1,181440]` and `1x1x1x181440` deflate chunks.
  - MassAxis is float32 with 181,440 values.
  - Ch1 and Ch2 both have `ThresholdingEnabled=1` and `Threshold=-99`, with identical FullScale 1.9 V and PreampGain 2.75. That gives an LSB of 0.04216974 mV, identical in all 22 runs.
  - Every chunk of writes below `NbrWrites` must be present. Trailing partial or unallocated chunks are ignored, never synthesized.
- **Selection.** All 218,470 complete spectra were scanned. The 8,667 blank buffers with fewer than 50 non-zero bins (5,268 of them exactly all-zero) were dropped. Targets are `floor(i*(N-1)/39)` over the remaining 209,803; from each target the first untaken spectrum with at least 20 distinct non-zero values is taken, and no pick needed to skip. Picks are at least 41 buffers apart within each run.
- **Regime guard.** A selected spectrum that is off the lattice (more than 1 ulp), negative, non-finite or dense (under 50% zeros) fails the run rather than being skipped.

## Accepted output

- Runs: 22, all of them, 40 spectra each
- Primary samples: 880
- Values per sample: 181,440 (725,760 B)
- Primary values: 159,667,200
- Primary bytes: 638,668,800
- Non-zero values: 2,620,071. That is 108-10,726 per sample (median 2,920.5), or a zero fraction of 0.9409-0.9994 (median 0.9839).
- Distinct non-zero values per sample: 74-607 (median 366)
- Lattice: every non-zero value equals float32(k x 0.0421697438 mV) with 0 ulp error. k runs from 25 (the threshold) up to 245,061, and the per-sample maximum value is 11.85-10,334.16 mV.
- Constant across all samples: ion mode negative, NbrWaveforms 1524, one LSB
- Aggregate SHA-256 of the sample bytes concatenated in index order: `8012e1891e1fa5c17ea7ff84f23282f09583cb8cca0a83ceb39cd442de9a2322`

The Strict v2 fill warning (mode_share 0.9985) is expected and justified. The zeros are the digitizer's native threshold zero-suppression ("no ion signal above threshold" in any of the 1,524 co-added extractions), recorded in the file settings and confirmed by the k ≥ 25 lattice. They are not fill, padding or missing data.

## Judge checks

- **Gate.** `python3 tools/autocollect/gate.py staging/<id>` gives PASS with no warnings.
- **Verify.** I ran `bash staging/<id>/verify.sh` myself: exit 0, `verify ok: samples=880 bytes=638668800 values=159667200 nonzero_values=2620071 lsb_mv=0.04216974378902127`. Verify re-inflates every member, re-derives the selection, compares each sample byte-for-byte with its re-decoded chunk, and recomputes the value statistics with struct. build.sh reads only `.data/downloads`; the only network code is in download.sh and discover.sh.
- **Bytes.** I decoded 12 samples across 10 runs with struct, independently of the recipe code:
  - The exact lattice is confirmed, with no negative, non-finite or -0.0 values.
  - Non-zeros fall 48.7-50.9% in even bins, so the two interleaved ADC channels leave no artifact.
  - Peak runs have median length 2.
  - Within runs, Jaccard overlap of non-zero positions has median 0.12, and at most 1% of (index, value) pairs are identical, so there are no near-duplicates.
  - All 880 SHA-256 hashes are unique.
- **In-file metadata.** I read the root and channel attributes of the smallest run: `DAQ Hardware = SP Devices ADQ14AC-2X-USB`, SampleInterval 0.25 ns, NbrRawSamples 90,720 (doubled to 181,440 bins), IonMode negative, NbrWaveforms 1524, both channels thresholded at -99. These match the README's claims.
- **Rights.** I fetched the NERDm record (license URL, public access, NIST authors, component SHA-256s matching the pins) and the license page text. I read the readme.
- **Novelty.** `novelty.py --terms` found no TOFWERK, Tofware or mds2-3299 recipe, registry row or downstream family. The `--url` mode crashes on an existing bracketed manifest URL, so I grepped manifests and the registry instead. `--type` finds only the Orbitrap f32 profile family with the same measurement type, and there is no same instrument line or archive.
- **Caveat.** The useful signal is sparse: about 2.62 M non-zero values behind a 2.75 GB member download. The output is still raw natural records rather than an aggregate, the run population is exhausted, and the per-run subset is bounded by the 1 GB cap.
