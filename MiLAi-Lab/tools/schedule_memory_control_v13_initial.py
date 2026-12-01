"""Time-share our live S1/REF fits and the initial Reader queue without changing the service."""

from __future__ import annotations

import argparse
import json
import os
import select
import signal
import subprocess
import time
from pathlib import Path


def read(path):
    return json.loads(path.read_text()) if path.is_file() else {}


def save(path, data):
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=2) + "\n")
    tmp.replace(path)


def initial_readouts_closed(root):
    for family in ("rule", "gte-batch8"):
        selection = read(root / "baselines" / f"{family}-selection.json")
        if (
            not selection
            or not (root / "baselines/tune" / selection["selected"] / "summary.json").exists()
        ):
            return False
    return (root / "evidence-diagnostic/capture.json").is_file() and (
        root / "annotated-evidence-curve/summary.json"
    ).is_file()


def known_process(pid, entry, root):
    # Some study Python builds predate the pidfd header despite running on modern Linux.
    if hasattr(os, "pidfd_open"):
        fd = os.pidfd_open(pid)
    else:
        import ctypes

        libc = ctypes.CDLL(None, use_errno=True)
        fd = libc.pidfd_open(pid, 0)
        if fd < 0:
            error = ctypes.get_errno()
            raise OSError(error, os.strerror(error))
    try:
        argv = (Path("/proc") / str(pid) / "cmdline").read_bytes().split(b"\0")
        if entry.encode() not in argv or not any(os.fsencode(root) in arg for arg in argv):
            raise ValueError(f"Process {pid} is outside the declared experiment")
        return fd
    except BaseException:
        os.close(fd)
        raise


def main(args):
    def terminate(signum, frame):
        raise SystemExit(128 + signum)

    signal.signal(signal.SIGTERM, terminate)
    phase = args.root / "initial-schedule.json"
    handles = []
    stopped = []
    record = dict(
        scheduler_pid=os.getpid(),
        ref_pid=args.ref_pid,
        s1_pid=args.s1_pid,
        devices=dict(reader=[0, 1], reference=2, controller=3),
        accounting=(
            "Four physical resident devices. This interval separates independent "
            "fit computation from V13 Reader dispatch."
        ),
    )
    try:
        handles.append(known_process(args.ref_pid, "train_q_rag.py", args.root))
        handles.append(
            known_process(args.s1_pid, "milai_lab.runners.pretrained_control_train", args.root)
        )
        while not (args.root / "weights/s1/resume.pt").is_file():
            if select.select(handles, [], [], 2)[0]:
                raise RuntimeError("A fit exited before publishing the first S1 recovery state")
        # A pidfd cannot signal a later process that reuses the same numerical PID.
        for fd in handles:
            signal.pidfd_send_signal(fd, signal.SIGSTOP)
            stopped.append(fd)
        record.update(phase="initial_reader", started_ns=time.time_ns())
        save(phase, record)
        while True:
            if read(args.root / "resource-choice.json").get("mode") == "parallel_authorized":
                record["exit_reason"] = "updated_resource_choice"
                break
            warm = read(args.root / "warm-11/progress.json").get("feedback_calls", 0)
            # At an exact budget boundary the last partially bought pack can be omitted
            # from progress.json. Inspect the final exposure receipt in that case.
            if 1995 <= warm < 2000:
                from run_memory_control_v13_rounds import exposure

                warm = exposure(args.root / "warm-11")
            if warm >= 2000 and initial_readouts_closed(args.root):
                record["exit_reason"] = "initial_reader_queue_closed"
                break
            time.sleep(5)
    finally:
        for fd in stopped:
            try:
                signal.pidfd_send_signal(fd, signal.SIGCONT)
            except ProcessLookupError:
                pass
        for fd in handles:
            os.close(fd)
        if stopped:
            record.update(phase="independent_fit", ended_ns=time.time_ns())
            save(phase, record)


