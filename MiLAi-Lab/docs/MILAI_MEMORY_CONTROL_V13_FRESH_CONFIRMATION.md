# V13 confirmation inventory

The cold-evaluation release contains 6,065 tasks from 610 native groups. Selection used source IDs, registered roles and prior exposure records. The build issued zero Reader requests. The frozen method and sample size still need to be chosen on development data.

| Source | Available groups | Available tasks | Group size, min / median / max |
| --- | ---: | ---: | --- |
| MuSiQue-Full | 251 pairs | 502 | 2 / 2 / 2 |
| QASPER | 160 papers | 569 | 1 / 3 / 9 |
| PersonaMem-v2 | 199 personas | 4,994 | 10 / 25 / 42 |

The derived V1.2 roles and completed V12 evaluation roster supplied 295 initial MuSiQue candidates. All official Ans dev IDs also appear in Full dev. The first REF validation drew 300 questions from that split. Its 284 distinct IDs included 44 candidate pairs. A replay logged the IDs and reproduced the baseline return, and these 44 pairs were removed. All later REF validation and retrieval evaluation use a fixed 300-question TUNE roster. The public Full test archive has 2,459 pairs with no official response or answerability labels.

All 416 QASPER official test papers were reconciled with existing roots and historical allocations. The 256 previously reserved papers were excluded. The independent PersonaMem benchmark contains 200 personas. One had a root in V1. The 199 retained personas use the original dialogue-only 32K histories and native deterministic MCQ protocol. All 4,994 retained tasks have valid frozen options. Native V1.2 MuSiQue task, object and view IDs were preserved. The release is a separate SQLite database with its own run ID. It has no fitting states.

## Exposure evidence

The metadata scan covers seven project and experiment trees plus the archive catalog. It reads only matched native identifiers from known roster, registration, episode, manifest and receipt patterns, including compressed JSON. It recognizes numbered MuSiQue graph topologies, quoted paper IDs, source/group encodings and historical Persona benchmark ordinals. A metadata-only collision is treated as a conservative exclusion. The retained pool had zero further collisions.

A second check enumerated 53,145 stored packet members in 85 V1.1/V1.2 archives and 7,768 loose packet members, joined to the original 125 experiment rosters. These counts can include repeated configurations or storage copies. Completed/retained native packets had touched 426 MuSiQue, 128 QASPER and 291 Persona groups. The V1/V1.1/V1.2 branch outcome tables had covered 12,502 MuSiQue, 940 QASPER and 135 Persona groups. Both checks found zero overlaps with the derived pool.

The historical contextual experiment had listed PersonaMem benchmark_text in its formal configuration. The two interrupted formal run trees contained only PersonaMem-v1. The old contextual PersonaMem-v2 tree yielded 70 train_text and 59 val_text packet files and zero benchmark_text files. A filename scan of available project and experiment trees found zero PersonaMem-v2 benchmark split packet directories or benchmark_text question-ID paths. The exposure claim covers the checked local experiments, recorded native IDs and archived receipts. External users' runs and pretraining corpora are outside that scope.

Structural readback opened the versioned release through the normal `MemoryControlDataset` interface, prepared a live post-SEARCH menu for one task from each source, checked the two native MuSiQue members and validated frozen MCQ availability. All 569 QASPER questions had usable native reference annotations. The readback did not issue a Reader request or measure a task score.

## Rebuild and artifacts

From MiLAi-Lab run `scripts/qrag_fresh_confirmation.sh` with a new output directory under `/cra` supplied through `MILAI_FRESH_DIR`. The script expects the frozen group inventory, original REF exposure replay, fixed REF roster and source archives from this experiment. The builder uses the retained native normalizers and runtime, with checksum verification disabled.

The verified persistent evaluation database is `/cra/milai-experiments/v13-qrag/fresh-sources/native-confirm/memory_control.sqlite3`. It preserves the run ID and inventory of the staging build. The persistent capacity report and packet audit are in `/cra/milai-experiments/v13-qrag/fresh-sources/final-source-role-audit.json` and `final-packet-ledger-audit.json`. The original public corpora, frozen role map and REF exposure records needed for a rebuild are on persistent storage.

