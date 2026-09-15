from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from experiments.capability_dataflow_fixture import composed_program, host_for, lease_for
from vdnc_vm.app_sessions import AppSessionError, DurableAppSessionStore, _sha
from vdnc_vm.capability_dataflow import CapabilityDataflowExecutionResult, CapabilityDataflowVM


def program_and_runner():
    program = composed_program()
    a, b = lease_for("producer", "a"), lease_for("consumer", "b")
    host = host_for(a, b, producer_provider="secret.native", consumer_provider="secret.managed")
    return program, lambda p: CapabilityDataflowVM(host).run(p, {"producer": a, "consumer": b})


class DurableAppSessionTests(unittest.TestCase):
    def test_verified_result_is_committed_and_survives_restart(self):
        with tempfile.TemporaryDirectory() as td:
            program, runner = program_and_runner(); store = DurableAppSessionStore(td)
            task = store.submit(program, idempotency_key="one")
            completed = store.run(task["task_id"], runner)
            self.assertEqual(completed["state"], "completed")
            self.assertTrue(completed["result"]["verified"])
            self.assertEqual(completed, DurableAppSessionStore(td).get(task["task_id"]))

    def test_queued_and_running_states_expose_no_result(self):
        with tempfile.TemporaryDirectory() as td:
            program, _ = program_and_runner(); store = DurableAppSessionStore(td)
            task = store.submit(program, idempotency_key="one")
            self.assertNotIn("result", task)
            internal = store._payload["tasks"][task["task_id"]]
            internal["state"] = "running"; internal["progress"] = "executing_uncommitted"; store._commit()
            self.assertNotIn("result", store.get(task["task_id"]))

    def test_crashed_running_task_recovers_as_interrupted_without_result(self):
        with tempfile.TemporaryDirectory() as td:
            program, _ = program_and_runner(); store = DurableAppSessionStore(td)
            task = store.submit(program, idempotency_key="one")
            internal = store._payload["tasks"][task["task_id"]]
            internal["state"] = "running"; internal["result"] = {"output": "partial"}; store._commit()
            recovered = DurableAppSessionStore(td).get(task["task_id"])
            self.assertEqual(recovered["state"], "interrupted")
            self.assertNotIn("result", recovered)

    def test_failure_exposes_typed_status_but_not_exception_message(self):
        with tempfile.TemporaryDirectory() as td:
            program, _ = program_and_runner(); store = DurableAppSessionStore(td)
            task = store.submit(program, idempotency_key="one")
            failed = store.run(task["task_id"], lambda _p: (_ for _ in ()).throw(RuntimeError("provider secret path")))
            self.assertEqual(failed["state"], "failed")
            self.assertEqual(failed["error"]["status"], "RuntimeError")
            self.assertNotIn("provider secret", json.dumps(failed))
            self.assertNotIn("result", failed)

    def test_unverified_or_wrong_runner_result_is_never_published(self):
        with tempfile.TemporaryDirectory() as td:
            program, _ = program_and_runner(); store = DurableAppSessionStore(td)
            task = store.submit(program, idempotency_key="one")
            forged = CapabilityDataflowExecutionResult({}, program.digest, False, 0, "a", "b")
            failed = store.run(task["task_id"], lambda _p: forged)
            self.assertEqual(failed["state"], "failed"); self.assertNotIn("result", failed)

    def test_idempotent_submit_returns_same_task(self):
        with tempfile.TemporaryDirectory() as td:
            program, _ = program_and_runner(); store = DurableAppSessionStore(td)
            one = store.submit(program, idempotency_key="same")
            two = store.submit(program, idempotency_key="same")
            self.assertEqual(one["task_id"], two["task_id"])
            self.assertEqual(len(store._payload["tasks"]), 1)

    def test_idempotency_key_cannot_alias_different_program(self):
        with tempfile.TemporaryDirectory() as td:
            program, _ = program_and_runner(); store = DurableAppSessionStore(td)
            store.submit(program, idempotency_key="same")
            data = program.as_dict(); data["instructions"][2]["args"]["request"]["payload"]["prompt"] += " changed"
            with self.assertRaisesRegex(AppSessionError, "idempotency_key_conflict"):
                store.submit(type(program).from_dict(data), idempotency_key="same")

    def test_retry_after_failure_increments_attempt_and_can_complete(self):
        with tempfile.TemporaryDirectory() as td:
            program, runner = program_and_runner(); store = DurableAppSessionStore(td)
            task = store.submit(program, idempotency_key="one")
            store.run(task["task_id"], lambda _p: (_ for _ in ()).throw(RuntimeError()))
            completed = store.run(task["task_id"], runner)
            self.assertEqual(completed["state"], "completed"); self.assertEqual(completed["attempt"], 2)

    def test_store_digest_tampering_fails_closed(self):
        with tempfile.TemporaryDirectory() as td:
            program, _ = program_and_runner(); store = DurableAppSessionStore(td)
            store.submit(program, idempotency_key="one")
            envelope = json.loads(store.path.read_text()); envelope["payload"]["sequence"] = 99
            store.path.write_text(json.dumps(envelope))
            with self.assertRaisesRegex(AppSessionError, "digest_mismatch"):
                DurableAppSessionStore(td)

    def test_public_record_contains_no_route_identity(self):
        with tempfile.TemporaryDirectory() as td:
            program, runner = program_and_runner(); store = DurableAppSessionStore(td)
            task = store.submit(program, idempotency_key="one")
            public = json.dumps(store.run(task["task_id"], runner)).lower()
            for term in ("provider", "backend", "model", "opaque_handle", "secret.native", "secret.managed"):
                self.assertNotIn(term, public)

    def test_pre_cancellation_store_is_migrated_on_restart(self):
        with tempfile.TemporaryDirectory() as td:
            program, runner = program_and_runner(); store = DurableAppSessionStore(td)
            task = store.submit(program, idempotency_key="one")
            envelope = json.loads(store.path.read_text())
            del envelope["payload"]["tasks"][task["task_id"]]["cancel_requested"]
            envelope["sha256"] = _sha(envelope["payload"])
            store.path.write_text(json.dumps(envelope))
            migrated = DurableAppSessionStore(td)
            self.assertEqual(migrated.run(task["task_id"], runner)["state"], "completed")


if __name__ == "__main__": unittest.main()
