"""GCS upload and V4 signed URL generation."""

from __future__ import annotations

import asyncio
import datetime as dt

import google.auth
from google.auth import impersonated_credentials
from google.cloud import storage

from nanobanana_proxy.ids import user_id_hash
from nanobanana_proxy.settings import Settings


def _impersonated_signing_credentials(settings: Settings):
    email = (settings.gcs_signer_service_account_email or "").strip()
    if not email:
        return None
    source, _ = google.auth.default()
    return impersonated_credentials.Credentials(
        source_credentials=source,
        target_principal=email,
        target_scopes=["https://www.googleapis.com/auth/cloud-platform"],
    )


class GcsImageStore:
    def __init__(self, settings: Settings) -> None:
        self._settings = settings
        if not settings.gcs_bucket:
            raise ValueError("GCS_BUCKET is required for image storage")
        self._client = storage.Client(project=settings.gcp_project or None)

    def _bucket(self) -> storage.Bucket:
        return self._client.bucket(self._settings.gcs_bucket)

    async def ping(self) -> None:
        """Verify bucket metadata is readable (readiness)."""

        def _run() -> None:
            self._bucket().reload()

        await asyncio.to_thread(_run)

    async def upload_png_and_sign(
        self,
        *,
        user_id: str,
        request_id: str,
        data: bytes,
        content_type: str,
    ) -> tuple[str, str, dt.datetime]:
        """Return (gcs_object_path, signed_url, expires_at)."""
        prefix = self._settings.gcs_object_prefix.strip("/")
        ymd = dt.datetime.now(dt.UTC).strftime("%Y%m%d")
        uid_h = user_id_hash(user_id)
        name = f"{uid_h}/{ymd}/{request_id}.png"
        object_path = f"{prefix}/{name}" if prefix else name
        bucket = self._bucket()

        def _upload() -> None:
            blob = bucket.blob(object_path)
            blob.upload_from_string(data, content_type=content_type)

        await asyncio.to_thread(_upload)

        expires_at = dt.datetime.now(dt.UTC) + dt.timedelta(
            seconds=self._settings.gcs_signed_url_ttl_seconds
        )

        def _sign() -> str:
            blob = bucket.blob(object_path)
            signer = _impersonated_signing_credentials(self._settings)
            email = (self._settings.gcs_signer_service_account_email or "").strip()
            if signer and email:
                return blob.generate_signed_url(
                    expiration=expires_at,
                    version="v4",
                    method="GET",
                    credentials=signer,
                    service_account_email=email,
                )
            return blob.generate_signed_url(
                expiration=expires_at,
                version="v4",
                method="GET",
            )

        try:
            url = await asyncio.to_thread(_sign)
        except Exception:
            await asyncio.to_thread(_delete_blob, bucket, object_path)
            raise

        return object_path, url, expires_at


def _delete_blob(bucket: storage.Bucket, object_path: str) -> None:
    try:
        bucket.blob(object_path).delete()
    except Exception:
        pass
