"""Fault-injection worker for Experiment 029.

The parent process expects exit code 91. os._exit deliberately bypasses Python
finally blocks and object cleanup to model abrupt process death at durability
boundaries.
"""
from __future__ import annotations

import argparse
import os

from vdnc_vm.acquisition import ArtifactSourceRegistry, VerifiedArtifactAcquirer
from vdnc_vm.persistent_store import PersistentArtifactStore

from .persistent_cache_fixture import chunk_plan, descriptor, program_payload

CRASH_EXIT = 91


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", required=True)
    parser.add_argument("--action", choices=["staging", "resume", "acquire"], required=True)
    parser.add_argument("--crash-point", required=True)
    args = parser.parse_args()

    payload = program_payload()
    desc = descriptor(payload)
    plan = chunk_plan(payload)

    def hook(point: str) -> None:
        if point == args.crash_point:
            os._exit(CRASH_EXIT)

    store = PersistentArtifactStore(args.root, crash_hook=hook)

    if args.action == "staging":
        token = store.begin_staging(desc)
        store.append_staging(token, payload[:23])
        raise SystemExit("requested crash point was not reached")

    sources = ArtifactSourceRegistry()
    sources.register_bytes("source", payload, chunk_size=7)
    acquirer = VerifiedArtifactAcquirer(store, sources)
    if args.action == "resume":
        acquirer.bind_resumable(desc, "source", plan)
    else:
        acquirer.bind(desc, "source")
    acquirer.acquire(desc, force=True)
    raise SystemExit("requested crash point was not reached")


if __name__ == "__main__":
    main()
