# Open-H-RF us4us ring-array USCT forearm RF int16 development

## Outcome

Accepted `hf_openhrf_us4us_ring_usct_forearm_rf_i16`. Each sample is one raw, pre-beamformed through-transmission RF transmit event. The events come from ring-array ultrasound computed tomography of the left and right forearms of 8 healthy volunteers (us4us Ltd. us4R + Draminski 1024-element, 130 mm-radius ring probe, 2 MHz, 8.125 MHz sampling).

The family differs from the accepted `hf_openhrf_ulmshare_mouse_brain_iq_i16` recipe in four ways:
- instrument: us4R + ring probe, not Verasonics + linear array;
- acquisition mode: single-element through-transmission tomography, not plane-wave pulse-echo;
- representation: real RF ADC counts, not baseband IQ;
- source files.

The bytes confirm it. Strict v2 is STRONG with nearest family `tr_ood:rousettus_vocalization_pcm_i16` at fdist 0.80, and ulmshare is not among the 10 nearest neighbours. Novelty is labelled `new_content_same_modality`, because 16-bit ultrasound channel data already exists locally and downstream.

The candidate needed one repair cycle. The first judge found that the documented receive column-to-element mapping was wrong for wrapped apertures. The repair corrected the manifest, the README and the index fields, and added an absolute byte-level check of the mapping in both build and verify. The sample bytes are identical to the pre-repair build.

## Source and rights

- Source: Hugging Face dataset `nvidia/Open-H-RF`, subset `us4us`, pinned revision `385b5b783dbbbff87dcc12c7af7a025ae39b5cd1`, in NVIDIA's zea v0.1.6 HDF5 conversion.
- Files used: the 16 in-vivo forearm files `s1..s8 × l/r` (1,887,567,872 to 1,933,770,752 bytes each), pinned by size and LFS sha256 in `files.tsv`. The Yezitronix breast phantom and the water reference are excluded.
- License: CC BY 4.0.
  - The us4us card declares `license: cc-by-4.0` and "Creative Commons Attribution 4.0 International (CC BY 4.0). Retain attribution and identify modifications when reusing the data."
  - The top-level Open-H-RF card declares `license: cc-by-4.0` and "ready for commercial or non-commercial uses".
  - The manifest carries the citation (Klimonda et al., us4us Ltd., 2026) and a modification statement (subset extraction and blosc decode; values unchanged).
- Safety: anonymised acoustic voltages from healthy adult volunteers who participated voluntarily. Subject metadata is checked (type `human`, id equal to the file stem) but never copied into samples or the index.

## Shape and conversion

- Natural record: one single-element transmit event, `raw_data[slice, tx, :, :, 0]`.
  - Shape (470 time samples, 512 receive-aperture elements): 240,640 int16 values, 481,280 bytes.
  - A whole slice (1,024 events, 493 MB) would allow only two samples under the cap.
  - The HDF5 chunk is exactly 17 whole events, so events are neither cut nor concatenated.
- Column order is native.
  - Column `j` holds element `sorted(A(tx))[j]`, where `A(tx) = {(tx+256+m) mod 1024 : m = 0..511}`.
  - For `257 <= tx <= 767` the aperture wraps, with a seam at column `tx-256`. 372 of the 816 events wrap.
  - The index records `rx_column0_element` and `rx_seam_column`.
- Decoding:
  1. `download.sh` resolves HDF5 metadata in rounds of aligned 16 KiB range blocks (superblock checksum, v1 object headers, chunk B-tree).
  2. It fetches 48 chunks by single range requests, each validated as a complete blosc1 frame.
  3. `build.sh` decodes each chunk with the zstd CLI plus a pure-Python bit-unshuffle, splits it at the 481,280-byte event boundaries and writes every event unchanged.
- Plan:
  - Slices 1, 4 and 7 (27 mm apart) per file.
  - One full chunk per slice: `ALLOWED[(3i + 17k) mod 51]`, where ALLOWED is the 60 full chunks minus the 9 chunks that contain a README-damaged transmitter.
  - The plan lands on 48 distinct ring positions.
- Damaged elements as receivers (367, 368, 390, 409, 457, 470, 739, 764, 775, 776, 792) are kept in place as native near-noise columns.

## Accepted output

- Primary series `us4us_ring_usct_forearm_rf_i16`: 816 samples, 0 excluded, all 16 files (51 each), 272 per slice, 816 distinct transmit elements.
- Primary values: 196,362,240. Primary bytes: 392,724,480.
- Download: about 152 MB in total (149,963,335 bytes of chunks plus about 2.1 MB of metadata blocks), out of 30.5 GB upstream.
- Global min / max: -31,328 / 32,764. Zero values: 19,912,371 (10.1%).
- Per-event values:
  - median |x| = 12 in every event;
  - p99 |x| 3,440-6,256;
  - 3,267-4,654 distinct values;
  - modal share 9.3-11.1%.
- Damaged-receiver columns: 4,572, peak at most 56. Smallest per-event median column peak: 5,680.
- Strict v2:
  - STRONG, best_bf 2.547, top op `zl.sparse_num`, gap -1.07%;
  - nearest `rousettus_vocalization_pcm_i16` (fdist 0.80), then DWWSSN counts (0.81) and TII WIM axle spacing (0.82);
  - no redundant, sibling, fill or interleave flags.

## Judge checks

- **Gate:** `gate.py` PASS with no warnings.
- **verify.sh** (run by the judge): VERIFY OK with 816 samples, 393,216 bit-plane probes rebuilt straight from the zstd-decompressed planes, chunk addresses re-resolved from the cached B-tree, index rows and manifest totals recomputed.
- **Reader code:** `zea_h5.py` differs from the accepted ulmshare reader only in its docstring (diff).
- **Local build:** `build.sh` reads only local files. No credentials appear in any script.
- **Bytes** (stdlib Python over all 816 samples):
  - all values are on the ×4 lattice;
  - clipping is negligible (8 values ≥ 32,000);
  - the per-column time of peak follows the ring geometry's through-transmission arc (about 24 samples at the aperture edges, about 420 opposite the transmitter);
  - adjacent events in a chunk are correlated (relative L1 difference 0.18) but distinct;
  - per-file regime statistics agree.
- **Column mapping** (verified independently): in 741/741 events that contain a damaged receiver, the damaged columns are exactly the quietest under `sorted(A(tx))`, against 444/741 under the naive `(tx+256+j) mod 1024` rule.
- **Rights:** read on the downloaded pinned us4us card and the pinned top-level card.
- **Novelty:** `novelty.py` (URL, terms, breadth keys, vocabulary) shows only ulmshare IQ i16 and nuevosono IVUS f32 as same-type families. Downstream has `ulm_l22_14v_planewave_iq_i16`. No ring or USCT RF exists at any width apart from the rejected Dartmouth k-Wave f32 simulation.
- **Minor, not blocking:**
  - The manifest's approximate "p99 |x| ~3,500-5,800" is from the probes; realized p99 is 3,440-6,256.
  - Events within a chunk come from adjacent transmitters and are correlated. This is a natural property of the acquisition, like adjacent seismic shot gathers.
