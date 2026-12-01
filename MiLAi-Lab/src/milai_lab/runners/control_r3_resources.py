"""Workload counters for an individual registered CLI invocation."""

from __future__ import annotations

import os
import resource
import subprocess
import time
from contextlib import contextmanager

import torch

from milai_lab.datasets.memory_control_report import write_json


def gpu_residents():
    command = [
        "/usr/bin/nvidia-smi",
        "--query-compute-apps=gpu_uuid,pid,process_name,used_memory",
        "--format=csv,noheader,nounits",
    ]
    try:
        return subprocess.run(  # noqa: S603 -- fixed local nvidia-smi query
            command, capture_output=True, text=True, timeout=10, check=True
        ).stdout.splitlines()
    except (OSError, subprocess.SubprocessError):
        return []


@contextmanager
def measure_invocation(folder, args):
    started = time.time_ns()
    start = time.perf_counter()
    cpu = time.process_time()
    dest = folder / "runtime-events" / f"{args.stage}-{started}.json"
    base = dict(
        stage=args.stage,
        source=args.source,
        pid=os.getpid(),
        started_ns=started,
        device=args.device,
        visible_devices=os.environ.get("CUDA_VISIBLE_DEVICES"),
        gpu_residents_before=gpu_residents(),
        sha_validation=False,
    )
    write_json(dest, dict(base, status="running"))
    try:
        yield
    except BaseException as exc:
        status = type(exc).__name__
        raise
    else:
        status = "complete"
    finally:
        used_cuda = torch.cuda.is_initialized()
        write_json(
            dest,
            dict(
                base,
                status=status,
                ended_ns=time.time_ns(),
                elapsed_seconds=time.perf_counter() - start,
                process_cpu_seconds=time.process_time() - cpu,
                maxrss_kib=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss,
                peak_allocated_bytes=torch.cuda.max_memory_allocated() if used_cuda else None,
                gpu_model=torch.cuda.get_device_name() if used_cuda else None,
                gpu_residents_after=gpu_residents(),
            ),
        )
