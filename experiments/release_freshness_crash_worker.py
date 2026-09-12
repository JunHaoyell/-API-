from __future__ import annotations

import argparse
import os

from experiments.publisher_identity_fixture import task
from experiments.release_freshness_fixture import make_release_registry, wire_persistent
from vdnc_vm.runtime import NeuralCapabilityVM


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--root", required=True)
    ap.add_argument("--tag", default="v5")
    ap.add_argument("--epoch", type=int, default=5)
    ap.add_argument("--point", default="bundle_active:after_replace")
    ap.add_argument("--exit", type=int, default=95)
    args = ap.parse_args()

    def crash(point: str) -> None:
        if point == args.point:
            os._exit(args.exit)

    reg, impl, _ = make_release_registry(args.tag, args.epoch)
    wire_persistent(reg, impl, args.root, tag=args.tag, install_all=True, bundle_crash_hook=crash)
    NeuralCapabilityVM(reg).run(task(impl))


if __name__ == "__main__":
    main()
