# RedHatAI TinyLlama-1.1B-Chat 2:4 SparseGPT-pruned MLP down_proj weights (float16)

Source: [`RedHatAI/TinyLlama-1.1B-Chat-v1.0-pruned2.4`](https://huggingface.co/RedHatAI/TinyLlama-1.1B-Chat-v1.0-pruned2.4),
pinned at revision `25448498ef255a894a700033b95bf5ce14bce63b`, file
`pytorch_model.bin` (2,200,164,718 B, LFS sha256 `713193f5…5306e4`).
This is TinyLlama-1.1B-Chat-v1.0 pruned one-shot with SparseGPT (Neural Magic
SparseML) using the NVIDIA **2:4 semi-structured** mask. `recipe.yaml`:
`SparseGPTModifier sparsity 0.5, block_size 128, percdamp 0.01,
mask_structure '2:4', quantize false, targets re:model.layers.\d*$`. It was
published as a float16 checkpoint for nm-vLLM `semi_structured_sparse_w16a16`.

## License

Apache-2.0. The pinned model card front matter reads `license: apache-2.0`,
`license_name: apache-2.0` and `license_link: https://choosealicense.com/licenses/apache-2.0/`.
Hub API `cardData.license` for the pinned revision is `apache-2.0`, and the
repository is neither gated nor private. `download.sh` re-asserts these facts.
The base model TinyLlama/TinyLlama-1.1B-Chat-v1.0 is also Apache-2.0.

## What is collected

There are 22 samples, one per decoder layer. Each is the whole
`model.layers.<L>.mlp.down_proj.weight` tensor, `[2048, 5632]`
(out_features × in_features), which is 11,534,336 IEEE binary16 values or
23,068,672 bytes. That totals 253,755,392 values (507,510,784 bytes). Every
sample is the stored storage written bit-exactly (little-endian; signed zeros
kept). `source_field` in `samples.jsonl` is the exact state_dict key.

**Why only down_proj.** Every `model.layers.*` Linear was 2:4-pruned. But q/k/v/o
(2048×2048 and 256×2048) and gate/up (5632×2048) are different matrices with
different shapes and scale regimes, and putting them in one series would mix
regimes. down_proj is a single regime: same shape, same role, same recipe,
and 2:4 groups along its 5632-wide input axis. `embed_tokens`, `lm_head` and
the RMSNorm weights are not pruned and are excluded. One series is enough for
the family. The o_proj tensors could become a separate recipe later.

**Why only ranges.** The checkpoint is 2.2 GB, and only about 23% of it is down_proj.
`download.sh` never fetches the whole file. It uses HTTP Range requests on the
Hub CDN to fetch:

| range file | bytes | content |
|---|---|---|
| `ranges/zip_tail.bin` | last 65,536 | classic EOCD, ZIP64 EOCD + locator, 205-entry central directory (offset 2,200,150,776, 13,844 B) |
| `ranges/member__data.pkl.bin` | 0–27,859 | local header + `data.pkl` (27,780 B, sha256 pinned) + data descriptor |
| `ranges/member__byteorder.bin` | 27,860–27,989 | `byteorder` member (`little`) |
| `ranges/member__data__<key>.bin` ×22 | 23,068,800 each | local header + 23,068,672-byte down_proj storage + 16-byte data descriptor |

That is 507,607,126 bytes in total, plus about 9 KB of Hub metadata. Each range goes to a
`.part` file and must be exactly the expected length before it is renamed. Each attempt
must answer `206` and resumes after any bytes it already has. The pinned
`resolve` URL 302-redirects to a signed CDN URL that is valid for about 1 h. That URL is
re-resolved for every attempt, and the range is then requested from the CDN directly.
This way `--max-filesize` guards the payload: a server that ignored `Range` could
not stream 2.2 GB.

## Decode path (pure stdlib, no torch)

`scripts/tinyllama24.py`:

1. Parse the classic EOCD, the ZIP64 EOCD/locator (cross-checked) and the central
   directory from `zip_tail.bin`. Every member must be *stored* (method 0)
   and unencrypted. torch sets the data-descriptor flag (local sizes and CRC are 0),
   so sizes and CRC-32 come from the central directory. The record of a member
   spans from its local header offset to the next one.
2. In each fetched record: check the local signature, method 0 and name. Data
   starts at `30 + name length + extra length`; the extra field is torch's `FB`
   padding, which aligns the data to 64 bytes (61 bytes for `data/52`). Check
   CRC-32 against the central directory and the data descriptor.
3. Parse `data.pkl` with a restricted `pickle.Unpickler`. `find_class` allows
   only `collections.OrderedDict`, `torch._utils._rebuild_tensor_v2` and
   `torch.HalfStorage`; `persistent_load` returns a storage reference.
   The tensor name → storage key mapping comes from the pickle. The fact that
   down_proj happens to be key 7+9L is never assumed.
4. Select `^model\.layers\.(\d+)\.mlp\.down_proj\.weight$`. Assert layers
   0..21, HalfStorage, shape `[2048, 5632]`, stride `(5632, 1)`, storage offset 0,
   numel 11,534,336, member size 23,068,672, and `byteorder == little`.
5. Write the storage bytes as the sample.

`selftest` (run by `build.sh`) builds a synthetic torch-style ZIP. It has a
protocol-2 pickle with HalfStorage tensors, data-descriptor members written by
a non-seekable writer, and padded `FB` extra fields. The test splits it into
range files the same way `download.sh` does, decodes them, and checks byte
identity. It also checks CRC-corruption detection, the 2:4 checker (a 3-zero
group must be rejected), Inf rejection, and that `os.system` is refused by
the unpickler.

## Structure checks (build and verify)

Zero means binary16 `0x0000` or `0x8000`. Groups are 4 consecutive elements
along the last axis. 5632 is divisible by 4, so groups never cross rows.

- every group of 4 holds **exactly 2 zeros** (one of the 6 possible masks)
- zero fraction exactly 0.5
- no NaN or Inf
- at least 1,000 distinct binary16 codes, and min < max
- verify.sh re-derives the selection from the range files, requires byte
  identity with the source storage, recomputes all of the above, and checks
  index `min`/`max`/`min_abs_nonzero`/`max_abs_nonzero`, `negative_zero_count`,
  `distinct_codes` and `mask_pattern_counts` (min/max are computed from the
  stored binary16 codes), plus the manifest `sample_count`/`total_size_bytes`

The index also records per-sample zero-run-length histograms, high/low-byte and
high-nibble entropies, and a zlib-6 ratio, so the regime can be inspected.

## How this differs from dense float16 weights (Strict v2 risk)

Dense binary16 LLM weights are byte-equivalent to existing families. One example is
`hf_pythia160m_safetensors_f16`, rejected as a clone of downstream `susy_*` f16
columns. The surviving half of this material is ordinary SparseGPT-updated
weights and *will* look like those. The distinct part is the deterministic
2:4 zero lattice. The author-phase probe looked at the first 1,048,584 values
(about 186 rows) of layer 5 (`data/52`):

| statistic | 2:4 pruned down_proj (probe) |
|---|---|
| zero fraction | exactly 0.500 (every one of 262,146 groups has exactly 2 zeros) |
| mask patterns `xx00`, `x0x0`, `0xx0`, `x00x`, `0x0x`, `00xx` | 43,400 / 43,538 / 43,595 / 43,667 / 44,031 / 43,915 (near uniform) |
| zero run lengths 1 / 2 / 3 / 4 | 175,077 / 116,840 / 28,957 / 7,166 (never > 4) |
| negative zeros | 0 in the probe slice |
| distinct codes | 10,984 |
| high-byte entropy, all values / nonzero only | 3.32 / 4.64 bits |
| low-byte entropy, all values / nonzero only | 4.98 / 8.00 bits |
| high-nibble entropy (sign + top exponent bits) | 1.69 bits |
| zlib-9 ratio, all values / nonzero values only | 1.71× / 1.13× |
| nonzero \|w\| min / median / max | 2.5e-4 / 0.0195 / 0.135 |

So the nonzero stream alone (zlib 1.13×) is the dense regime that the
pythia rejection already covers. The added structure is a half-zero stream with a
period-4 constraint: zero runs are bounded at 4, and exactly 2 of each 4 positions
are zero. Dense weights and the 90%-unstructured Intel Prune-OFA family (32-bit)
both lack this. Whether Strict v2 features and the OpenZL oracle separate it
from dense f16 is an open question for the gate. The realized full-tensor
statistics are printed in `build.latest.log` and stored in
`filtered/<id>/ingest_stats.json`.

Realized build, all 22 whole tensors (253,755,392 values):

| statistic | realized (22 layers) |
|---|---|
| zero fraction | exactly 0.5 overall and in every sample (126,877,696 zeros) |
| mask patterns `00xx`, `0x0x`, `0xx0`, `x00x`, `x0x0`, `xx00` | 10,606,692 / 10,562,287 / 10,590,672 / 10,557,069 / 10,580,661 / 10,541,467 |
| zero run lengths 1 / 2 / 3 / 4 | 42,293,619 / 28,186,092 / 7,055,067 / 1,761,673 (never > 4) |
| negative zeros | 0 in every sample |
| distinct codes per sample | 14,246 to 15,955 |
| per-sample min / max | -0.836 to -0.389 / 0.324 to 1.016 |
| min nonzero \|w\| per sample | 1.6e-5 to 1.5e-4 |
| high-byte / high-nibble entropy per sample | 3.31 to 3.37 / 1.68 to 1.72 bits |
| zlib-6 ratio per sample | 1.680 to 1.694× |

The layers are statistically homogeneous: one regime, with no outlier layer.

## Novelty

- Measurement type `nn_weights`. At 16 bits the local corpus has dense checkpoints
  (`hf_smolllm2_135m_safetensors_f16`, BF16), the AWQ group scales
  (`hf_qwen25_7b_instruct_awq_group_scales_f16`) and activations, but no pruned
  or structurally sparse 16-bit weights. The only pruned family is
  `hf_intel_pruneofa_bert_sparse90_encoder_linear_weights_f32` (unstructured
  90%, float32). That is a different width, a different sparsity pattern and a different pruning method.
- Novelty kind: new quantity within a known modality (semi-structured sparse
  weights). It is not a new modality.

## Scripts

- `download.sh`: Hub API/card/config/recipe checks, then ranged fetch, then `validate`
  (CRC, structure and 2:4 checks)
- `build.sh`: `selftest`, then `build` (samples, `samples.jsonl`, `ingest_stats.json`)
- `verify.sh`: independent re-derivation and checks described above
