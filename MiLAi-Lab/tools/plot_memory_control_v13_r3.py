"""Plot the natural quality-cost points and paired native-group intervals."""

from __future__ import annotations

import argparse
import json
from pathlib import Path


def quality_plot(output, table, contrasts, curve=None):
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    fig, (left, right) = plt.subplots(1, 2, figsize=(9.5, 3.9), layout="constrained")
    colors = {"B0": "#546573", "B1": "#d68524", "M": "#207454"}
    for method, v in table.items():
        left.scatter(v["input"], v["quality_pp"], s=60, c=colors[method])
        left.annotate(
            method, (v["input"], v["quality_pp"]), xytext=(6, 2), textcoords="offset points"
        )
    if curve:
        for method in ("B0", "B1", "M"):
            x, y = curve[method], table[method]
            left.plot(
                [x["input"], y["input"]],
                [x["quality_pp"], y["quality_pp"]],
                c=colors[method],
                alpha=0.75,
            )
            left.scatter(x["input"], x["quality_pp"], marker="s", c=colors[method])
        left.set_title("Square: 1024    Circle: 2048 material tokens", fontsize=9)
    left.margins(0.2)
    left.set(
        xlabel="Mean Reader input (tokens per member)",
        ylabel="Equal-source native quality (points)",
    )
    rows = [*contrasts["M-B0"]["per_source"].items(), ("Macro", contrasts["M-B0"])]
    for i, (_, v) in enumerate(rows):
        lo, hi = v["interval_pp"]
        right.plot([lo, hi], [i, i], c="#657374")
        right.scatter(v["quality_difference_pp"], i, c="#207454")
    right.axvline(0, c="#aaaaaa", lw=0.9)
    right.set(
        yticks=range(len(rows)),
        yticklabels=[k for k, _ in rows],
        xlabel="M minus B0 (points, paired 95% interval)",
    )
    fig.savefig(output, dpi=150)
    plt.close(fig)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("result", type=Path)
    args = parser.parse_args()
    report = json.loads(args.result.read_text())
    alt = report["cost_curve_1024"]
    quality_plot(
        args.result.with_name("quality-cost.png"),
        report["table"],
        report["comparisons"],
        alt["table"] if alt else None,
    )
