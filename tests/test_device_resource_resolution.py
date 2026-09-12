from __future__ import annotations

import unittest

from experiments.device_resource_fixture import (
    GIB,
    abstract_task,
    add_resource_candidate,
    build_resource_registry,
    device,
    explicit_task,
    replace_with_modified_profile,
    replace_with_rebound_profile,
)
from experiments.capability_resolver_fixture import signer
from vdnc_vm.resource_profiles import detect_device_profile
from vdnc_vm.runtime import ExecutionFailed, NeuralCapabilityVM


class DeviceResourceResolutionTests(unittest.TestCase):
    def test_low_ram_filters_cached_large_and_selects_downloadable_small(self):
        reg = build_resource_registry(profile=device(ram_gib=4))
        add_resource_candidate(reg, "impl.a.large-cached", installed=True, min_ram_gib=8)
        add_resource_candidate(reg, "impl.b.small-download", source=True, min_ram_gib=2)
        report = NeuralCapabilityVM(reg).run(abstract_task())
        step = report.steps["probe"]
        self.assertEqual(step.selected_capability, "impl.b.small-download")
        self.assertIn(("impl.a.large-cached", "device_ram_insufficient"), step.resolution_rejections)

    def test_missing_accelerator_filters_gpu_candidate(self):
        reg = build_resource_registry(profile=device(accelerators=("cpu",)))
        add_resource_candidate(
            reg, "impl.a.gpu", installed=True,
            required_accelerators=("cpu", "cuda"),
        )
        add_resource_candidate(reg, "impl.b.cpu", installed=True)
        report = NeuralCapabilityVM(reg).run(abstract_task())
        self.assertEqual(report.steps["probe"].selected_capability, "impl.b.cpu")
        self.assertIn(
            ("impl.a.gpu", "device_accelerator_unavailable"),
            report.steps["probe"].resolution_rejections,
        )

    def test_architecture_cpu_and_disk_limits_are_preflighted(self):
        cases = [
            (dict(architecture="x86_64"), dict(supported_architectures=("arm64",)), "device_architecture_unsupported"),
            (dict(cpu_threads=2), dict(min_cpu_threads=4), "device_cpu_insufficient"),
            (dict(disk_gib=1), dict(min_disk_gib=2), "device_disk_insufficient"),
        ]
        for dev_kwargs, candidate_kwargs, expected in cases:
            with self.subTest(expected=expected):
                reg = build_resource_registry(profile=device(**dev_kwargs))
                add_resource_candidate(reg, "impl.a.incompatible", installed=True, **candidate_kwargs)
                add_resource_candidate(reg, "impl.b.good", installed=True)
                report = NeuralCapabilityVM(reg).run(abstract_task())
                self.assertEqual(report.steps["probe"].selected_capability, "impl.b.good")
                self.assertIn(("impl.a.incompatible", expected), report.steps["probe"].resolution_rejections)

    def test_missing_resource_profile_is_rejected_when_capability_requires_it(self):
        reg = build_resource_registry()
        add_resource_candidate(reg, "impl.a.missing", installed=True, attach_profile=False)
        add_resource_candidate(reg, "impl.b.good", installed=True)
        report = NeuralCapabilityVM(reg).run(abstract_task())
        self.assertEqual(report.steps["probe"].selected_capability, "impl.b.good")
        self.assertIn(("impl.a.missing", "resource_profile_missing"), report.steps["probe"].resolution_rejections)

    def test_modified_resource_profile_cannot_reuse_old_signature(self):
        reg = build_resource_registry(profile=device(ram_gib=2))
        add_resource_candidate(reg, "impl.a.modified", installed=True, min_ram_gib=8)
        add_resource_candidate(reg, "impl.b.good", installed=True, min_ram_gib=1)
        replace_with_modified_profile(reg, "impl.a.modified", min_ram_bytes=1 * GIB)
        report = NeuralCapabilityVM(reg).run(abstract_task())
        self.assertEqual(report.steps["probe"].selected_capability, "impl.b.good")
        self.assertIn(
            ("impl.a.modified", "publisher_signature_digest_mismatch"),
            report.steps["probe"].resolution_rejections,
        )

    def test_resource_profile_cannot_be_rebound_to_other_implementation(self):
        reg = build_resource_registry()
        impl_a, *_ = add_resource_candidate(reg, "impl.a", installed=True)
        impl_b, *_ = add_resource_candidate(reg, "impl.b", installed=True)
        replace_with_rebound_profile(reg, "impl.a", impl_b.digest)
        resolved = reg.resolve_capability("neural.transformer.text-probe", reg.manifests["impl.a"])
        self.assertNotIn("impl.a", resolved.implementation_ids)
        self.assertIn(("impl.a", "resource_profile_binding_mismatch"), resolved.rejected)
        self.assertIn("impl.b", resolved.implementation_ids)

    def test_stale_resource_profile_cannot_survive_release_epoch_advance(self):
        reg = build_resource_registry()
        impl, *_ = add_resource_candidate(reg, "impl.a.stale", installed=True, release_epoch=1)
        add_resource_candidate(reg, "impl.b.good", installed=True, release_epoch=1)
        s = signer("trusted")
        scope = reg.release_scopes["impl.a.stale"]
        newer = s.sign_release(
            release_scope=scope,
            implementation_id="impl.a.stale",
            release_epoch=2,
            capability_manifest_sha256=reg.manifests["impl.a.stale"].digest,
            implementation_manifest_sha256=impl.digest,
        )
        reg.require_release_authorization("impl.a.stale", newer, release_scope=scope)
        report = NeuralCapabilityVM(reg).run(abstract_task())
        self.assertEqual(report.steps["probe"].selected_capability, "impl.b.good")
        self.assertIn(
            ("impl.a.stale", "resource_profile_release_mismatch"),
            report.steps["probe"].resolution_rejections,
        )

    def test_resource_signature_must_belong_to_authorizing_publisher(self):
        reg = build_resource_registry()
        add_resource_candidate(reg, "impl.a.bad-signer", installed=True)
        add_resource_candidate(reg, "impl.b.good", installed=True)
        profile = reg.resource_profiles["impl.a.bad-signer"]
        alternate = signer("alternate-resource")
        reg.publisher_trust.trust_key(alternate.publisher_id, alternate.key_id, alternate.public_key_bytes)
        reg.resource_profile_signatures["impl.a.bad-signer"] = alternate.sign("resource_profile", profile.digest)
        report = NeuralCapabilityVM(reg).run(abstract_task())
        self.assertEqual(report.steps["probe"].selected_capability, "impl.b.good")
        self.assertIn(
            ("impl.a.bad-signer", "resource_profile_publisher_mismatch"),
            report.steps["probe"].resolution_rejections,
        )

    def test_equal_cache_state_prefers_lower_authenticated_resource_cost(self):
        reg = build_resource_registry(profile=device(ram_gib=16))
        add_resource_candidate(reg, "impl.a.heavy", installed=True, min_ram_gib=8, min_cpu_threads=8)
        add_resource_candidate(reg, "impl.z.light", installed=True, min_ram_gib=2, min_cpu_threads=2)
        resolved = reg.resolve_capability("neural.transformer.text-probe", reg.manifests["impl.a.heavy"])
        self.assertEqual(resolved.implementation_ids[0], "impl.z.light")
        self.assertLess(resolved.candidates[0].resource_cost, resolved.candidates[1].resource_cost)

    def test_execution_rechecks_device_after_resolution(self):
        reg = build_resource_registry(profile=device(ram_gib=8))
        state = {"ram": 8}
        reg.set_device_profile_provider(lambda: device(ram_gib=state["ram"]))
        add_resource_candidate(reg, "impl.concrete", installed=True, min_ram_gib=4)
        expected = reg.manifests["impl.concrete"]
        resolved = reg.resolve_capability("neural.transformer.text-probe", expected)
        self.assertEqual(resolved.implementation_ids, ("impl.concrete",))
        state["ram"] = 2
        before = reg.artifact_loaders.execution_calls
        with self.assertRaises(ExecutionFailed) as cm:
            NeuralCapabilityVM(reg).run(explicit_task(reg, "impl.concrete"))
        self.assertEqual(cm.exception.status, "device_ram_insufficient")
        self.assertEqual(reg.artifact_loaders.execution_calls - before, 0)

    def test_local_device_probe_is_well_formed(self):
        observed = detect_device_profile(".")
        self.assertGreaterEqual(observed.ram_bytes, 0)
        self.assertGreaterEqual(observed.free_disk_bytes, 0)
        self.assertGreaterEqual(observed.cpu_threads, 1)
        self.assertIn("cpu", observed.accelerators)
        self.assertTrue(observed.architecture)


if __name__ == "__main__":
    unittest.main()