def run_window(args, root):
    """Own one finite R1 grant, including the drain at both ends of the window."""
    import fcntl

    from milai_lab.runners.v13_phase import activate

    ref_run = args.ref_result.resolve().parent
    if not ref_run.is_relative_to(root / "ref") or not (ref_run / "config.yaml").is_file():
        raise ValueError("Expected the registered upstream REF directory")
    if bool(args.worker) == bool(args.attach_pq_pid):
        raise ValueError("Provide one finite command or the live fixed-pool collector")
    if args.window != "reference":
        for path in (
            "weights/s1/checkpoint/control.pt",
            "warm-11/round.json",
            "frozen-host-cost-scale.json",
        ):
            if not (root / path).is_file():
                raise ValueError(f"Project window is missing {path}")
        from run_memory_control_v13_rounds import exposure

        if (
            read(root / "weights/s1/run.json").get("status") != "completed"
            or exposure(root / "warm-11") != 2000
        ):
            raise ValueError("Incomplete S1 or common feedback")
    with (root / ".phase-advance.lock").open("a") as owner:
        grant = (
            fcntl.LOCK_EX if getattr(args, "wait_owner", False) else fcntl.LOCK_EX | fcntl.LOCK_NB
        )
        fcntl.flock(owner, grant)
        # Drain the previous bounded pack, fit or evaluation before admitting REF.
        activate(root, [], reason="R1 serial handoff", serial=True)
        with (
            (ref_run.parent / ".native-fit.lock").open("a") as native,
            (root / "ref/.native-resource.lock").open("a") as resource,
        ):
            if args.window != "reference":
                fcntl.flock(resource, fcntl.LOCK_EX | fcntl.LOCK_NB)
                fcntl.flock(native, fcntl.LOCK_EX | fcntl.LOCK_NB)
            # Legacy native jobs predate the lock. They must have reached an exit
            # boundary before we admit the next worker.
            for proc in Path("/proc").glob("[0-9]*"):
                try:
                    argv = (proc / "cmdline").read_bytes().split(b"\0")
                except (FileNotFoundError, PermissionError, ProcessLookupError):
                    continue
                if {b"train_q_rag.py", b"eval_retriever.py"}.intersection(argv) and any(
                    os.fsencode(root / "ref") in a for a in argv
                ):
                    raise RuntimeError(f"Live native REF {proc.name} still owns the resource")
            fd = None
            if args.attach_pq_pid:
                if args.window != "pq":
                    raise ValueError("Only an existing pq worker may be attached")
                fd = known_process(
                    args.attach_pq_pid, "milai_lab.runners.control_policy_iteration", root
                )
            try:
                if args.window == "policy":
                    units = ["pq", "fit", "evaluate"]
                else:
                    units = [] if args.window == "reference" else [args.window]
                activate(root, units, reason=f"R1 {args.window} window", serial=True)
                if fd is not None:
                    select.select([fd], [], [])
                else:
                    # Keep admission owned by the live worker even if its supervising shell exits.
                    holds = (owner.fileno(),)
                    if args.window != "reference":
                        holds += (native.fileno(), resource.fileno())
                    subprocess.run(args.worker, check=True, pass_fds=holds)  # noqa: S603
            finally:
                activate(root, [], reason=f"R1 {args.window} window closed", serial=True)
                if fd is not None:
                    os.close(fd)


def advance(args):
    import fcntl

    from milai_lab.runners.v13_phase import UNITS, activate, state

    # Parked neural fits retain their own process state. Only this experiment's future
    # guarded work is admitted by the manifest. Existing Reader service is never leased here.
    root = args.root.resolve()
    with (root / ".phase-advance.lock").open("a") as owner:
        fcntl.flock(owner, fcntl.LOCK_EX | fcntl.LOCK_NB)
        while True:
            if read(root / "resource-choice.json").get("mode") == "parallel_authorized":
                activate(root, UNITS, parallel=True, reason="existing explicit resource choice")
                return
            phase = read(root / "initial-schedule.json").get("phase")
            if (
                read(root / "weights/s1/run.json").get("status") == "completed"
                and (root / "warm-11/round.json").is_file()
            ):
                from run_memory_control_v13_rounds import exposure

                if exposure(root / "warm-11") == 2000:
                    if args.ref_result and read(args.ref_result).get("optimizer_updates") == 10000:
                        # Existing V13 clients can finish their registered queue after native REF.
                        # R1 finite-window owners above use their own bounded command and lease.
                        activate(root, UNITS, serial=True, reason="completed native REF and S1")
                        return
                    activate(
                        root,
                        [],
                        serial=True,
                        reason="S1 and warm ready for bounded project windows",
                    )
                    return
            if phase == "initial_reader":
                allow, reason = {"reader", "evaluate"}, "initial TRAIN feedback and DEV readouts"
            elif phase == "independent_fit":
                allow, reason = {"fit"}, "complete the reference and evidence fits"
            else:
                raise RuntimeError("Initial phase owner is missing; inspect its live run")
            current = state(root / "phase")
            if (
                set(current.get("allow", [])) != set(allow)
                or current.get("parallel")
                or current.get("state") != "active"
            ):
                activate(root, allow, reason=reason)
            time.sleep(20)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--root", type=Path, required=True)
    p.add_argument(
        "--advance",
        action="store_true",
        help="Advance grants from the observed initial phase and completed fit receipts",
    )
    p.add_argument("--ref-result", type=Path)
    p.add_argument("--ref-pid", type=int)
    p.add_argument("--s1-pid", type=int)
    p.add_argument(
        "--window", choices=("reference", "pq", "qr", "fit", "evaluate", "reader", "policy")
    )
    p.add_argument("--attach-pq-pid", type=int)
    p.add_argument(
        "--wait-owner",
        action="store_true",
        help="Queue this finite window until the previous owner completes its drain",
    )
    p.add_argument("worker", nargs=argparse.REMAINDER)
    args = p.parse_args()
    if args.worker[:1] == ["--"]:
        args.worker = args.worker[1:]
    if args.window:
        if args.ref_result is None:
            p.error("--window requires the REF run's result path")
        run_window(args, args.root.resolve())
    elif args.advance:
        advance(args)
    elif args.ref_pid and args.s1_pid:
        main(args)
    else:
        p.error("Provide both live fit PIDs for an initial rotation")
