# BCO-DMO MAGI LISST-Holo in-line holograms uint8 development

## Outcome

Accepted `bcodmo_magi_lisst_holo_inline_holograms_u8`: raw 8-bit in-line (Gabor) digital holograms of open-ocean particles. They were recorded by a Sequoia LISST-Holo submersible holographic camera towed behind the Wave Glider AUV "Honey Badger" in the North Pacific subtropical gyre, June-November 2015 (MAGI project, deployment 004).

The corpus already has one hologram family, `zenodo_offaxis_dhm_holograms_u8`, a lab off-axis DHM with a periodic carrier fringe. This recipe differs in instrument, optics (in-line, no carrier), scene (natural plankton and aggregates) and archive. On the bytes, Strict v2 does not place the DHM family among the 10 nearest.

## Source and rights

- Source: BCO-DMO dataset 718403, version 1 (2018-01-05), status Final, NSF OCE-1430048.
- Archive: `RAW.zip` at https://datadocs.bco-dmo.org/dataset/718403/file/8XB0xvMuYp2MM4/RAW.zip. It is 12,256,385,706 bytes, ZIP64, with 9,142 deflated `.pgm` members (S3 ETag `7350e8c640801cd8207a107c803c964d-1169`).
- Central directory: 930,698 bytes at offset 12,255,454,910, SHA-256 `3c4fd7df29462d5ae73a9f21eea3a000793b490bb6c51a0b3deec46c398772fc`.
- License: Creative Commons Attribution 4.0. The dataset page states "**License:** Creative Commons Attribution 4.0 (https://creativecommons.org/licenses/by/4.0/)" and "Access: Unrestricted", and lists RAW.zip ("Raw holograms stored in .pgm format") as a file of the dataset. `download.sh` re-checks the license line on every run.
- Citation: Villareal, T. A., Wilson, C. (2018), BCO-DMO, http://lod.bco-dmo.org/id/dataset/718403.

## Shape and conversion

Each natural record is one hologram frame, i.e. one ZIP member `004-NNNN.pgm` of 1,922,065 bytes:
- a 17-byte header `P5\n1600 1200 255\n`;
- 1,920,000 pixel bytes;
- a 2,048-byte LISST-Holo trailer (Unix timestamp, serial `1493`, settings).

The recipe never downloads the archive whole:
1. It range-fetches the ZIP64 tail and the pinned central directory.
2. It drops the two byte-identical `004-2427 copy.pgm` and `004-4225 copy.pgm` duplicates, which leaves 9,140 canonical frames in central-directory order.
3. Slot s (0..228) takes member 40s. If that frame is degenerate (pixel range < 64 or one value covering > 50 % of pixels), the next member of the same 40-member window is used. This rule was fixed before the build.

For each member, the local header is re-parsed and must match the central directory. The member is raw-deflate inflated with length and CRC-32 checks, the header and validated trailer are stripped, and the pixel block is written verbatim as 1200 rows × 1600 columns of uint8. The holograms are not reconstructed, background-subtracted or cropped.

## Accepted output

- Canonical population: 9,140 frames, 004-0197 to 004-9382.
- Slots: 229. All filled; 4 slots needed a fallback (slots 179, 182, 183, 191).
- Degenerate (laser-off) candidates rejected: 24 (max 12-20 DN, mode share 0.68-0.93).
- Primary samples: 229
- Primary values: 439,680,000
- Primary bytes: 439,680,000, exactly 1,920,000 per sample.
- Frame timestamps: 2015-06-01T03:53:09Z to 2015-11-02T16:17:28Z; consecutive selected frames are 12.2-24.3 h apart, so each comes from a different burst.
- Per-frame mean: 92.77-117.47 DN, except slot 119 (004-4980) at 33.24 DN. That frame is partly dark (top rows about 0-2 DN, 21.35 % zeros); it passes the pinned rule and is documented.
- Distinct values per frame: 101-229. Four frames contain a few saturated 255s.
- Download footprint: 318,550,591 bytes (253 member spans, central directory, tail, dataset page).

## Judge checks

- `python3 tools/autocollect/gate.py staging/bcodmo_magi_lisst_holo_inline_holograms_u8` gives PASS with no warnings.
- I re-ran `bash verify.sh` and it passed. The synthetic ZIP64 self-test passed, including rejection of an injected corruption. The independent verifier re-derived 229 frames from the 9,140 canonical members and byte-matched every sample, the index fields and the manifest totals.
- `build.sh` reads only the cached spans under `.data/downloads/`; neither it nor `holo_tool.py build` does any network I/O.
- Bytes, from stdlib inspection of 9 frames:
  - Interior histograms are continuous (no combing), so the data is native 8-bit.
  - The Gaussian laser beam profile shows in row and column means.
  - zlib-9 compresses frames about 1.25-1.43x.
  - The difference between consecutive slots compresses no better than a single frame, so there are no near-duplicates.
- Column-parity structure: odd columns are about 9 DN brighter than even columns, while even and odd rows have equal means. That is why lag-2 correlation exceeds lag-1. It is not a Bayer mosaic. I classify it as a single-monochrome-sensor readout signature, one component, and I did not ask for de-interleaving. The driver's interleave advisory was also empty.
- Rights: I fetched the dataset page myself and confirmed CC BY 4.0 covers RAW.zip. No credentials are in any script; the short-lived presigned URL appears only in curl header dumps under the gitignored `.data/`.
- Novelty:
  - The full-URL query to `novelty.py` crashed on a corpus URL ('Invalid IPv6 URL'), which is a tool problem. A host-only query for `bco-dmo.org` found no URL matches.
  - Term and breadth-key queries match only the off-axis DHM family (`same_measurement_type=1`, same instrument line 0, same archive 0).
  - The registry and `datasets/` have no other BCO-DMO or LISST source.
- Strict v2: OK. best_bf 1.587 (top op `zl.delta_int`), gap_pct -0.21. The nearest family is `imap_glows_l1a_spin_angle_lyman_alpha_histogram_counts_u8` with fdist 0.146, d_bf 0.131 and c_top3 0.133, so it is not a clone. No redundant-series, sibling, fill or interleave warnings.
- Minor documentation note, not blocking: the README repeats the source page's "15 images in 5 seconds" per burst, but the trailer timestamps show frames about 20.5 s apart within a burst.
