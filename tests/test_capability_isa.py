import copy
import unittest

from experiments.capability_isa_fixture import CONTRACT_DIGEST, SEMANTIC_PROFILE, generic_program, host_for, lease_for
from vdnc_vm.capability_isa import CapabilityISAError, CapabilityISAProgram, CapabilityISAStaticVerifier, CapabilityISAVM
from vdnc_vm.portable_capability import PortableCapabilityLease


class CapabilityISATests(unittest.TestCase):
    def test_same_program_executes_on_different_internal_providers(self):
        program = generic_program()
        digests = set()
        for label, provider in [("apple", "apple.system-language-model"), ("chrome", "chrome.language-model"), ("aion", "windows.aion")]:
            lease = lease_for(label)
            result = CapabilityISAVM(host_for(lease, provider)).run(program, {"textgen": lease})
            self.assertEqual(result.output, {"value": 7})
            digests.add(result.program_digest)
        self.assertEqual(digests, {program.digest})

    def test_public_result_contains_no_provider_identity(self):
        program = generic_program()
        lease = lease_for("chrome")
        result = CapabilityISAVM(host_for(lease, "chrome.language-model")).run(program, {"textgen": lease}).as_dict()
        self.assertFalse({"provider", "provider_id", "model", "api_surface", "backend"} & set(result))

    def test_user_prompt_can_mention_apple_without_provider_lockin(self):
        program = generic_program("Compare Apple fruit varieties and return value 7.")
        self.assertTrue(CapabilityISAStaticVerifier().verify(program).passed)

    def test_provider_metadata_in_slot_is_rejected(self):
        data = generic_program().as_dict()
        data["slots"][0]["provider_id"] = "chrome"
        with self.assertRaises(CapabilityISAError):
            CapabilityISAProgram.from_dict(data)

    def test_vendor_opcode_is_rejected(self):
        data = generic_program().as_dict()
        data["instructions"][1] = {"op": "chrome.prompt", "args": {}}
        program = CapabilityISAProgram.from_dict(data)
        self.assertFalse(CapabilityISAStaticVerifier().verify(program).passed)

    def test_return_requires_verified_register(self):
        data = generic_program().as_dict()
        data["instructions"][-1] = {"op": "ret", "args": {"src": "%raw"}}
        self.assertFalse(CapabilityISAStaticVerifier().verify(CapabilityISAProgram.from_dict(data)).passed)

    def test_contract_mismatch_rejected_before_invoke(self):
        program = generic_program()
        lease = PortableCapabilityLease("neural.text.generate", "0"*64, SEMANTIC_PROFILE, "e", "x")
        host = host_for(lease, "internal")
        with self.assertRaisesRegex(CapabilityISAError, "lease_contract_digest_mismatch"):
            CapabilityISAVM(host).run(program, {"textgen": lease})
        self.assertEqual(host.invocations, 0)

    def test_semantic_verification_failure_blocks_return(self):
        program = generic_program()
        lease = lease_for("bad")
        host = host_for(lease, "internal", value=8)
        with self.assertRaisesRegex(CapabilityISAError, "runtime_verification_failed"):
            CapabilityISAVM(host).run(program, {"textgen": lease})

    def test_missing_bind_is_static_rejection(self):
        data = generic_program().as_dict(); data["instructions"].pop(0)
        program = CapabilityISAProgram.from_dict(data)
        self.assertFalse(CapabilityISAStaticVerifier().verify(program).passed)

    def test_embedded_opaque_handle_is_rejected(self):
        data = generic_program().as_dict(); data["instructions"][0]["args"]["opaque_handle"] = "secret"
        program = CapabilityISAProgram.from_dict(data)
        self.assertFalse(CapabilityISAStaticVerifier().verify(program).passed)


if __name__ == "__main__":
    unittest.main()
