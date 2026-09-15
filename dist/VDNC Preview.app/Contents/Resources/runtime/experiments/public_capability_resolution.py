from __future__ import annotations

import argparse
import hashlib
import json
import tempfile
import time
from pathlib import Path

from experiments.public_text_transformer_fixture import (
    CAPABILITY_ID,
    IMPLEMENTATION_ID,
    PUBLIC_VOCAB_BYTES,
    PUBLIC_VOCAB_SHA256,
    PUBLIC_VOCAB_URL,
    build_registry,
)
from experiments.public_transformer_fixture import PUBLIC_MODEL_BYTES, PUBLIC_MODEL_SHA256, PUBLIC_MODEL_URL
from vdnc_vm.contracts import TRANSFORMER_TEXT_PROBE_CONTRACT
from vdnc_vm.manifests import BUILTIN_MANIFESTS
from vdnc_vm.publisher_trust import PublisherSigner, SignedManifestChain
from vdnc_vm.runtime import NeuralCapabilityVM
from vdnc_vm.schema import TaskProgram

DECOY_ID = "neural.transformer.untrusted-decoy-text"
PROBES = (
    "Hello, world! How are you today?",
    "This movie is good.",
    "The test is good.",
    "Hello world",
)


def abstract_task(text: str) -> TaskProgram:
    return TaskProgram.from_dict({
        "goal": "execute an abstract natural-language transformer capability without naming a model",
        "final_step": "probe",
        "steps": [{
            "id": "probe",
            "capability": CAPABILITY_ID,
            "capability_contract": TRANSFORMER_TEXT_PROBE_CONTRACT.as_dict(),
            "capability_manifest": BUILTIN_MANIFESTS[CAPABILITY_ID].as_dict(),
            "input": {"text": text},
            "max_attempts": 1,
            "acceptance": [{"type": "non_empty"}],
        }],
    })


def attach_untrusted_decoy(registry, reference_impl) -> None:
    decoy = registry.register_declared_artifact_bundle_implementation(
        DECOY_ID,
        artifacts=list(reference_impl.artifacts),
        loader_id=reference_impl.loader_id,
        contract=TRANSFORMER_TEXT_PROBE_CONTRACT,
        capability_id=CAPABILITY_ID,
    )
    seed = hashlib.sha256(b"vdnc-exp038-untrusted-decoy").digest()
    signer = PublisherSigner.from_seed("publisher.vdnc.untrusted-decoy", "decoy-2026a", seed)
    chain = SignedManifestChain(
        capability=signer.sign("capability_manifest", registry.manifests[DECOY_ID].digest),
        implementation=signer.sign("implementation_manifest", decoy.digest),
    )
    registry.require_publisher_chain(DECOY_ID, chain)
    scope = "vdnc.reference/transformer/untrusted-decoy/stable"
    release = signer.sign_release(
        release_scope=scope,
        implementation_id=DECOY_ID,
        release_epoch=1,
        capability_manifest_sha256=registry.manifests[DECOY_ID].digest,
        implementation_manifest_sha256=decoy.digest,
    )
    registry.require_release_authorization(DECOY_ID, release, release_scope=scope)


def run(output_path: str) -> dict:
    with tempfile.TemporaryDirectory(prefix="vdnc-exp038-public-") as root:
        registry, impl, sources, base, _, loader = build_registry(
            root,
            model_source_url=PUBLIC_MODEL_URL,
            vocab_source_url=PUBLIC_VOCAB_URL,
        )
        attach_untrusted_decoy(registry, impl)
        vm = NeuralCapabilityVM(registry)
        start = time.perf_counter()
        outputs=[]; selected=[]; rejected=[]
        for text in PROBES:
            report=vm.run(abstract_task(text)); outputs.append(report.final_output); step=report.steps["probe"]
            selected.append(step.selected_capability); rejected.append(list(step.resolution_rejections))
        cold_seconds=time.perf_counter()-start
        cold_http=sources.open_calls; cold_commits=base.commits
        warm_before=sources.open_calls
        warm=vm.run(abstract_task(PROBES[0]))
        warm_delta=sources.open_calls-warm_before

        offline, impl2, offline_sources, _, _, offline_loader = build_registry(root)
        attach_untrusted_decoy(offline, impl2)
        offline_report=NeuralCapabilityVM(offline).run(abstract_task(PROBES[0]))
        offline_step=offline_report.steps["probe"]

        result={
            "experiment":38,
            "mode":"public_model_independent_capability_resolution",
            "requested_capability":CAPABILITY_ID,
            "application_declared_implementation_count":0,
            "selected_implementation":selected[0],
            "all_selected_reference_implementation":all(x==IMPLEMENTATION_ID for x in selected),
            "untrusted_decoy_rejected":all(any(item[0]==DECOY_ID and item[1]=="publisher_key_untrusted" for item in rows) for rows in rejected),
            "model":"gtvfrog/BERT-Tiny",
            "model_sha256":PUBLIC_MODEL_SHA256,
            "model_bytes":PUBLIC_MODEL_BYTES,
            "vocab_sha256":PUBLIC_VOCAB_SHA256,
            "vocab_bytes":PUBLIC_VOCAB_BYTES,
            "probe_cases":len(PROBES),
            "distinct_probe_outputs":len(set(outputs)),
            "tokenizer_calls":loader.tokenizer_calls,
            "transformer_inference_calls":loader.inference_calls,
            "cold_http_requests":cold_http,
            "artifact_commits":cold_commits,
            "warm_http_delta":warm_delta,
            "warm_same_output":warm.final_output==outputs[0],
            "offline_http_requests":offline_sources.open_calls,
            "offline_same_output":offline_report.final_output==outputs[0],
            "offline_selected_implementation":offline_step.selected_capability,
            "offline_tokenizer_calls":offline_loader.tokenizer_calls,
            "offline_transformer_inference_calls":offline_loader.inference_calls,
            "api_calls":0,
            "cold_wall_seconds":round(cold_seconds,6),
        }
        Path(output_path).write_text(json.dumps(result,ensure_ascii=False,indent=2)+"\n")
        return result


def main():
    ap=argparse.ArgumentParser(); ap.add_argument("--output",required=True); args=ap.parse_args(); result=run(args.output); print(json.dumps(result,ensure_ascii=False))

if __name__=="__main__": main()
