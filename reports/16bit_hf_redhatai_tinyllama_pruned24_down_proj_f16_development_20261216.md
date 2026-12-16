# RedHatAI TinyLlama-1.1B-Chat 2:4-pruned down_proj float16 development

## Outcome

Accepted `hf_redhatai_tinyllama_pruned24_down_proj_f16`. It is built from the official RedHatAI (Neural Magic) SparseGPT 2:4 semi-structured-pruned TinyLlama-1.1B-Chat-v1.0 checkpoint.

**What the material is.**
- Every `model.layers.*` Linear in this checkpoint was pruned one-shot by SparseGPT with the NVIDIA 2:4 mask. In each aligned group of 4 consecutive input-dimension weights, exactly 2 are hard zeros. The 2 survivors are SparseGPT (OBS) updated weights.
- The recipe collects only the 22 `mlp.down_proj.weight` matrices, one per decoder layer. They form a single shape and scale regime.

**How it differs from existing families.**
- At 16 bits the local corpus holds only dense weights: `hf_smolllm2_135m_safetensors_f16` (bf16). Dense f16 LLM weights were rejected before as clones of the downstream SUSY f16 families (`hf_pythia160m_safetensors_f16`).
- The only pruned family is `hf_intel_pruneofa_bert_sparse90_encoder_linear_weights_f32`: float32, unstructured 90% sparsity.
- The deterministic period-4 half-zero lattice makes this material byte-distinct. Strict v2 measured it STRONG: nearest family fdist 0.711, top op `zl.sparse_num`.
- The modality (NN weight tensors) is known, so this is `new_content_same_modality`: the first 16-bit semi-structured-sparse weight family.

## Source and rights

- Source: <https://huggingface.co/RedHatAI/TinyLlama-1.1B-Chat-v1.0-pruned2.4>, revision `25448498ef255a894a700033b95bf5ce14bce63b`.
- File: `pytorch_model.bin` (torch ZIP64), 2,200,164,718 B. The LFS sha256 `713193f5…5306e4` is asserted via the Hub API.
- `recipe.yaml` (sha256 pinned): SparseGPTModifier sparsity 0.5, block_size 128, percdamp 0.01, mask_structure '2:4', quantize false, targets `re:model.layers.\d*$`.
- `config.json` (pinned): LlamaForCausalLM, torch_dtype float16, 22 layers, hidden 2048, intermediate 5632.
- License: Apache-2.0.
  - The pinned model card front matter reads `license: apache-2.0`.
  - Hub API: `cardData.license = apache-2.0`, `gated = false`, `private = false`.
  - The base model TinyLlama/TinyLlama-1.1B-Chat-v1.0 is Apache-2.0 and ungated.
- No credentials are used; the material is parameters only, with no personal data.

## Shape and conversion

- Natural record: one whole `model.layers.L.mlp.down_proj.weight` tensor, [2048, 5632] (out × in) = 11,534,336 binary16 values = 23,068,672 B.
- `download.sh` fetches only HTTP ranges:
  - the 64 KiB ZIP tail: EOCD, ZIP64 EOCD/locator, and the 205-entry central directory;
  - the `data.pkl` and `byteorder` member records;
  - the 22 down_proj storage member records.
  - Total: 507,607,126 B. The full 2.2 GB file is never fetched. Every range must answer 206 with the exact length.
- `scripts/tinyllama24.py` (pure stdlib) decodes:
  - It parses the central directory and requires stored (method 0), unencrypted members.
  - It skips the local header and torch's `FB` alignment padding.
  - It checks CRC-32 against both the central directory and the data descriptor.
  - It parses `data.pkl` with a restricted Unpickler that allows only OrderedDict, `_rebuild_tensor_v2` and HalfStorage.
  - It maps tensor name → storage key from the pickle; key numbering is never assumed.
  - It asserts HalfStorage, shape [2048, 5632], contiguous stride, offset 0, and byteorder `little`.
- Each sample is the storage written bit-exactly as little-endian IEEE binary16 (`float_format = "ieee754"`).
- Fatal conditions: NaN/Inf, any group of 4 without exactly 2 zeros, or a zero fraction other than 0.5.

## Accepted output

| item | value |
|---|---|
| Series | `tinyllama_pruned24_mlp_down_proj_weight_f16` (primary, native_numeric) |
| Samples | 22 (layers 0–21) |
| Values | 253,755,392 (126,877,696 zeros, exactly 0.5 in every sample) |
| Bytes | 507,510,784 (23,068,672 per sample) |
| Mask patterns `00xx/0x0x/0xx0/x00x/x0x0/xx00` | 10,606,692 / 10,562,287 / 10,590,672 / 10,557,069 / 10,580,661 / 10,541,467 |
| Zero run lengths 1/2/3/4 | 42,293,619 / 28,186,092 / 7,055,067 / 1,761,673 (never > 4) |
| Negative zeros | 0 |
| Distinct codes per sample | 14,246 – 15,955 |
| Value range across samples | −0.8359375 … 1.015625 |
| zlib-6 ratio per sample | 1.680 – 1.694 |
| Aggregate SHA-256 (index order) | `8a78723c21508b5ec0fb155d8f33e7e6fcaa4bafeb0a0734e610d0a0e1553109` |
| Strict v2 | STRONG; nearest local `zenodo_crab_giant_pulse_sigmf_ci16` fdist 0.711, d_bf 7.3%, c_top3 12.5%; best_bf 2.19; gap −1.61% |

## Judge checks

- **Gate:** `python3 tools/autocollect/gate.py staging/hf_redhatai_tinyllama_pruned24_down_proj_f16` printed PASS with no warnings.
- **Verify:** I ran `bash verify.sh` myself and it passed (13 s). It re-derives the selection from the range files, requires byte identity with the CRC-checked storage, and recomputes the lattice, index min/max and manifest totals.
- **Local build:** `build.sh` runs only the selftest and the local decode. The script imports no networking modules.
- **Format:** I decoded layers 0/5/11/21 with `struct`.
  - The codes are IEEE f16. 0x252e is 0.0202 as f16 but 1.5e-16 as bf16.
  - Nonzero std is about 0.023, median |w| about 0.019, p99 about 0.052, and per-row std is stable.
  - Layer 5's first values match the scout's independent probe.
- **Lattice:** my own per-group check of layers 0/7/14/21 found 0 bad groups and exactly 50% zeros.
- **Width honesty:** among nonzero values, the low 3 mantissa bits are zero in exactly 0.125 of cases, and low-byte entropy is 7.998 bits. These are genuine full-precision f16 values, not bf16 values widened to f16.
- **Duplicates:** the identical-code rate between layers is 0.25, the chance level for two independent half-zero masks. Per-sample sha256 values are all distinct.
- **Rights:** I read the pinned model card and the Hub API JSON. A live Hub API probe confirmed apache-2.0 and ungated for both the pruned and base repositories. A grep of the scripts found no credentials.
- **Novelty:** novelty.py (URL, terms, type/instrument/archive) found no match outside this candidate. The registry shows the dense f16 Pythia rejection and only one pruned family (f32, unstructured).
- **Strict v2:** the redundant, sibling-clone, fill and interleave lists are all empty. The 50% zero share is below the 80% fill threshold, and it is the defining property of the material. The period-4 structure is a mask lattice, not interleaved components.
- **Homogeneity and volume:** one tensor role of one model at one shape and dtype. The 22 samples are the whole natural down_proj population of the checkpoint, at 507.5 MB, with an extraction ratio of about 1.0.
