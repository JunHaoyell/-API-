from __future__ import annotations
import json
from vdnc_vm.capabilities import CapabilityRegistry
from vdnc_vm.contracts import MATH_CONTRACT
from vdnc_vm.schema import TaskProgram


def program_payload(output: str = "2") -> bytes:
    return json.dumps({"program_version":"vdnc.bundle-json/v1","output":output},sort_keys=True,separators=(",",":")).encode()


def parts(tag: str, output: str = "2"):
    return [
      ("artifact:bundle:01-program",program_payload(output),"program","application/vnd.vdnc.bundle+json"),
      ("artifact:bundle:02-tokenizer",f"tokenizer:{tag}".encode(),"tokenizer","application/json"),
      ("artifact:bundle:03-config",f"config:{tag}".encode(),"config","application/json"),
    ]


def make_registered(tag: str, output: str = "2"):
    r=CapabilityRegistry(); impl=r.register_artifact_bundle_implementation(
      "candidate",artifacts=parts(tag,output),loader_id="vdnc.bundle-json/v1",contract=MATH_CONTRACT,capability_id="tool.math")
    return r,impl


def payload_map(tag: str, output: str = "2"):
    return {aid:payload for aid,payload,_,_ in parts(tag,output)}


def task(impl, output: str = "2"):
    reg=CapabilityRegistry();reg.register("ref",lambda *_:output,MATH_CONTRACT,capability_id="tool.math")
    return TaskProgram.from_dict({"goal":"bundle atomic transaction","final_step":"probe","steps":[{
      "id":"probe","capability":"candidate","capability_contract":MATH_CONTRACT.as_dict(),
      "capability_manifest":reg.manifests["ref"].as_dict(),"implementation_manifests":[impl.as_dict()],
      "input":{"expression":"1+1"},"max_attempts":1,"acceptance":[{"type":"equals","value":output}]
    }]})
