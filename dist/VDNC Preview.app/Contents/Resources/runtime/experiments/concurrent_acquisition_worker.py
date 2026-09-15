"""Cross-process worker for Experiment 031 single-flight tests."""
from __future__ import annotations

import argparse
import json
import os

from vdnc_vm.concurrency import CoordinatedArtifactAcquirer, FileAcquisitionCoordinator
from vdnc_vm.http_acquisition import HttpArtifactSourceRegistry, VerifiedHttpArtifactAcquirer
from vdnc_vm.persistent_store import PersistentArtifactStore

from .concurrent_acquisition_fixture import chunk_plan, descriptor, payload

CRASH_EXIT = 92


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--root", required=True)
    ap.add_argument("--url", required=True)
    ap.add_argument("--mode", choices=["legacy", "hardened"], required=True)
    ap.add_argument("--resumable", action="store_true")
    ap.add_argument("--crash-after-first-resume-chunk", action="store_true")
    args = ap.parse_args()

    data = payload()
    desc = descriptor(data)
    plan = chunk_plan(data)

    def hook(point: str) -> None:
        if args.crash_after_first_resume_chunk and point == "resume_chunk:0:after_replace":
            os._exit(CRASH_EXIT)

    store = PersistentArtifactStore(args.root, crash_hook=hook if args.crash_after_first_resume_chunk else None)
    sources = HttpArtifactSourceRegistry(read_size=17)
    sources.register_url("source", args.url)
    base = VerifiedHttpArtifactAcquirer(store, sources)
    if args.resumable:
        base.bind_resumable(desc, "source", plan)
    else:
        base.bind(desc, "source")
    acquirer = (
        CoordinatedArtifactAcquirer(base, FileAcquisitionCoordinator(args.root))
        if args.mode == "hardened"
        else base
    )
    snap = acquirer.acquire(desc)
    print(json.dumps({
        "ok": snap.payload == data,
        "requests": sources.open_calls,
        "commits": base.commits,
        "reused_verified_chunks": base.reused_verified_chunks,
        "waited": getattr(getattr(acquirer, "coordinator", None), "waited_acquisitions", 0),
        "postlock_cache_hits": getattr(acquirer, "postlock_cache_hits", 0),
    }, sort_keys=True))


if __name__ == "__main__":
    main()
