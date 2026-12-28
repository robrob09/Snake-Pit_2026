"""Regenerate compact measured index from per-run evidence. No model selection by speed alone."""
import json, statistics
from pathlib import Path
import evaluate_pilot as e
def f(v):return '—' if v is None else f'{v:.2f}'
def main():
    dest=Path(__file__).with_name('MEASUREMENTS.md'); ss=[]
    for d in sorted((e.OUT/'runs').iterdir()):
        if not (d/'outputs.jsonl').exists():continue
        e.evaluate(d);j=json.loads((d/'evaluation.json').read_text(encoding='utf-8'));ss.append(j)
    lines=['# Actual local measurements — R003','','Historical dev, not independent generalization. F1 uses exact event anchor/kind/target/value/polarity; source accuracy separately. Invalid/truncated requests miss all their gold events; ambiguous historical anchors and matching known repeats are not FP. VRAM is approximate change in global nvidia-smi, not driver per-process accounting. Working-set peak is Windows RSS incl mapped pages. End-to-end per HTTP request excludes model load and cooldown; attempt-only time is NOT useful labeling throughput.','','| Run | Requests | Gold games/windows | TP/FP/FN | F1 | Forum post/total | Forum author | Game mean s | Uniform mean s | Decode tok/s | Peak RSS MiB | Approx GPU Δ MiB | GPU max °C |','|---|---:|---:|---|---:|---|---:|---:|---:|---:|---:|---:|---:|']
    for j in ss:
        q=j['game_quality'];r=j['resources'];t=j['timing'];lines.append(f"| {j['run']} | {j['unique_requests']} | {j['gold_games_attempted']} | {q['tp']}/{q['fp']}/{q['fn']} | {f(q['f1'])} | {j['forum_post_match']}/{j['forum_count']} | {j['forum_author_match']} | {f(t['game']['elapsed_s']['mean'])} | {f(t['uniform']['elapsed_s']['mean'])} | {f(t['all']['decode_tps']['mean'])} | {r['rss_peak_mib']} | {r['gpu_global_delta_approx_mib']} | {r['gpu_temp_peak_c']} |")
    lines+=['','## Timing / validity','', '| Run | Game ok / attempted | Forum ok / attempted | Uniform attempts | Failed uniform | Attempt-only 118987 archive days 24/7 |','|---|---:|---:|---:|---:|---:|']
    for j in ss:
        t=j['timing'];g,forum,u=t['game'],t['forum'],t['uniform'];lines.append(f"| {j['run']} | {g['statuses'].get('ok',0)}/{g['requests']} | {forum['statuses'].get('ok',0)}/{forum['requests']} | {u['requests']} | {u['requests']-u['statuses'].get('ok',0)} | {f(j['attempt_only_projected_archive_days_24h_uniform'])} |")
    lines+=['','Individual `evaluation.json`, `outputs.jsonl`, `resources.jsonl`, `server.log`, `config.json` and `sessions.jsonl` are in `AppData/semantic-analysis/model-pilot-20261223/runs/`. Per-run `forum_predictions_for_manual_review` contains actual text, not an automatically validated legal judgment. Do not rank metrics from different profiles/sample sizes as if paired. The same 4B/9B V3 common whole-game list enables a direct comparison. `paired-window.json` compares matching target anchors only.']
    dest.write_text('\n'.join(lines)+'\n',encoding='utf-8');print(dest)
if __name__=='__main__':main()
