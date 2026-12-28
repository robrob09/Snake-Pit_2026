# R003 — sources, 23.12.2026

Model/file sizes in decimal GB unless explicitly measured MiB. Model cards establish identity, architecture, intended use and published quantizations, not SnakePit quality or runtime RAM. Community GGUFs are conversions; check exact file hash. Only locally logged runs are experimental results.

| Source | Relevance |
|---|---|
| https://huggingface.co/Qwen/Qwen3.5-4B | Dense small multilingual model, candidate for bulk analysis. |
| https://huggingface.co/Qwen/Qwen3.5-9B | Dense intermediate quality candidate. |
| https://huggingface.co/Qwen/Qwen3.5-35B-A3B | 35B total/3B activated; MoE candidate; 262144 native context as published, not practical allocation here. |
| https://huggingface.co/Qwen/Qwen4-35B-A3B | Latest Qwen4 official checkpoint, not equivalent to installed Heretic variant. |
| https://huggingface.co/blog/qwen4 | 35B main parameters, about 3.8B active plus 20.5B PLE; hybrid QSA/DeltaNet, PLE lazy-load. |
| https://huggingface.co/ggml-org/Qwen4-35B-A3B-GGUF | Q4_K_M 32.9 GB, Q2_K 27.9 GB, Q8_0 49 GB; lazy PLE, llama.cpp support. |
| https://huggingface.co/twoody/Qwen3.5-4B-GGUF/blob/main/Qwen3.5-4B-Q4_K_M.gguf | Actual local 2.783 GB file, SHA256 b7508d8b4a652bc020a439aafdd4ce1527d49774865ce3334a43b16dbeaa90ca verified. Source checkpoint revision and converter given. |
| https://huggingface.co/ggml-org/Qwen3.5-4B-GGUF | Official ecosystem GGUF alternative Q4_K_M 3.03 GB; not identical to tested file. |
| https://huggingface.co/notschmee/Qwen3.5-0.8B-GGUF | Tested Q4_K_M, local SHA256 be5b3cb8c2f3ebd791349c9c775ea38950f23a2b9e792ca2f0411597dd172988. |
| https://huggingface.co/gguf/Qwen3.5-2B-GGUF | Q4_K_M 1.31 GB, Q5_K_M 1.45 GB; alternative speed candidate, not measured. |
| https://huggingface.co/Canfield/Qwen3.5-9B-Q4_K_M-GGUF | Exact 5,627,044,256 B copy of lmstudio-community conversion, expected SHA256 cd76ec205963b3b33350093e6904d9de16c4e666fd104e1f632d25c7f15f2a13. |
| https://huggingface.co/cmp-nct/Qwen3.5-35B-A3B-GGUF | Examples Q3_K_M 16.7 GB / Q4_K_M 19.9 GB. Total artifact size not active parameters. Some listed quants include base checkpoint; verify source instruct model before use. |
| https://huggingface.co/zai-org/GLM-4.7-Flash | Independent 30B-A3B open MoE candidate. |
| https://huggingface.co/unsloth/GLM-4.7-Flash-GGUF | Q3_K_M 14.6 GB, Q4_K_M 18.3 GB, IQ4_XS 16.3 GB. Model card notes llama.cpp looping fix; use current compatible build. |
| https://huggingface.co/google/gemma-4-E4B-it | Multilingual family alternative, effective 4B is not total storage parameter count. |
| https://huggingface.co/ggml-org/gemma-4-E4B-it-GGUF | Total 8B params, Q4_0 4.59 GB, optional small MTP sidecar; partial offload for 4 GiB background cap. Separate from Gemma base. |
| https://github.com/ggml-org/llama.cpp/blob/master/tools/server/README.md | CPU expert placement, GPU layer count, `/v1/chat/completions`, context, response format, KV cache; actual installed build help supersedes current upstream options. |
| https://huggingface.co/cointegrated/rubert-tiny2 | Russian compact encoder, 2048 max length, 118 MB safetensors, task fine-tuning required. |
| https://huggingface.co/sergeyzh/rubert-mini-sts | Russian 32.4M encoder alternative; published CPU/GPU timing not transferable to VPS. |
| https://huggingface.co/intfloat/multilingual-e5-small | 12 layers, 384-dim multilingual embeddings, stronger retrieval baseline but larger than tiny Russian encoders. |
| https://onnxruntime.ai/docs/performance/model-optimizations/quantization.html | Dynamic/static INT8, QDQ/QOperator, transformer preprocessing, calibration and accuracy validation. |
| https://scikit-learn.org/stable/modules/generated/sklearn.feature_extraction.text.TfidfVectorizer.html | Sparse char/word n-gram baseline. |
| https://catboost.ai/docs/en/concepts/r-reference_catboost-predict | CPU inference, feature identity, thread count; tree runtime/model size depends on training. |

Forum evidence: prior R001 `rules-research/CASE_REGISTER.tsv` and saved `forum-probe.json`. Historical game data: existing public-work index and previous development labels; all data stays local. No claim of independent court verification or true hidden role knowledge.
