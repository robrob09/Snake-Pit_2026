# R004 · локальная Qwen3.5-35B-A3B

Текущая конфигурация и доказательства запуска собраны в [QWEN35.md](../../../../harvest/QWEN35.md). Основной проход 1053 партий запускает владелец командой `.\qwen.cmd start` из каталога mf. Команды ниже относятся к отдельному историческому тесту публичных заявлений и практики СИЭ. Не смешивать его с результатами Q1 и не запускать оба сервера одновременно.

Из каталога Snake-Pit_2026 для воспроизведения сопоставимой части R004

```powershell
$py = '.\.venv\Scripts\python.exe'
$research = '.\research\semantic-analysis\model-research'
& $py -B -X utf8 "$research\run_pilot.py" --name q35-r004-paired --ids C06 C22 4469449 4523818 4620326
& $py -B -X utf8 "$research\evaluate_pilot.py" q35-r004-paired
```

Команда с тем же именем продолжит с первого недостающего ответа. Для паузы создать STOP в соответствующей папке runs, после завершения текущего задания перенести STOP и повторить запуск. Проверяются SHA-256, версия запроса, GGUF, контекст, пара автор–пост и исходный ответ. Чтобы проверить все исходные задания, использовать новое имя q35-* без --ids. Параметр --window-pilot под отдельным именем использует исторические якоря с полным публичным префиксом до нужной строки включительно. В старой выборке использовались последние 60 строк. Сравнение таких контекстов не изолирует влияние одних весов.

Старые команды ниже документируют условия R003. Для R004 использовать только блок выше. Не пересоздавать зафиксированные данные и старые отчёты.

# R003 — Local teacher model pilot (historical snapshot)

**Do not start archive labeling or deploy an LLM on the VPS based on this pilot.** This is a historical development experiment; outputs are not gold. Production detector/backend were not edited.

## Archived R003 commands (the previous runner is saved as run_pilot_legacy_20261223.py.txt)

Use the existing project Python and ResearchAI llama.cpp 1.2.0-dev b13418 (`b06819177`). In PowerShell, from the project directory:

```powershell
$py = '.\.venv\Scripts\python.exe'
$research = '.\research\semantic-analysis\model-research'
$data = '.\AppData\semantic-analysis\model-pilot-20261223'
& $py "$research\build_pilot.py"
& $py "$research\window_pilot.py"
# Keep the original runs; make a new name when changing parameters.
& $py "$research\run_pilot.py" --model (Resolve-Path "$data\weights\Qwen3.5-4B-Q4_K_M.gguf").Path --name qwen35-4b-q4-v3-16k --ctx 16384 --ngl all --fit-margin 1300 --profile v3 --ids C02 4469449 C05 4523818 4620326 4563401 C06 C22 C40 4694712 4704185 4607724 4536476 4660321 4551231 4462374 4642432 4539143 4600465 4460789 4472866 C47 4584305 4651294 --timeout 180
& $py "$research\evaluate_pilot.py"
& $py "$research\paired.py"
& $py "$research\summarize.py"
```

`build_pilot.py` only uses the work database (read-only) and prior R001 public forum snapshot. Old sealed DB/reserve not opened. 15 historical development games, 76 atoms; 4 additional manually reviewed games / 4 atoms in `supplemental_gold.json`; 20 random work games for throughput (one also supplemental), 15 street × length stress games, 12 forum topics. Cases can be genuinely ambiguous, and invalid formats are counted as failures. Gold not given to the model. The retrospective whole-game context is not a causal live test; use `--window-pilot` for targeted, prefix-only analysis. It is an oracle-window diagnostic, not end-to-end coverage. `window-gate.json` contains candidate recall on historical annotations and candidate counts.

### Configurations

- 4B: `--ctx 16384 --ngl all --fit-margin 1300`, no multimedia projector; Q8 KV; one slot, 256 batch, 64 ubatch, six CPU threads, reasoning off. V3 profile (examples and dynamic schema).
- 9B: `--ctx 16384 --ngl auto --fit-margin 1400`; auto showed ~4.7 GiB extra GPU, so the 24-layer run provides a lower-resource alternative with lower decode throughput. Actual model card sampling parameters can be tested using `--sampling qwen --reasoning on --reasoning-budget 768`. Different config = different experiment, not compared as same model/profile.
- Installed Qwen4 Heretic: `--ctx 8192 --n-cpu-moe 40 --fit-margin 1300 --lazy`; PLE lazy and memory map, Q8 KV. Use only a single worker. Its exact modified checkpoint is not the official Qwen4. The official latest checkpoint is a distinct follow-up candidate.
- Stop assigning new jobs by creating a `STOP` file inside the specific run folder. Existing request finishes; process stops; outputs written + fsync after each request. To continue, archive the sentinel (`Move-Item -LiteralPath ...\STOP -Destination ...\STOP.previous`) and rerun **same config**. Completed `ok` IDs skipped; errors/truncations retry. A killed request is not committed; rerun. Do not start two processes using same name/port. Partial write on abrupt power loss is not automatically repaired: preserve the original JSONL, inspect last row, recover explicitly. Pilot runner is not the final E030 SQLite lease queue.
- Process runs below normal priority, local HTTP loopback only; logs memory and global GPU usage every 2 seconds. Memory pressure guard stops only its child process if available system RAM <1.5 GiB or RSS >19,500 MiB. V3 waits between requests when GPU temp ≥80°C until ≤74°C (separate cooldown measurement, no changed system settings). This is not a guarantee of safe continuous temperatures; laptop GPU reached high 80s in some long requests. Use temperature/power monitoring and smaller segments. CPU temperature not measured. No production service started.

## Output provenance

`AppData/semantic-analysis/model-pilot-20261223/` contains frozen `inputs.json`, separate gold files, manifest, windows and their gold, candidate-gate statistics, all raw per-request timings/responses and memory samples. Weights reside under the ignored `AppData/.../weights` folder. Three newly downloaded files total 9.001 GB, no paid/cloud API usage. Their SHA-256s are in SOURCES. Qwen4 exact local file size and modification time recorded; variant has no verified upstream equivalence. Prompt hash and command stored per run, later runs also source snapshot; early pilot runner revised while testing and is not a fully locked production pipeline.

`MEASUREMENTS.md` generated from raw records; `FORUM_RUBRIC.md` verifies substantive outcome conditions; `SOURCES.md` official references. Model comparisons should use matching IDs/prompts, distinguish request-level format success from substantive completion and compare to independently annotated prospective games before production. Model sequence must never rely on archived hidden truth available only after the action.
