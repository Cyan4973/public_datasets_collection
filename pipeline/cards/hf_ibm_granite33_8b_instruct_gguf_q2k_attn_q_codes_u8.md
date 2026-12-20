# IBM Granite 3.3 8B Instruct Official GGUF (ibm-granite, Apache-2.0) Q2_K File: Native llama.cpp Q2_K 2-bit K-Quant Weight Codes (0-3, 256-weight super-blocks with 4-bit sub-block scale and min) of the Attention attn_q Matrices (4096x4096), Unpacked from the qs Bit Planes, One Layer Matrix per Sample (all 40 layers), UInt8

- Candidate id: `hf_ibm_granite33_8b_instruct_gguf_q2k_attn_q_codes_u8`
- Width: uint8
- Quantity: Unsigned 2-bit integer weight codes q = (qs>>shift)&3, in [0,3], as llama.cpp dequantize_row_q2_K defines them (weight = d*sc*q - dmin*m). The d/dmin values and the packed scale/min nibbles are not collected.
- Source: https://huggingface.co/ibm-granite/granite-3.3-8b-instruct-GGUF
- Resources: https://huggingface.co/ibm-granite/granite-3.3-8b-instruct-GGUF/resolve/main/granite-3.3-8b-instruct-Q2_K.gguf
- License: Apache-2.0
- License evidence: https://huggingface.co/ibm-granite/granite-3.3-8b-instruct-GGUF/raw/main/README.md
- License quote: license: apache-2.0 (model card front matter). The GGUF metadata itself also carries general.license = apache-2.0.
- Natural record: One complete GGUF tensor blk.N.attn_q.weight (ggml type 10 = Q2_K, dims [4096,4096]) per sample, for all 40 layers (16,777,216 codes each).
- Estimated samples: 40
- Estimated primary values: 671,088,640
- Estimated download bytes: 222,000,000
- Estimated primary bytes: 671,088,640
- Decode path: curl range-fetches the first ~2 MB for the GGUF v3 header (362 tensors; data_start 1,746,720). A pure-Python parser takes the offset of each blk.N.attn_q.weight and asserts type==10. curl then range-fetches each span: 65,536 super-blocks x 84 bytes = 5,505,024 bytes. Per block_q2_K: scales[16], qs[64], d(f16), dmin(f16). For n in 0..1 and shift in (0,2,4,6), for l in 0..31: code = (qs[32n+l]>>shift)&3, which is element order. Write uint8. A self-test re-packs the codes into qs byte-exactly. Pin revision e40e9dd739c7be00fa965c16ce167088190ce114. If the judge prefers a smaller output, take 20 even layers (335 MB).
- Novelty kind: new_quantity
- Measurement type: nn_weights
- Instrument line: llama.cpp GGUF Q2_K k-quant, official IBM Granite release, granite-3.3-8b-instruct
- Archive collection: huggingface.co/ibm-granite
- Novelty evidence: No local, registry, ledger or downstream match for Granite or Q2_K weights (the only 'granite' hit is an unrelated drilling recipe at 64-bit). No accepted 8-bit family holds 4-symbol 2-bit weight codes. The closest is bitnet ternary i8 (3 symbols {-1,0,1}, signed, zero-heavy). Q2_K codes are unsigned 0..3 with a symmetric 1:2:2:1 profile (H0 1.915, xz 0.26), which differs from both the ternary distribution and the 16-symbol int4 families (d_bf about 0.6 against E2M1). The source is distinct from every pipeline item (IBM official repo, a different model family).
- Homogeneity: One tensor role (attn_q; all 40 layers are type Q2_K, checked in the header), one quantizer and file, identical shape in every layer. One code per weight. Scales and mins are excluded; attn_output/ffn_down (Q3_K) and attn_v (Q4_K) are excluded.
- Risks: Same ladder-sibling concern as the Q3_K candidate: near-iid symbols with low order-0 entropy. A Strict v2 clash with bitnet ternary is unlikely given the different alphabet and H0 (about 1.92 vs about 1.5), but it is not tested. Proposing it next to Q3_K means two GGUF k-quant code families in one round. They are separate sources and separate alphabets, but the judge may accept only one. A 671 MB output is large, though within the cap.
- Probe evidence: One-byte range GET: 206. An 8 MB header parse shows general.license apache-2.0, general.file_type 10 (Q2_K), 40 blocks, embedding 4096. attn_q/attn_k/ffn_gate/ffn_up are type 10 (40 each), attn_output/ffn_down type 11, attn_v type 12. blk.0.attn_q.weight [4096,4096] type 10 at offset 173792224. 6000 decoded super-blocks (504 KB): code counts 0:250557, 1:518654, 2:510796, 3:255993. H0 1.915, xz 0.260, zlib 0.279. The same probe on Qwen2.5-7B Q2_K gave H0 1.918 and xz 0.257, so the profile holds across models.

Proposed by the autocollect scout on 2026-12-20 (transcript `.data/pipeline/logs/scout_8bit/scout.20261219_235903_582486.jsonl`).
