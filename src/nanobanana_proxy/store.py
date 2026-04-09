"""Firestore persistence for elicitations and encrypted credentials."""

from __future__ import annotations

import asyncio
import base64
import time
from datetime import UTC, datetime, timedelta
from typing import Any, Literal

from google.cloud import firestore
from google.cloud.firestore import Increment

from nanobanana_proxy.settings import Settings

CredentialStatus = Literal["not_configured", "configured", "invalid", "expired"]
ElicitationStatus = Literal["pending", "consumed", "expired"]


def _db(settings: Settings) -> firestore.Client:
    if settings.gcp_project:
        return firestore.Client(project=settings.gcp_project)
    return firestore.Client()


class NanobananaStore:
    def __init__(self, settings: Settings) -> None:
        self._settings = settings
        self._client = _db(settings)

    @property
    def _cred(self) -> firestore.CollectionReference:
        return self._client.collection("nanobanana_credentials")

    @property
    def _eli(self) -> firestore.CollectionReference:
        return self._client.collection("nanobanana_elicitations")

    @property
    def _limits(self) -> firestore.CollectionReference:
        return self._client.collection("nanobanana_limits")

    async def get_credential_status(self, user_id: str) -> CredentialStatus:
        def _run() -> CredentialStatus:
            doc = self._cred.document(user_id).get()
            if not doc.exists:
                return "not_configured"
            data = doc.to_dict() or {}
            return data.get("status", "not_configured")

        return await asyncio.to_thread(_run)

    async def save_credential(
        self,
        user_id: str,
        encrypted_blob: bytes,
        key_version: int,
    ) -> None:
        def _run() -> None:
            self._cred.document(user_id).set(
                {
                    "encrypted_blob": base64.b64encode(encrypted_blob).decode("ascii"),
                    "key_version": key_version,
                    "status": "configured",
                    "updated_at": datetime.now(tz=UTC),
                },
                merge=True,
            )

        await asyncio.to_thread(_run)

    async def get_encrypted_credential(self, user_id: str) -> dict[str, Any] | None:
        def _run() -> dict[str, Any] | None:
            doc = self._cred.document(user_id).get()
            if not doc.exists:
                return None
            data = doc.to_dict()
            if data and "encrypted_blob" in data and isinstance(data["encrypted_blob"], str):
                data["encrypted_blob"] = base64.b64decode(data["encrypted_blob"])
            return data

        return await asyncio.to_thread(_run)

    async def mark_credential_invalid(self, user_id: str) -> None:
        def _run() -> None:
            self._cred.document(user_id).set(
                {"status": "invalid", "updated_at": datetime.now(tz=UTC)},
                merge=True,
            )

        await asyncio.to_thread(_run)

    async def create_elicitation(
        self,
        elicitation_id_hash: str,
        user_id: str,
        ttl_seconds: int = 300,
    ) -> None:
        now = datetime.now(tz=UTC)

        def _run() -> None:
            self._eli.document(elicitation_id_hash).set(
                {
                    "user_id": user_id,
                    "status": "pending",
                    "created_at": now,
                    "expires_at": now + timedelta(seconds=ttl_seconds),
                }
            )

        await asyncio.to_thread(_run)

    async def consume_elicitation(
        self,
        elicitation_id_hash: str,
    ) -> str | None:
        """If valid pending elicitation, mark consumed and return user_id; else None."""

        def _run() -> str | None:
            ref = self._eli.document(elicitation_id_hash)
            transaction = self._client.transaction()

            @firestore.transactional
            def _txn(t: firestore.Transaction, r: firestore.DocumentReference) -> str | None:
                snap = r.get(transaction=t)
                if not snap.exists:
                    return None
                data = snap.to_dict() or {}
                uid = data.get("user_id")
                if data.get("status") != "pending" or not isinstance(uid, str):
                    return None
                exp = data.get("expires_at")
                if exp and exp < datetime.now(tz=UTC):
                    t.update(r, {"status": "expired"})
                    return None
                t.update(r, {"status": "consumed"})
                return uid

            return _txn(transaction, ref)

        return await asyncio.to_thread(_run)

    async def claim_elicitation_if_user_matches(
        self,
        elicitation_id_hash: str,
        authenticated_sub: str,
    ) -> str | None:
        """Consume elicitation only if pending, unexpired, and user_id matches OAuth sub."""

        def _run() -> str | None:
            ref = self._eli.document(elicitation_id_hash)
            transaction = self._client.transaction()

            @firestore.transactional
            def _txn(t: firestore.Transaction, r: firestore.DocumentReference) -> str | None:
                snap = r.get(transaction=t)
                if not snap.exists:
                    return None
                data = snap.to_dict() or {}
                uid = data.get("user_id")
                if data.get("status") != "pending" or not isinstance(uid, str):
                    return None
                exp = data.get("expires_at")
                if exp and exp < datetime.now(tz=UTC):
                    t.update(r, {"status": "expired"})
                    return None
                if uid != authenticated_sub:
                    return None
                t.update(r, {"status": "consumed"})
                return uid

            return _txn(transaction, ref)

        return await asyncio.to_thread(_run)

    async def try_acquire_global_generation(self, per_minute_limit: int = 60) -> bool:
        """Distributed fixed-window counter (cross-instance) for system-wide generate_image cap."""

        current_minute = int(time.time() // 60)

        def _run() -> bool:
            ref = self._limits.document("generate_image_global")
            transaction = self._client.transaction()

            @firestore.transactional
            def _txn(t: firestore.Transaction, r: firestore.DocumentReference) -> bool:
                snap = r.get(transaction=t)
                data = snap.to_dict() if snap.exists else {}
                stored = data.get("minute")
                count = int(data.get("count", 0))
                if stored != current_minute:
                    t.set(r, {"minute": current_minute, "count": 1})
                    return True
                if count >= per_minute_limit:
                    return False
                t.update(r, {"count": Increment(1)})
                return True

            return _txn(transaction, ref)

        return await asyncio.to_thread(_run)

    async def ping_firestore(self) -> None:
        """Lightweight read to verify Firestore reachability."""

        def _run() -> None:
            for _ in self._cred.limit(1).stream():
                break

        await asyncio.to_thread(_run)
