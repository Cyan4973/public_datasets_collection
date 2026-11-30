# Microsoft BitNet b1.58 2B4T Official Checkpoint: Native Ternary {-1,0,+1} Linear-Layer Weights (unpacked from the 2-bit-packed U8 tensors) Int8

- Candidate id: `hf_bitnet_b158_2b4t_ternary_weights_i8`
- Width: int8
- Quantity: Trained ternary weight values of the BitLinear projections (q/k/v/o attention, gate/up/down MLP) of a natively 1.58-bit LLM, in {-1,0,+1}; the per-tensor bf16 weight_scale is not included
- Source: https://huggingface.co/microsoft/bitnet-b1.58-2B-4T
- Resources: https://huggingface.co/microsoft/bitnet-b1.58-2B-4T/resolve/main/model.safetensors, https://huggingface.co/microsoft/bitnet-b1.58-2B-4T/resolve/main/config.json, https://raw.githubusercontent.com/huggingface/transformers/main/src/transformers/integrations/bitnet.py
- License: MIT
- License evidence: https://huggingface.co/microsoft/bitnet-b1.58-2B-4T/resolve/main/LICENSE
- License quote: 'MIT License Copyright (c) Microsoft Corporation. Permission is hereby granted, free of charge, to any person obtaining a copy...'; model card 'license: mit'
- Natural record: One complete BitLinear weight matrix, unpacked to its logical shape: e.g. model.layers.L.mlp.down_proj.weight packed U8 [640,6912] gives int8 [2560,6912]; q/o [2560,2560], k/v [640,2560], gate/up [6912,2560]. 7 tensors per layer, 69.47 M ternary values per layer
- Estimated samples: 56
- Estimated primary values: 555,800,000
- Estimated download bytes: 139,500,000
- Estimated primary bytes: 555,800,000
- Decode path: Range GET the safetensors header (u64 length plus JSON), then each U8 '*proj.weight' tensor of the chosen layers (every 4th layer: 0,4,...,28). Unpack in pure stdlib following transformers.integrations.bitnet.unpack_weights: for packed shape [R,C] the output row block i (rows i*R..(i+1)*R-1) = ((packed >> 2i) & 3) - 1 for i=0..3, i.e. 4 values per byte stacked along dim 0. Use bytes.translate with four 256-entry tables for speed. Store as int8 C-order [4R,C]. Self-test on the docstring example and assert counts of -1/0/+1 only.
- Novelty kind: new_quantity
- Measurement type: nn_weights
- Instrument line: microsoft_bitnet_ternary
- Archive collection: huggingface.co/microsoft
- Novelty evidence: novelty.py --url https://huggingface.co/microsoft/bitnet-b1.58-2B-4T --terms bitnet ternary: no matches in recipes, registry, ledger or downstream. Existing 8-bit nn_weights (smollm2/llama Q8_0 int8, rejected Whisper QUInt8) are bell-shaped 256-level weights. Ternary trained weights are a 3-symbol alphabet with about 39% zeros: a different statistical regime.
- Homogeneity: One model, one quantization (absmean ternary, trained natively), one value set {-1,0,+1}. Taking every 4th layer (8 layers x 7 projections) caps output near 556 MB under the 1 GB cap without mixing regimes. Attention and MLP tensors may be kept as one series or split per projection type.
- Risks: The stored form is 2-bit packed U8, so the int8 output is an unpack (widening from 1.58 bits, like the 4-bit Voyager codes in u8). The packed bytes themselves are not numeric. Low per-symbol entropy (~1.57 bits) but genuine. The unpack row order must follow the transformers code (block stacking along dim 0, not interleaving); the docstring example in that file is inconsistent with the code, so trust the code. Breadth: no 3-valued signed family is known in the 8-bit corpus, so it is likely OK on zlsim.
- Probe evidence: HF API: license mit; model.safetensors x-linked-size 1,178,623,988 (HTTP 200 via 302). Header via range: 542 tensors, 210 U8 (521.0 MB) plus 332 BF16; e.g. layers.0.mlp.down_proj.weight U8 [640,6912], gate_proj U8 [1728,2560], k_proj U8 [160,2560], each with a BF16 weight_scale [1]. Fetched 200 kB mid-tensor of layer0 down_proj: 81 distinct bytes (=3^4, consistent with 4 ternary codes per byte), 2-bit code counts {1:308741 (0), 0:246034 (-1), 2:245225 (+1)}, i.e. 38.6% zeros, symmetric ±1. config.json: hidden 2560, intermediate 6912, 30 layers, quant_method bitnet.

Proposed by the autocollect scout on 2026-11-30 (transcript `.data/pipeline/logs/scout_8bit/scout.20261130_002714_698798.jsonl`).
