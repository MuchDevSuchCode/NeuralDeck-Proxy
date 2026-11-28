# Improvements to look at later

Candidates for this box (Ryzen AI Max+ 395, Radeon 8060S `gfx1151`, 128 GB
unified memory), found on [ai-tldr.dev](https://ai-tldr.dev/) on 2026-11-27.
The figures are the makers' own claims as the site reports them; none has
been measured here. Already done from the same list: the
[llama-cpp-rdna-boosts](https://github.com/stew675/llama-cpp-rdna-boosts)
build as the `rdna` backend, and Inkling 2 Mini.

## Worth revisiting

### Ling-3.2-air (inclusionAI / Ant Group)

- 124B MoE, 5.5B active; MIT; 256K context; text, image and video in.
- Kimi Delta Attention (35 layers) and Gated MLA (7 layers); 512 routed
  experts, 8 active plus 1 shared.
- Claimed: OmniDocBench 1.5 92.3, MMMU-Pro 79.0, AA Intelligence Index 23.
- A 4-bit quant would be ~70 GB, which fits in memory; the few active
  parameters should decode fast.
- **Blocked on:** no GGUF yet, and llama.cpp probably lacks its attention
  layers. The published serving recipes are multi-GPU SGLang/vLLM.
- **When to look again:** once a GGUF appears. The deck's architecture check
  will say which build can load it.
- https://ai-tldr.dev/models/ling-3-2-air/

### Newer quants of Qwen3.8-27B

- Unsloth Dynamic v3.1 GGUFs (2026-11-11):
  https://ai-tldr.dev/releases/unsloth-dynamic-3-1-qwen3-8-27b/
- NariQ 3-bit in ~10 GB (2026-11-20):
  https://ai-tldr.dev/releases/nari-labs-nariq-qwen3-8-27b/
- **Why:** the Q8 here is a dense 27B and slow to decode. A good 4-5 bit
  dynamic quant could roughly double the decode rate for a small quality
  cost, so A/B a UD-Q4_K_XL or UD-Q5_K_XL against the Q8.
- **Needs:** disk space. The root filesystem was 97% full on 2026-11-28.

## Probably not, noted for completeness

| Item | What it is | Why not now |
| --- | --- | --- |
| [OCRia-nano-1](https://ai-tldr.dev/releases/llamaindex-ocria-nano-1/) (LlamaIndex) | ~8M-parameter ONNX OCR, layout and table models on CPU inside LiteParse; ~0.4 s per page; ParseBench-2 59.2 | Only useful if scanned PDFs read badly in chat. Free commercial use only under $2M in revenue and funding. `pip install liteparse && lit models pull ocria-nano` |
| [tiny-voca](https://ai-tldr.dev/releases/n4ze3m-tiny-voca/) | 4.5M-parameter TTS, ~70x real time on CPU | Kokoro on the GPU is very likely better. Worth a listen only for a CPU-only fallback voice. |
| [vLLM v0.33](https://ai-tldr.dev/releases/vllm-v0-33-0/) and [v0.34](https://ai-tldr.dev/releases/vllm-v0-34-0/) | Faster speculative decoding; bigger default KV cache; Model Runner V1 removed | The release builds are CUDA 13 only. Wait for a ROCm image to carry them, then rebuild the patched vLLM image. |
| [Huawei MACaQ](https://ai-tldr.dev/releases/huawei-csl-macaq/) | 4-bit quantizer for GGUF, vLLM and Diffusers | Only matters for making our own quants. |
| [llama-modchip 2.4](https://ai-tldr.dev/releases/synchopate-llama-modchip-2-4-0/) | Runs a 284B DeepSeek-V4-Flash on a 64 GB CPU-only machine | For machines without a GPU. With 128 GB of unified memory there is no reason to offload to the CPU. |
| [llm.asm](https://ai-tldr.dev/releases/alesha-pro-llm-asm-bare-metal-qwen/) | Qwen3-0.6B in x86-64 assembly | A curiosity. |