## Frozen comparison and power procedure

The V13 registration entry point is `tools/confirm_memory_control_v13.py`. Its `capacity` command has read the verified 6,065-task release. The capacity result is in `fresh-sources/maximum-confirmation-capacity.json`. Model selection and formal registration require completed deployment runs on the common natural 2,048-token TUNE population.

A selection JSON contains four required fields. `families` maps each method-family label to a list of actual closed TUNE run paths. `final` identifies the method frozen on development evidence. `same_backbone` lists competing families with the same pretrained backbone. `practical` lists eligible practical baselines. Both lists may contain the same comparator. The final family requires the actual fit seeds 11, 29 and 47 on frozen data. A competing family may supply three matched seeds or one fixed deployed policy. State the development reason for the final choice in the selection file alongside these fields.

The registrar ranks each comparator pool on its complete natural TUNE seed-11 deployment run or fixed baseline, using three-source native macro quality. Its selection score uses the lower end of the unknown-quality range. Lexicographic family label resolves an exact tie. It reads the training receipt for each checkpoint and checks fit seeds and source-group disjointness. Each distinct deployed configuration gets one registered run even when both claims use it. The receipt records the Reader cap, the number of unique first calls and the budget for each comparison.

The optional `tune_subset` field points to the frozen fit-repeat roster. A reduced roster carries `subset_kind=frozen_fit_repeat`, `parent_tune_roster` and `selection_seed`. Its ordered tasks, native groups, provider seed, budget and unscorable mask must agree with the registered full TUNE parent. The same field may point to the full TUNE roster if all repeat fits cover it. Relative paths are resolved from the selection file.

Comparator selection always uses the complete seed-11 or fixed TUNE results. After freezing that choice, seed-11 and fixed-baseline packets can be projected onto the same registered support as direct seed-29 and seed-47 repeat runs. This projection issues zero Reader requests. Run-level upper/lower quality bounds, measured per-task costs and the source-stratified power simulation use the common subset. Whole-window load, vLLM duration and physical Reader bills remain attributed to the actual runs that incurred them. A CALIBRATION or confirmation path is rejected from its protocol before protected responses are opened.

The default minimum meaningful same-backbone quality effect is one macro percentage point. This is a predeclared experiment choice. The power calculation samples grouped DEV residuals using source and size matches to fresh groups. For each candidate allocation, the planner centers residuals on the expected source means under the selected donor mix before applying the hypothetical effect. The registration records source group-size ranges, distinct donors and out-of-range target groups. With a single matched donor in a source, it reports the simulation as conditional and treats between-group power as unidentified. The V13-R1 results document a development-only audit of the earlier centering rule. Fit-seed variation and group resampling are retained. The design tests 25%, 50% and 100% of the specified cap, admitting only whole groups. It uses the first grid point with 80% projected power for both a one-point quality improvement and the engineering design alternative of zero quality loss with 20% true total savings. Otherwise it registers the largest tested capacity with its measured power limits. If a full cost meter is unavailable, planning reports the quality projection conditional on DEV token-record coverage and leaves joint engineering power unknown.

Two one-sided primary tests share the Holm family at 0.025. The first tests positive native macro quality gain against the chosen same-backbone control. The engineering test requires quality delta above −1 percentage point and total cost savings above 15% relative to the DEV-selected practical baseline. Its raw p-value is the maximum of the two component p-values. Point estimates, paired intervals and missing-quality bounds accompany the decisions. End-to-end latency, vLLM RUNNING duration, controller measurements and Reader tokens retain their own units and coverage. The primary savings ratio uses the sum of measured costs on the registered task workload, averaged over fit replicates. Group draws keep the original task count of each source as its cost weight. The result also includes absolute totals by source and an equal-source-weighted sensitivity. The primary total-cost test can use a complete measured local GPU-second or currency field with an explicit common measurement scope covering Reader, controller, retrieval and preprocessing. Currency measurements require a common currency code.

