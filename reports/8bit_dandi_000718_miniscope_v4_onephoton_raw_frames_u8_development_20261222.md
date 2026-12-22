# DANDI:000718 UCLA Miniscope V4 one-photon frames (uint8): development report

## Outcome

Accepted `dandi_000718_miniscope_v4_onephoton_raw_frames_u8`: native uint8 frames of the NWB `OnePhotonSeries` from the published DANDI:000718 version 0.261122.2159, "Offline ensemble co-reactivation links memories across days" (Zaki et al., Cai lab). The recorder is a head-mounted UCLA Miniscope V4 (BNO, gain 3.5, 30 fps) imaging GCaMP in mouse hippocampal CA1 through a GRIN lens.

This is the first one-photon miniscope instrument line in the local corpus. It is a `new_source`, not a new modality: 8-bit calcium-imaging movies already exist (`dandi_001337_zebrafish_hindbrain_2p_photon_counts_u8`, sparse 2P photon counts), and so do 8-bit widefield fluorescence images (`bbbc007_fluorescence_u8`).

It also meets the retry condition of the rejected `zenodo_minian_miniscope_v3_ca1_frames_u8` (WEAK, an EBSD clone at fdist ~0.047) where it matters: the source is undecimated, full-rate data, and the built samples pass Strict v2 as OK. The stored values carry the same upstream level comb that the Minian V3 data showed (see Shape and conversion). Two independent Miniscope generations from different labs share it, so the comb belongs to the Miniscope video pipeline, not to an uploader's stretch.

The acceptance needed one documentation-only repair cycle. The first build described the values as unmodified CMOS digital numbers; the docs now describe the deposited level expansion and clipping honestly. Sample bytes did not change.

## Source and rights

- Source: DANDI Archive dandiset 000718, published (immutable) version 0.261122.2159, DOI 10.48324/dandi.000718/0.261122.2159. 20 files: 12 NWB and 8 WMV, 40,636,643,863 bytes.
- License: CC-BY-4.0, from the version metadata `"license": ["spdx:CC-BY-4.0"]`. Access status is `dandi:OpenAccess` on the version and on every pinned asset. download.sh re-checks both on every run.
- Access: anonymous curl HTTP Range GETs on `https://api.dandiarchive.org/api/assets/<id>/download/` with `-L`, so the presigned S3 URL is re-resolved for every request. Each 206 response must carry the exact `Content-Range` and the pinned DANDI etag. Whole 2.1-4.7 GB files are never fetched.
- Download: 140 HDF5 metadata blocks of 64 KiB (9,179,840 bytes) and 66 chunk ranges (458,123,775 bytes), 467,387,936 bytes on disk.
- Content: laboratory mouse (Mus musculus) brain imaging only; no personal data.

## Shape and conversion

- Source field: `/acquisition/OnePhotonSeries/data`, a core NWB `OnePhotonSeries` ("Imaging data from Miniscope.", unit `n.a.`, conversion 1.0, offset 0.0). It is stored as `H5T_STD_U8LE [T, 608, 608]` in deflate(4) chunks of `[27, 608, 608]` (27 whole frames each, no shuffle).
- Device pins: `/general/devices/Microscope` must carry `deviceType = Miniscope_V4_BNO`, gain `'3.5'`, `30FPS`, `FFV1` and `framesPerFile = 1000`. `led0` is 12 for Ca-EEG2-1 and 1 for Ca-EEG3-4, recorded per sample.
- Reader: a pure standard-library HDF5 walk (the reader from the accepted DANDI recipes) of superblock v0, the symbol-table groups and the v1 chunk B-tree. The walk is complete, requires all ceil(T/27) chunks, and rejects overlaps and nonzero filter masks. Every block-chunk `[offset, size]` was cross-checked at author time against the third-party LINDI index.
- Natural record: one session movie. A full session is 8,161-17,876 frames, 3.0-6.6 GB raw. The bounded subset follows a block rule fixed before looking at any content, the same for every session: whole chunks 100-105, frames 2700-2861 (90.0-95.4 s into the movie). The six chunks are inflated to exactly 9,980,928 bytes each and joined in stored order as whole frames. There is no tiling, and sessions are never concatenated.
- Values: the bytes are copied exactly as stored. They carry a fixed upstream level mapping: 35 codes (7, 14, ..., 70, 78, ..., 248) never occur, so 221 levels are used. The judge found that the gap set equals exactly `floor(1.164*v)` clipped to 255, the BT.601 limited-range luma expansion (255/219). There are clipping pile-ups at 0 and 255. This is a deterministic, standard video-decode step present in the published values, so the series counts as native as deposited. The recipe does not undo it.

## Accepted output

