#!/usr/bin/env bash
# Launch on the existing authorized MiLAi server. No credentials or GPU IDs are changed.
set -euo pipefail
milai_script_dir="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
milai_repo_dir="$(git -C "$milai_script_dir" rev-parse --show-toplevel)"
milai_mode="${1:-run}"
milai_output="${2:-/cra/milai-experiments/v13-qrag/r4-self-evolve-20261204}"
case "$milai_mode" in run|preflight|status) ;; *) echo "Mode must be run, preflight or status" >&2; exit 2 ;; esac
if [[ -n "${MILAI_TRAIN_PYTHON:-}" ]]; then
  milai_python="$MILAI_TRAIN_PYTHON"
elif [[ -x /data/milai-experiments/20261116-small-memory-control/verification-env-v1/bin/python ]]; then
  milai_python=/data/milai-experiments/20261116-small-memory-control/verification-env-v1/bin/python
else
  milai_python=python3
fi
export PYTHONPATH="$milai_repo_dir/MiLAi-Lab/src:$milai_repo_dir/MiLAi-Lab/tools${PYTHONPATH:+:$PYTHONPATH}"
export HF_HUB_OFFLINE=1 TOKENIZERS_PARALLELISM=false
export OPENBLAS_NUM_THREADS="${OPENBLAS_NUM_THREADS:-1}"
export OMP_NUM_THREADS="${OMP_NUM_THREADS:-3}"
export MKL_NUM_THREADS="${MKL_NUM_THREADS:-3}"
exec "$milai_python" "$milai_script_dir/run_memory_control_self_evolve.py" \
  --config "$milai_repo_dir/MiLAi-Lab/configs/memory_control_self_evolve_20261204.json" \
  --repo "$milai_repo_dir" --output "$milai_output" --mode "$milai_mode"