Each primary contrast also reports how often both arms delivered the same complete Reader request, including its seed. These counts are paired task observations across the fitted seeds. For identical requests the sensitivity analysis assigns a common measured reply to both arms. If one MuSiQue member has an identical request, it averages the two whole-pair score differences obtained using either observed reply for that member. Missing wire records are counted by source and leave the sensitivity estimate unknown. The primary Holm tests use the actual separate responses. The fixed-policy DEV repeat analysis measures observed run-to-run variation on the same tasks without adding groups or consuming confirmation data.

After final TUNE runs and the S4 selection file exist, registration can derive its Reader ceiling from the remaining eligible task count times the number of unique deployed configurations. Exposure of one member excludes its whole native group. A deployment shared by both primary comparisons counts once. An explicit `--reader-cap` still sets an external budget. Both paths use the same preregistered 25%, 50%, 100% whole-group power grid and record the origin of the ceiling. Registration issues zero Reader requests. Reader retries and paid failures count against the registered cap during dispatch.

The release was checked again with networking disabled on November 26. Its metadata still contained 6,065 eligible tasks across 610 native groups. With four unique deployments, that inventory would give a ceiling of 24,260 calls; with seven, 42,455. These examples are conditional capacity, not a selected roster or an incurred charge. The actual method roster and DEV variance are pending.

```bash
root=/cra/milai-experiments/v13-qrag
export PYTHONPATH=src
selection="$root/s4/selection.json"
registration="$root/s4/confirmation-registration"
confirm_runs="$root/fresh-confirmation-runs"
confirmation_result="$root/s4/confirmation-result.json"
python3 tools/confirm_memory_control_v13.py register \
    --selection "$selection" --cost-unit local_gpu_seconds \
    --data "$root/fresh-sources/native-confirm/memory_control.sqlite3" \
    --role-audit "$root/fresh-sources/final-source-role-audit.json" \
    --packet-audit "$root/fresh-sources/final-packet-ledger-audit.json" \
    --output "$registration"
```

The registration freezes the complete `dispatch-schedule.json` together with the roster and arms. `--window-tasks` sets the task count per block and defaults to 16. Within every block all arms receive the identical ordered task slice. A seeded balanced Latin-square order rotates each arm through early and late positions, with reversed successive squares for an odd arm count. Each selected native group remains intact for scoring and resampling. The final block can be shorter.

After model selection, `dispatch` executes each registered window through the native evaluator. The same command resumes a partial campaign. `--limit-windows N` returns at a window boundary. The dispatcher reconciles the native window ledger before recovering a lost schedule cursor. Per-packet reservation intervals recover local charges after a crash inside a window. An interrupted call with an unknown charge remains marked and counts conservatively against the dispatch cap. Local ledger slots and provider response IDs have separate totals. Recovered partial windows keep missing load, timing and vLLM measurements unknown.

```bash
python3 tools/confirm_memory_control_v13.py dispatch \
    --registration "$registration" --runs "$confirm_runs" --device cuda
```

The run directory contains chronological slot receipts and native invocation logs. The final dispatch summary records dataset setup, per-arm positions, policy loads, phase waits and driver/native execution durations, plus p50/p95 elapsed spans across contemporaneous arm blocks. These scopes overlap. The `readout` command requires closed scheduled runs, retains paid failures and reports unknown engineering evidence when the total meter is missing.

```bash
python3 tools/confirm_memory_control_v13.py readout \
    --registration "$registration" --runs "$confirm_runs" --output "$confirmation_result"
```

A later registration reconciles V13 confirmation packets already present under the experiment root. Extra historical run paths can be supplied with `--prior-run`. A prepared protected packet conservatively excludes its native group from a new selection. Continue a suspended confirmation with its existing frozen registration.
