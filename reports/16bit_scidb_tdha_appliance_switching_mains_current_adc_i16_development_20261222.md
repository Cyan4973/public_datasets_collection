# TDHA household-appliance switching mains-current int16 development

## Outcome

Accepted `scidb_tdha_appliance_switching_mains_current_adc_i16`. Each sample is the raw AD7606 16-bit ADC current codes of one TDHA recording session, from ScienceDB 10.57760/sciencedb.13172 version V6.

This is the first socket-level appliance current waveform in the corpus. The only nearby electrical point-on-wave family is `figshare_oscgrid_comtrade_raw_adc_i16`: substation relay-protection CT/VT codes at 1.6 kHz, 32 samples per cycle. TDHA instead records per-appliance current at 1,024 samples per 20 ms cycle while relays switch the loads on and off every 10 s. Novelty kind: new source (new archive, instrument line and load regime in the electrical waveform modality).

## Source and rights

- **Source:** Science Data Bank dataset `876623ff38634ccb8426b07146720914` (TDHA), version V6.
- **Deposit:** 24 files, 44,914,068,756 B: 22 per-appliance ZIP archives, README(en).md and SocketRecord.xlsx.
- **Pinning:** `archives.tsv` pins 22 archives: fileId, exact size, ZIP64 flag, and central-directory offset, size and SHA-256 (Aggregate.zip is ZIP64). `members.tsv` pins 176 members: 89 session CSVs and 87 event-label CSVs, all DEFLATE, with CRC-32, sizes and local-header offsets.
- **License:** CC BY 4.0. The DataCite rightsList for the DOI has `rightsIdentifier = cc-by-4.0` (SPDX) and the legalcode URI. The ScienceDB landing-page JSON-LD declares `"license":"https://creativecommons.org/licenses/by/4.0/"`. download.sh re-checks DataCite version V6 and cc-by-4.0 on every run.
- **Access:** anonymous HTTP range GETs to download.scidb.cn. No credentials.
- **Personal data:** none (lab rig in a simulated home, HomeID 1).

## Shape and conversion

**Natural record.** One session CSV, i.e. one appliance setting switched for 20–40 minutes, one aggregate run, or one background run. Members are 13.8–749 MB compressed (0.06–2.5 GB of text), so each sample is a fixed leading slice: 8,388,608 compressed bytes after the member's own local-header data offset. This follows the accepted leading-range precedent (ATLAS evgen, MaxOne HD-MEA, ROdare CeBr3 PMT).

**Decode steps.**
1. Raw-inflate the slice with `zlib.decompressobj(-15)`.
2. Drop the row cut at the slice boundary.
3. Validate every complete row strictly: sequential id, HomeID 1, RecvTime format, InternalIndex 0..255, Channel 1/2, Rate 1024, exactly 1,024 integers inside int16, and balanced current/voltage cycle counts. Any violation fails the run.
4. Validate Channel-1 (voltage) rows, then drop them.
5. Concatenate the Channel-2 (current) rows in file order and write them as little-endian int16, with no scaling, offset removal or resampling.

**Excluded.** Timestamps, ids and event labels are not emitted. The labels are used only to count switching events per window in the index.

## Accepted output

- Samples: 89
  - 80 single-appliance sessions (20 settings × 4)
  - 7 Aggregation runs
  - 2 background runs (5 relays / no relay)
- Primary values: 320,869,376
- Primary bytes: 641,738,752
- Values per sample: min 2,384,896, median 3,709,952, max 4,107,264
- Cycles per sample: 2,329–4,011 (about 47–80 s)
- Code range: −15,423..16,479
- Labelled switching events inside the windows: 552 in total, 1–8 per appliance sample
- InternalIndex discontinuities: 1 (Egg-boiler_3), counted in the index, not repaired
- Download footprint: about 750 MB (22 × 64 KiB tails, 312 KB of label blocks, 89 slices)
- Index `samples.jsonl` SHA-256: `db45000a71979c3245cc1c14c623c991005e738bc1af9bfdbe67862567948659`

## Judge checks

- **Gate:** `gate.py` PASS, no warnings.
- **Verify:** I re-ran `verify.sh`; it exited 0 with `VERIFY OK: 89 samples, 641738752 bytes`. It is an independent re-derivation (its own struct parse, chunked inflate, csv.reader) that byte-compares every sample.
- **Build is local:** build.sh reads only local `.prefix` files and members.tsv, and the scripts' Python code does no network I/O.
- **Bytes** (6 samples unpacked with `struct`):
  - The |diff| statistics across 1,024-value row boundaries equal the within-row ones (median/p99 1/28 vs 1/28 and 1/114 vs 1/116). The rows form one continuous waveform with no voltage interleaving.
  - There is no clipping pile-up at the extremes.
  - Per-cycle RMS shows the 10 s relay on/off pattern: off about 1–3 codes; on about 170 for the displayer, about 6,000 for the microwave, about 9,700 for the water heater.
  - The off-state baseline of −14..−22 is shared by appliance, aggregate and background files, so the code scale is one.
  - The odd-LSB fraction is 0.500 and the low bits are dense, so codes are not widened.
  - No sampled 1,024-value block repeats across files.
- **Background samples:** 14 and 43 distinct codes, top code at most 0.204, about 2.5% of the values. This is genuine rig noise and is acceptable.
- **Rights:** DataCite JSON read locally (cc-by-4.0, V6), and the landing-page JSON-LD probed (CC BY 4.0).
- **Novelty:** no scidb/TDHA match in recipes, registry, ledger or downstream. `--type/--instrument/--archive` returned 0/0/0. (`novelty.py --url` crashed on the DOI URL, a tool bug, so I grepped manifests by hand.)
- **Strict v2 (driver):** OK. Nearest is IRIS FUV i16 at fdist 0.396 and d_bf 0.877; no redundant, sibling, fill or interleave flags.
- **Cosmetic note:** the manifest `representation_notes` still quotes the scout's probe range (−15,406..12,987). The realized range is −15,423..16,479.
