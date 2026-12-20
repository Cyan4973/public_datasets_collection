# comma2k19 (commaai, MIT) 2017 Toyota RAV4 Powertrain CAN: Native 8-bit Accelerator-Pedal Position Codes (GAS_PEDAL msg 0x2C1, bits 55|8, 0.005 per code, ~31.5 Hz), One One-Minute Drive Segment per Sample, Chunks 1-2 (all RAV4 segments), UInt8

- Candidate id: `comma2k19_rav4_can_gas_pedal_u8`
- Width: uint8
- Quantity: Driver accelerator-pedal position as the raw 8-bit CAN code (GAS_PEDAL.GAS_PEDAL, byte 6 of arbitration ID 0x2C1, scale 0.005 so 200 = full pedal), in bus time order
- Source: https://huggingface.co/datasets/commaai/comma2k19
- Resources: https://huggingface.co/datasets/commaai/comma2k19/resolve/4bff77c7254c654c28d4c2726186b4e825adccee/raw_data/Chunk_1.zip, https://huggingface.co/datasets/commaai/comma2k19/resolve/4bff77c7254c654c28d4c2726186b4e825adccee/raw_data/Chunk_2.zip, https://raw.githubusercontent.com/commaai/openpilot/v0.5.13/opendbc/toyota_rav4_2017_pt_generated.dbc, https://raw.githubusercontent.com/commaai/comma2k19/master/README.md
- License: MIT
- License evidence: https://raw.githubusercontent.com/commaai/comma2k19/master/LICENSE
- License quote: MIT License / Copyright (c) 2018 comma.ai (the HF dataset card is also tagged license:mit; the openpilot v0.5.13 DBC used only as layout reference is MIT too)
- Natural record: One comma2k19 one-minute drive segment (route|time/segment) of the RAV4 dongle b0c9d2329ad1606b. Its processed_log/CAN/raw_can/{address,data} NPY members are filtered to address 705 (0x2C1), and data byte 6 is emitted as one uint8 per frame (~1,890 values per segment).
- Estimated samples: 382
- Estimated primary values: 720,000
- Estimated download bytes: 245,000,000
- Estimated primary bytes: 720,000
- Decode path: Use the pinned approach of the accepted comma2k19 recipes. curl range-fetch the Chunk_1/2 ZIP64 central directories (cd_offset/cd_bytes are already pinned in datasets/comma2k19_global_pose_ecef_positions_f64/chunks.tsv: chunk1 8729526953+1725354, chunk2 9052667628+1806386). Locate the raw_can/address (<i8 NPY, deflate) and raw_can/data (|S8 NPY, deflate) members per RAV4 segment and range-fetch only those (~620 KB per segment). Then decode in stdlib: zlib raw-deflate, NPY header parse, array('q') addresses, select rows where address==705, take byte 6 (big-endian start bit 55, length 8). Validated on segment 2018-07-30--13-44-30/8: 135,480 frames, 1,890 at 0x2C1; byte6 range 0-133, 57% zeros; byte0 bit3 (GAS_RELEASED) agrees with pedal=0.
- Novelty kind: new_source
- Measurement type: vehicle_telemetry
- Instrument line: 2017 Toyota RAV4 powertrain CAN bus (comma EON + panda logger), toyota_rav4_2017_pt_generated DBC layout at openpilot v0.5.13
- Archive collection: huggingface.co/commaai
- Novelty evidence: novelty.py --terms rav4 gas_pedal pedal: no recipe, registry, ledger or downstream match except unrelated cycling cadence and F1 throttle. The accepted comma2k19_civic_can_steer_angle_rpm_i16 uses only Civic chunks 3-10 and explicitly excludes chunks 1-2 ('RAV4: other car, other DBC'). comma2k19_global_pose uses frame_positions members, not raw_can. So these are different source files, a different vehicle and a different DBC, not a width or column re-slice of ingested files. vehicle_telemetry 8-bit members are OpenF1 car_data, AEGIS OBD PIDs and Digitraffic train GPS speed; none is a 30 Hz driver pedal stream.
- Homogeneity: One vehicle (single dongle), one CAN message, one signal, one scale (0.005 per code), and a fixed ~31.5 Hz bus rate. All segments are the same regime. Single scalar series, no sibling channels.
- Risks: (1) Small total primary (~0.7 MB) because the RAV4 portion of comma2k19 is only ~380 minutes. It is the whole population and clears the floors (median ~1,890 values per segment), but downstream may weight it lightly. (2) 0x2C1 is absent from current opendbc master, so the layout must be pinned to the historical openpilot v0.5.13 DBC (live, 200). (3) Possible Strict v2 proximity to openf1_throttle_u8 or the AEGIS OBD PIDs. On the probe it is smooth with zero runs (57% zeros, 82% zero deltas, xz 0.24, H0 3.53) at 31.5 Hz, unlike 3.7 Hz F1 throttle that is full-throttle heavy. (4) Builder should confirm 0x2C1 is present in every chunk-2 segment and drop segments with fewer than 1,000 frames.
- Probe evidence: Range GET of the Chunk_1 central directory (1,725,354 B): 11,209 entries, 188 RAV4 segments each with raw_can/address and raw_can/data members. Range-fetched one segment's address (135 KB) and data (483 KB) members, deflate+NPY decoded with stdlib: 0x2C1 at 1,890 frames/min, byte6 pedal 0..133. Chunk_2 one-byte range GET: 206, content-range bytes 0-0/9054474112. LICENSE fetched (MIT, comma.ai 2018). The HF API reports license:mit.

Proposed by the autocollect scout on 2026-12-19 (transcript `.data/pipeline/logs/scout_8bit/scout.20261219_225631_728161.jsonl`).
