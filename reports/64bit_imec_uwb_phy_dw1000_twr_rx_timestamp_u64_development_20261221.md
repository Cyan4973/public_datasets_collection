# imec UWB PHY Settings DW1000 ADS-TWR RX timestamp uint64 development

## Outcome

Accepted `imec_uwb_phy_dw1000_twr_rx_timestamp_u64` after one repair cycle. The repair touched documentation and index metadata only; the payload is unchanged.

The recipe emits the tag-side receive timestamp T4 from the imec-IDLab (Ghent University) UWB PHY Settings campaign:
- T4 is the Qorvo DW1000 LDE-adjusted RX_STAMP of the anchor's response message in asymmetric double-sided two-way ranging (ADS-TWR).
- It is the full-resolution 40-bit system-time counter, at 1/(128 × 499.2 MHz) ≈ 15.65 ps per tick.

This family is distinct from the accepted `imec_uwb_tdoa_racks_dw1000_cir_i16`, which takes channel-impulse-response taps from a different share (7FpmH2WqGNYdjcE) and a different campaign.

## Source and rights

- Data: imec iLab.t Nextcloud public share `rFWMHfD5WaD6HWy`, folder `Processed files (csv)/`, files `office_lab_node_01..15_short.csv`.
  - Total size: 253,145,666 B.
  - Per-file size and sha256 are pinned in `scripts/common.py`.
  - Access is anonymous WebDAV with the header `X-Requested-With: XMLHttpRequest`.
- License: Apache-2.0. The creators' Hugging Face card `iwine-ugent/uwb-positioning-datasets`:
  - is pinned at revision `d813ce72783241142102723b77c09c0f5fa165d1` (README sha256 `bb3c2706…28cd`, identical to the live card);
  - declares `license: apache-2.0` in its front matter;
  - links exactly this share in its "UWB PHY Settings Dataset" section;
  - says "The data is the folder `processed files`".
- This is the same rights chain under which the CIR i16 recipe was accepted.
- Citation: Coppens, Shahid, De Poorter, IEEE TCCN 10(1):64–79.

## Shape and conversion

- **Natural record.** One sample per tag-node file. Each file is one continuous tag session:
  - `slot_ID_tag` never decreases.
  - It advances by a median of 5 slots across block boundaries (minimum 4) and by 1 within blocks.
- **Block structure.** Each session is a sequence of (anchor, PHY-setting) blocks of at most 505 tries (`maximumtries = 505`):
  - 2,059 blocks in all, 55–242 per file, median 503 rows.
  - Within a block, T4 advances one slot per row. The slot length depends on (preamble, bitrate): 26.767e9, 26.942e9, 27.092e9, 27.267e9, 27.541e9 or 27.866e9 ticks.
  - The counter wraps at 2^40 about every 40 rows.
  - At 1,829 of the 2,044 block boundaries, the DW1000 is re-initialised and the counter restarts near zero.
- **Conversion.** `int()` of the `T4` column (found by exact header name), packed as `<Q` in row order. No unwrap, delta or splice.
- **Not emitted:**
  - T1 and T5: scheduled TX times on the 512-tick lattice.
  - T2, T3 and T6: anchor-clock siblings.
  - RAWT*: coarse register copies.
- **Unit check.** The tick unit is established from the data: the ADS-TWR ToF reproduces the published `distance` column within 2 mm on 847,459 of 847,464 rows. Build and verify enforce this check per file.
- **Realized scope.** All 36 channel × bitrate × preamble × PRF combinations; 4 `txpower_tag` words (57 five-tuples); 3–12 anchors per tag file. The 72 configurations and 14 anchors are documented as attempted, not realized.

## Accepted output

- Primary samples: 15, all tag-node files
- Primary values: 847,464, every source row (0 dropped)
- Primary bytes: 6,779,712
- Sample sizes: minimum 21,854 values (node 04), median 50,581 (node 11), maximum 104,757 (node 03)
- Value range: 72,247,637 (node 13) to 1,099,271,396,622 (node 10); bit length 40
- Index metadata: in-block counter wraps 20,558; boundary decreases 2,007; configuration blocks 2,059
- Strict v2: OK
  - Nearest neighbour: `hf_olmo_power_telemetry_phase_start_mono_ns_i64` (fdist 0.333, d_bf 0.12, c_top3 0.19)
  - Best depth-3 ratio: 3.74 (`zl.delta_int`)
  - Production gap: −1.01%

## Judge checks

- **Gate.** `gate.py` PASS with no warnings.
- **Verify.** I ran `verify.sh` myself: byte-for-byte re-derivation with `csv.DictReader` passed on all 15 nodes. The wrap, restart and block counts match both the index and `ingest_stats.json`.
- **Payload unchanged.** Node 01's sha256 prefix `413e64fb3fcf10df` matches the first judge's transcript.
- **Bytes (`struct`, all 15 files).**
  - Top 3 bytes are always zero, and 99.6% of values are at least 2^32, so uint64 is the honest width.
  - Byte 4 and the low byte each take all 256 values.
  - Mode share is at most 0.006% per file.
  - Modular steps have p05/p50/p95 of 2.6767e10/2.7267e10/2.7866e10.
- **Facts recomputed from the 15 CSVs.** The following all match the repaired manifest and README:
  - 2,059 blocks and the per-file block counts
  - 1,829/2,044 restarts
  - the six slot lengths
  - T4−RAWT4 p01..p99 of −16,531..−14,920
  - in-block second differences p05..p95 of −259,575..+379,381 (about 17 bits of residual per value)
  - 36 combinations, 4 TX-power words, 57 five-tuples, 3–12 anchors per file
  - 0 decreases of `slot_ID_tag`
- **Minor note.** The README's "100%" ToF match is really ≥99.9975% per file (5 rows deviate). This is not material.
- **Rights.** I read the pinned card's license front matter and PHY section, and confirmed the pinned card equals the live one. No credentials are in any script.
- **Novelty.** The share token appears only in this recipe. The DW1000 hits are the CIR i16 recipe and its downstream mirror. Comparable 64-bit device-tick time-tag families exist, hence `new_content_same_modality`. `novelty.py --url` crashes on an unrelated corpus URL (a tooling issue).
- **Breadth.** Redundant series, sibling clones, fill warnings and interleave warnings are all empty in the Strict v2 output.
