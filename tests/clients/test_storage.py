"""PhotoStorage's client: AWS S3 by default, S3-compatible storage (Cloudflare R2) with an endpoint.

No network: signing links happens locally, and uploads go to botocore's Stubber.
"""

from urllib.parse import parse_qs, urlsplit

import pytest
from botocore.stub import Stubber
from pydantic import SecretStr, ValidationError

from app.clients.storage import SIGNED_URL_SECONDS, PhotoStorage, StorageError
from app.core.config import Settings, settings

R2_ENDPOINT = "https://account.r2.cloudflarestorage.com"


@pytest.fixture
def storage(monkeypatch: pytest.MonkeyPatch) -> PhotoStorage:
    monkeypatch.setattr(settings, "AWS_S3_BUCKET", "test-bucket")
    monkeypatch.setattr(settings, "AWS_ACCESS_KEY_ID", "test-key")
    monkeypatch.setattr(settings, "AWS_SECRET_ACCESS_KEY", SecretStr("test-secret"))
    monkeypatch.setattr(settings, "AWS_REGION", "ap-south-1")
    monkeypatch.setattr(settings, "S3_ENDPOINT_URL", None)
    return PhotoStorage()


@pytest.fixture
def r2(storage: PhotoStorage, monkeypatch: pytest.MonkeyPatch) -> PhotoStorage:
    monkeypatch.setattr(settings, "AWS_REGION", "auto")
    monkeypatch.setattr(settings, "S3_ENDPOINT_URL", R2_ENDPOINT)
    return storage


async def test_without_an_endpoint_links_go_to_aws(storage: PhotoStorage) -> None:
    url = urlsplit(await storage.signed_url("users/1/a.webp"))

    assert url.scheme == "https"
    assert (url.hostname or "").endswith(".amazonaws.com")


async def test_r2_links_are_signed_v4_and_short_lived(r2: PhotoStorage) -> None:
    url = urlsplit(await r2.signed_url("users/1/a.webp"))
    query = parse_qs(url.query)

    assert f"{url.scheme}://{url.netloc}" == R2_ENDPOINT
    assert url.path == "/test-bucket/users/1/a.webp"
    assert query["X-Amz-Algorithm"] == ["AWS4-HMAC-SHA256"]
    assert query["X-Amz-Expires"] == [str(SIGNED_URL_SECONDS)]
    assert "/auto/s3/aws4_request" in query["X-Amz-Credential"][0]
    assert "test-secret" not in url.query


async def test_r2_put_and_delete(r2: PhotoStorage) -> None:
    with Stubber(r2._client) as stub:
        stub.add_response(
            "put_object",
            {},
            {
                "Bucket": "test-bucket",
                "Key": "a.webp",
                "Body": b"picture",
                "ContentType": "image/webp",
                "CacheControl": "private, max-age=900",
            },
        )
        stub.add_response("delete_object", {}, {"Bucket": "test-bucket", "Key": "a.webp"})

        await r2.put("a.webp", b"picture", "image/webp")
        await r2.delete("a.webp")

        stub.assert_no_pending_responses()


async def test_r2_refusal_is_a_storage_error(r2: PhotoStorage) -> None:
    with Stubber(r2._client) as stub:
        stub.add_client_error("put_object", "AccessDenied", http_status_code=403)

        with pytest.raises(StorageError):
            await r2.put("a.webp", b"picture", "image/webp")


@pytest.mark.parametrize("value", [None, "", "  "])
def test_an_empty_endpoint_means_aws(value: str | None) -> None:
    assert Settings(S3_ENDPOINT_URL=value).S3_ENDPOINT_URL is None


def test_the_endpoint_loses_its_trailing_slash() -> None:
    assert Settings(S3_ENDPOINT_URL=f"{R2_ENDPOINT}/").S3_ENDPOINT_URL == R2_ENDPOINT


@pytest.mark.parametrize(
    "value", [f"{R2_ENDPOINT}/test-bucket", "http://account.r2.cloudflarestorage.com", "account"]
)
def test_a_wrong_endpoint_is_refused(value: str) -> None:
    with pytest.raises(ValidationError, match="S3_ENDPOINT_URL"):
        Settings(S3_ENDPOINT_URL=value)
