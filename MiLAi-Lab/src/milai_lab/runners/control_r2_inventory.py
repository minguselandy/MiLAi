"""Audit R2 confirmation inventory using native identities and role metadata only."""

import csv
import gzip
from collections import Counter, defaultdict

from milai_lab.runners.control_r2_pool import parent_checkpoint, read


def inventory(root):
    prior = root / "r1/final-6000/confirmation"
    result = read(prior / "runs/dispatch-summary.json")
    if result["status"] != "COMPLETED":
        raise ValueError("Historical R1 confirmation exposure is unresolved")
    pop = read(prior / "registration/population.json")
    exposed = {(t["dataset"], t["native_group"]) for t in pop["tasks"]}
    dev = set()
    for cohort in ("curve", "tune", "calibration"):
        dev.update(
            (t["dataset"], t["native_group"])
            for t in read(root / f"rosters/{cohort}-2048.json")["tasks"]
        )
    inherited = set()
    for seed in (11, 29, 47):
        inherited.update(
            tuple(g.split("/", 1))
            for g in read(parent_checkpoint(root, seed).parent / "run.json")["contract"][
                "fitted_groups"
            ]
        )
    for stage in ("collect-pilot", "collect-main"):
        record = root / "r2" / stage / "complete.json"
        if record.is_file():
            for u in read(record)["units"]:
                group = (u["source"], u["native_group"])
                (inherited if u["role"] == "train" else dev).add(group)
    unavailable = exposed | dev | inherited
    reserved = defaultdict(Counter)
    registered = Counter()
    free = Counter()
    with gzip.open(root / "inventory-current/native-groups.tsv.gz", "rt") as stream:
        for row in csv.DictReader(stream, delimiter="\t"):
            group = (row["source"], row["native_group"])
            role = row["v13_role"]
            registered[row["source"], role] += 1
            if role == "RESERVED":
                reserved[row["source"]][row["exposure_basis"]] += 1
            elif role in {"CONFIRM_CANDIDATE", "CONFIRM_FRESH"} and group not in unavailable:
                free[row["source"]] += 1
    sources = sorted({s for s, _ in registered})
    eligible = {s: free[s] for s in sources}
    return dict(
        scope="Current registered native inventory and R1 confirmation roster",
        origin=str(root / "inventory-current/native-groups.tsv.gz"),
        historical_confirmation_groups=dict(Counter(s for s, _ in exposed)),
        historical_confirmation_tasks=len(pop["tasks"]),
        development_groups=len(dev),
        parent_and_new_train_groups=len(inherited),
        reserved_sources={s: dict(c) for s, c in reserved.items()},
        unused_registered_confirmation_groups=eligible,
        ready=all(eligible.values()),
        reason="Unopened reserved identities require separate eligibility and exposure evidence",
        new_reader_requests=0,
    )
