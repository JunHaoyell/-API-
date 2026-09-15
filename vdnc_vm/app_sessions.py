from __future__ import annotations

import hashlib
import json
import os
import secrets
import threading
from pathlib import Path
from typing import Any, Callable, Mapping

from .capability_dataflow import CapabilityDataflowExecutionResult, CapabilityDataflowProgram


class AppSessionError(RuntimeError):
    pass


class AppTaskCancelled(AppSessionError):
    pass


def _canon(value: object) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


def _sha(value: object) -> str:
    return hashlib.sha256(_canon(value)).hexdigest()


class DurableAppSessionStore:
    """Crash-safe application boundary that publishes only VERIFIED VM results."""

    VERSION = "vdnc.app-session-store/1"
    STATES = {"queued", "running", "interrupted", "completed", "failed", "cancelled"}
    PROGRESS_PHASES = {"accepted", "preparing", "resolving", "executing", "verifying"}

    def __init__(self, root: str | Path):
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)
        self.path = self.root / "app-sessions.json"
        self._lock = threading.RLock()
        self._payload: dict[str, Any] = {"version": self.VERSION, "sequence": 0, "tasks": {}}
        if self.path.exists():
            self._payload = self._read()
            changed = False
            for task in self._payload["tasks"].values():
                if "cancel_requested" not in task:
                    task["cancel_requested"] = False
                    changed = True
                if task["state"] == "running":
                    task["state"] = "interrupted"
                    task["progress"] = "interrupted_before_verified_commit"
                    task["result"] = None
                    changed = True
            if changed:
                self._commit()

    def _read(self) -> dict[str, Any]:
        try:
            envelope = json.loads(self.path.read_text("utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise AppSessionError("app_session_store_unreadable") from exc
        if not isinstance(envelope, Mapping) or set(envelope) != {"payload", "sha256"}:
            raise AppSessionError("app_session_store_envelope_invalid")
        payload = envelope["payload"]
        if envelope["sha256"] != _sha(payload):
            raise AppSessionError("app_session_store_digest_mismatch")
        if (
            not isinstance(payload, Mapping)
            or payload.get("version") != self.VERSION
            or not isinstance(payload.get("sequence"), int)
            or not isinstance(payload.get("tasks"), Mapping)
        ):
            raise AppSessionError("app_session_store_payload_invalid")
        return json.loads(json.dumps(payload))

    def _commit(self) -> None:
        envelope = {"payload": self._payload, "sha256": _sha(self._payload)}
        data = _canon(envelope) + b"\n"
        tmp = self.path.with_name(f".{self.path.name}.{secrets.token_hex(8)}.tmp")
        try:
            with tmp.open("xb") as handle:
                handle.write(data)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(tmp, self.path)
            directory_fd = os.open(self.root, os.O_RDONLY)
            try:
                os.fsync(directory_fd)
            finally:
                os.close(directory_fd)
        finally:
            tmp.unlink(missing_ok=True)

    @staticmethod
    def _public(task: Mapping[str, Any]) -> dict[str, Any]:
        record = {
            "task_id": task["task_id"],
            "state": task["state"],
            "request_digest": task["request_digest"],
            "attempt": task["attempt"],
            "progress": task["progress"],
        }
        if task["state"] == "completed":
            record["result"] = task["result"]
        elif task["state"] == "failed":
            record["error"] = task["error"]
        return record

    def _submit_unlocked(self, program: CapabilityDataflowProgram, *, idempotency_key: str) -> dict[str, Any]:
        if not isinstance(idempotency_key, str) or not idempotency_key or len(idempotency_key) > 128:
            raise AppSessionError("idempotency_key_invalid")
        request_digest = program.digest
        for task in self._payload["tasks"].values():
            if task["idempotency_key"] == idempotency_key:
                if task["request_digest"] != request_digest:
                    raise AppSessionError("idempotency_key_conflict")
                return self._public(task)
        self._payload["sequence"] += 1
        task_id = f"task-{self._payload['sequence']:08d}-{secrets.token_hex(6)}"
        task = {
            "task_id": task_id,
            "idempotency_key": idempotency_key,
            "request_digest": request_digest,
            "program": program.as_dict(),
            "state": "queued",
            "attempt": 0,
            "progress": "accepted",
            "result": None,
            "error": None,
            "cancel_requested": False,
        }
        self._payload["tasks"][task_id] = task
        self._commit()
        return self._public(task)

    def submit(self, program: CapabilityDataflowProgram, *, idempotency_key: str) -> dict[str, Any]:
        with self._lock:
            return self._submit_unlocked(program, idempotency_key=idempotency_key)

    def get(self, task_id: str) -> dict[str, Any]:
        with self._lock:
            task = self._payload["tasks"].get(task_id)
            if task is None:
                raise AppSessionError("task_not_found")
            return self._public(task)

    def run(
        self,
        task_id: str,
        runner: Callable[[CapabilityDataflowProgram], CapabilityDataflowExecutionResult],
    ) -> dict[str, Any]:
        return self.run_cooperative(task_id, lambda program, _control: runner(program))

    def cancel(self, task_id: str) -> dict[str, Any]:
        with self._lock:
            task = self._payload["tasks"].get(task_id)
            if task is None:
                raise AppSessionError("task_not_found")
            if task["state"] == "completed":
                raise AppSessionError("completed_task_cannot_cancel")
            if task["state"] == "cancelled":
                return self._public(task)
            task["cancel_requested"] = True
            if task["state"] in {"queued", "failed", "interrupted"}:
                task["state"] = "cancelled"
                task["progress"] = "cancelled_without_result_commit"
                task["result"] = None
            self._commit()
            return self._public(task)

    def run_cooperative(
        self,
        task_id: str,
        runner: Callable[[CapabilityDataflowProgram, Callable[[str], None]], CapabilityDataflowExecutionResult],
    ) -> dict[str, Any]:
        with self._lock:
            task = self._payload["tasks"].get(task_id)
            if task is None:
                raise AppSessionError("task_not_found")
            if task["state"] == "completed":
                return self._public(task)
            if task["state"] == "cancelled":
                return self._public(task)
            if task["state"] not in {"queued", "failed", "interrupted"}:
                raise AppSessionError("task_already_running")
            task["state"] = "running"
            task["attempt"] += 1
            task["progress"] = "preparing"
            task["result"] = None
            task["error"] = None
            task["cancel_requested"] = False
            self._commit()

        def checkpoint(phase: str) -> None:
            if phase not in self.PROGRESS_PHASES:
                raise AppSessionError("progress_phase_invalid")
            with self._lock:
                current = self._payload["tasks"][task_id]
                if current["cancel_requested"]:
                    raise AppTaskCancelled("task_cancelled")
                current["progress"] = phase
                self._commit()

        program = CapabilityDataflowProgram.from_dict(task["program"])
        try:
            result = runner(program, checkpoint)
            if not isinstance(result, CapabilityDataflowExecutionResult) or not result.verified:
                raise AppSessionError("runner_result_not_verified")
            public_result = result.as_dict()
            with self._lock:
                task = self._payload["tasks"][task_id]
                if task["cancel_requested"]:
                    raise AppTaskCancelled("task_cancelled")
        except AppTaskCancelled:
            with self._lock:
                task = self._payload["tasks"][task_id]
                task["state"] = "cancelled"
                task["progress"] = "cancelled_without_result_commit"
                task["result"] = None
                task["error"] = None
                self._commit()
                return self._public(task)
        except Exception as exc:
            with self._lock:
                task = self._payload["tasks"][task_id]
                task["state"] = "failed"
                task["progress"] = "failed_without_result_commit"
                task["result"] = None
                task["error"] = {
                    "status": str(getattr(exc, "status", type(exc).__name__)),
                    "retryable": True,
                }
                self._commit()
                return self._public(task)
        with self._lock:
            task = self._payload["tasks"][task_id]
            task["state"] = "completed"
            task["progress"] = "verified_result_committed"
            task["result"] = public_result
            task["error"] = None
            self._commit()
            return self._public(task)