- Samples: 11, one per OnePhotonSeries session: 4 of Ca-EEG2-1 (FC, NeutralExposure, OfflineDay2Session1, Recall1) and 7 of Ca-EEG3-4 (FC, NeutralExposure, OfflineDay1Session1, OfflineDay2Session1, Recall1-3). Week.nwb holds only DSI telemetry and is excluded. This is the whole population.
- Sample shape: `[162, 608, 608]` uint8, 59,885,568 values (bytes) each.
- Primary values and bytes: 658,741,248. Median per sample: 59,885,568.
- Per-sample mean 51.58-66.89, distinct values 146-221, max 172-255, mode share 1.3-3.9%.
- Pooled used levels: 221 of 256.
- Aggregate SHA-256 of the samples concatenated in index order: `a927c3c1ffa91c63696618f8453020559dc2d0f892d415eb196641272d66ceba`
- Strict v2 (driver): OK, best_bf 1.935 (`zl.tokenize_numeric_sorted`), production gap -4.95%, mode share 2.05%.
  - Nearest: local RSTN SRS band A at fdist 0.264 (d_bf 2.9%, c_top3 8.6%, not a clone).
  - Next: tr_ood SRS band A at 0.274, remoscope brightfield at 0.275.
  - No redundant series, sibling clones, fill warnings or interleave warnings.

## Judge checks

- **Gate:** `python3 tools/autocollect/gate.py staging/dandi_000718_miniscope_v4_onephoton_raw_frames_u8` passed with no warnings.
- **Verify:** I ran `bash staging/<id>/verify.sh` (21.5 s) and it passed. It includes the synthetic HDF5 self-test with all rejection cases, and an independent re-inflation and byte comparison of all 11 samples with all 66 chunk SHA-256 pins enforced (0 unpinned).
- **Offline build:** build.sh only re-runs meta-plan, inventory and build on local files.
- **Download code is current:** download.sh and range_lib.sh have not changed since the driver download (11:51). The builder transcripts show the edits after the download: the chunks.tsv SHA pins, filled from the download inventory with the 11 pre-pinned chunk-100 values matching; an extra unpinned check in verify_frames.py; and docstring-only edits to miniscope.py. No credentials appear in any script.
- **Bytes** (stdlib Python on all 11 samples):
  - Histograms show the identical 35-code comb in every sample. Codes missing outside the comb sit only at each sample's sparse top end.
  - FC c2ca0ae4 has 2,768 values at 255 against 123-166 at each of 251-254.
  - In LED-1 sessions count(0)/count(1) is 1.30-2.68. The docs say 1.4-2.7.
  - LED-12 OfflineDay2Session1 also has a zero pile-up (230,968 zeros, ratio 1.27); the docs attribute the zero pile-up to the LED-1 mouse only.
  - Neighbour MAD is 3.7-4.5 against 31-42 at a half-row offset (row stride correct).
  - Corners 0.4-24, centre 100-121 (vignetting).
  - Temporal MAD 3.0-4.0, with no identical consecutive frames.
  - Same-mouse sessions share a field of view but are independent recordings, with no byte duplicates.
- **Level mapping:** the gap set equals `floor(1.164*v)` for v in 0..255, clipped to 255. Other candidate mappings did not match.
- **Rights:** I fetched the version JSON live: CC-BY-4.0, dandi:OpenAccess, 20 files.
- **Novelty:** `novelty.py --url` crashes on a malformed corpus URL (`https://www.exomol.com${links[0]}`), so I ran it through a /tmp wrapper that skips that URL. Results:
  - URL matches: only other DANDI recipes of different quantities.
  - Term matches: this staging recipe and the rejected Minian V3 attempt.
  - `--type` and `--instrument` return 0. `--archive dandi` returns `dandi_001337` (2P photon counts).
  - Downstream: no match.
- **Homogeneity in feature space** (`strict_v2.extract_v2_vector` against the 743-entry 8-bit library):
  - The LED-12 and LED-1 group vectors are 0.090 apart.
  - Group nearest neighbours: LED-12 at 0.244 (cov_hillshade), LED-1 at 0.268 (SRS band A), pooled at 0.265.
  - The intra-family spread of three LED-1 samples (0.53-0.66 from pooled) comes entirely from the discrete `log_sg_cv` feature. The other 19 features stay within 0.26 z.

## Residual notes (non-blocking)

- The docs give the LED-1 count(0)/count(1) range as 1.4-2.7 (measured 1.30-2.68) and the scale as "roughly 255/220" (measured 1.164 = 255/219). They also omit the zero pile-up in LED-12 OfflineDay2Session1.
- The README says this source satisfies the Minian retry condition without noting that the "unstretched" clause is not literally met. The Regime section does record the shared comb.
- The series id keeps "raw" in the NWB sense of unprocessed acquisition data; the text states that the values are not unmodified sensor digital numbers.
- `novelty.py` should guard `normalize_url` against malformed corpus URLs. This is tooling, not part of this recipe.
