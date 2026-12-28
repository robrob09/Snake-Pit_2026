# Actual local measurements — R003

Historical dev, not independent generalization. F1 uses exact event anchor/kind/target/value/polarity; source accuracy separately. Invalid/truncated requests miss all their gold events; ambiguous historical anchors and matching known repeats are not FP. VRAM is approximate change in global nvidia-smi, not driver per-process accounting. Working-set peak is Windows RSS incl mapped pages. End-to-end per HTTP request excludes model load and cooldown; attempt-only time is NOT useful labeling throughput.

| Run | Requests | Gold games/windows | TP/FP/FN | F1 | Forum post/total | Forum author | Game mean s | Uniform mean s | Decode tok/s | Peak RSS MiB | Approx GPU Δ MiB | GPU max °C |
|---|---:|---:|---|---:|---|---:|---:|---:|---:|---:|---:|---:|
| qwen35-08b-q4-v2-16k | 21 | 6 | 0/0/59 | 0.00 | 0/6 | 0 | 5.41 | 5.61 | 199.38 | 1196 | 836 | 84 |
| qwen35-4b-q4-v2-16k | 16 | 10 | 2/37/61 | 0.04 | 0/6 | 2 | 9.45 | 2.31 | 62.65 | 3232 | 3590 | 89 |
| qwen35-4b-q4-v3-16k | 24 | 10 | 7/41/56 | 0.13 | 6/6 | 6 | 10.33 | 8.89 | 62.13 | 3202 | 3351 | 87 |
| qwen35-4b-q4-v3-windows-8k | 37 | 37 | 7/14/15 | 0.33 | 0/0 | 0 | 1.41 | — | 59.95 | 3221 | 3023 | 83 |
| qwen35-9b-q4-v3-16k | 24 | 10 | 6/12/57 | 0.15 | 6/6 | 6 | 4.72 | 5.17 | 40.22 | 5473 | 4801 | 86 |
| qwen35-9b-q4-v3-16k-think | 2 | 0 | 0/0/0 | 0.00 | 1/2 | 1 | — | — | 19.24 | 5538 | 4181 | 80 |
| qwen4-heretic-smoke-8k | 2 | 1 | 0/0/1 | 0.00 | 0/1 | 0 | 33.86 | — | 28.60 | 17340 | 2842 | 72 |
| qwen4-heretic-v2-8k | 3 | 1 | 0/2/1 | 0.00 | 1/2 | 2 | 29.21 | — | 27.35 | 17522 | 2825 | 75 |
| qwen4-heretic-v3-8k-think | 2 | 0 | 0/0/0 | 0.00 | 2/2 | 2 | — | — | 29.54 | 17619 | 2825 | 77 |

## Timing / validity

| Run | Game ok / attempted | Forum ok / attempted | Uniform attempts | Failed uniform | Attempt-only 118987 archive days 24/7 |
|---|---:|---:|---:|---:|---:|
| qwen35-08b-q4-v2-16k | 0/15 | 2/6 | 8 | 8 | 7.72 |
| qwen35-4b-q4-v2-16k | 8/10 | 5/6 | 1 | 0 | 3.19 |
| qwen35-4b-q4-v3-16k | 15/18 | 6/6 | 9 | 1 | 12.24 |
| qwen35-4b-q4-v3-windows-8k | 37/37 | 0/0 | 0 | 0 | — |
| qwen35-9b-q4-v3-16k | 18/18 | 6/6 | 9 | 0 | 7.12 |
| qwen35-9b-q4-v3-16k-think | 0/0 | 2/2 | 0 | 0 | — |
| qwen4-heretic-smoke-8k | 0/1 | 1/1 | 0 | 0 | — |
| qwen4-heretic-v2-8k | 1/1 | 2/2 | 0 | 0 | — |
| qwen4-heretic-v3-8k-think | 0/0 | 2/2 | 0 | 0 | — |

Individual `evaluation.json`, `outputs.jsonl`, `resources.jsonl`, `server.log`, `config.json` and `sessions.jsonl` are in `AppData/semantic-analysis/model-pilot-20261223/runs/`. Per-run `forum_predictions_for_manual_review` contains actual text, not an automatically validated legal judgment. Do not rank metrics from different profiles/sample sizes as if paired. The same 4B/9B V3 common whole-game list enables a direct comparison. `paired-window.json` compares matching target anchors only.
