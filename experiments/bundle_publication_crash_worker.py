from __future__ import annotations
import argparse, os
from experiments.bundle_atomic_fixture import make_registered
from vdnc_vm.bundles import PersistentBundlePublicationStore

def main():
    ap=argparse.ArgumentParser();ap.add_argument('--root',required=True);ap.add_argument('--tag',required=True);ap.add_argument('--point',required=True);ap.add_argument('--exit',type=int,required=True);a=ap.parse_args()
    _,implementation=make_registered(a.tag)
    def hook(point):
        if point==a.point: os._exit(a.exit)
    PersistentBundlePublicationStore(a.root,crash_hook=hook).publish(implementation)
if __name__=='__main__':main()
