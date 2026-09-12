from __future__ import annotations

import argparse
import json
from pathlib import Path


def compare(paths: list[Path]) -> dict:
    records = [json.loads(p.read_text("utf-8")) for p in paths]
    os_families = {r.get("host", {}).get("os_family") for r in records}
    contract_digests = {r.get("contract_digest") for r in records}
    semantic_profiles = {r.get("semantic_profile_id") for r in records}
    all_conformant = all(bool(r.get("conformance_passed")) for r in records)
    distinct_os = len(os_families - {None}) >= 2
    result = {
        "experiment": 50,
        "kind": "cross-platform-live-record-comparison",
        "records": len(records),
        "os_families": sorted(x for x in os_families if x),
        "distinct_os_families": len(os_families - {None}),
        "same_contract_digest": len(contract_digests - {None}) == 1,
        "same_semantic_profile": len(semantic_profiles - {None}) == 1,
        "all_hosts_conformant": all_conformant,
        "cross_platform_portability_demonstrated": bool(
            len(records) >= 2 and distinct_os and len(contract_digests - {None}) == 1
            and len(semantic_profiles - {None}) == 1 and all_conformant
        ),
    }
    return result


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("records", nargs="+")
    ap.add_argument("--output")
    args = ap.parse_args()
    result = compare([Path(p) for p in args.records])
    if args.output:
        Path(args.output).write_text(json.dumps(result, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(json.dumps(result, ensure_ascii=False))
    raise SystemExit(0 if result["cross_platform_portability_demonstrated"] else 2)


if __name__ == "__main__":
    main()
