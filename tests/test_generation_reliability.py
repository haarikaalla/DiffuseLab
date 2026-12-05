"""Offline request-path checks; no image provider or network is used."""
from io import BytesIO

import pytest
from httpx import ASGITransport, AsyncClient
from PIL import Image

from app.main import app
from app.routes import generation_service
from app.config import settings
from app.database import init_db

pytestmark = pytest.mark.anyio


def png_bytes(width=8, height=8):
    out = BytesIO()
    Image.new("RGB", (width, height), "blue").save(out, format="PNG")
    return out.getvalue()


async def test_repeated_seed_never_overwrites(monkeypatch, tmp_path):
    monkeypatch.setattr(settings, "gallery_dir", str(tmp_path))

    async def provider(**_):
        return png_bytes()

    monkeypatch.setattr(generation_service, "_call_pollinations", provider)
    first = await generation_service.generate(prompt="blue square", seed=42)
    second = await generation_service.generate(prompt="blue square", seed=42)
    assert first["filename"] != second["filename"]
    assert len(list(tmp_path.glob("*.png"))) == 2


async def test_invalid_provider_image_is_not_saved(monkeypatch, tmp_path):
    monkeypatch.setattr(settings, "gallery_dir", str(tmp_path))

    async def provider(**_):
        return b"not an image"

    monkeypatch.setattr(generation_service, "_call_pollinations", provider)
    with pytest.raises(ValueError, match="invalid image"):
        await generation_service.generate(prompt="blue square")
    assert list(tmp_path.iterdir()) == []


async def test_provider_error_does_not_leak_response(monkeypatch):
    async def provider(**_):
        raise RuntimeError("upstream secret response")

    monkeypatch.setattr(generation_service, "generate", provider)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        result = await client.post("/api/generate", json={"prompt": "blue square"})
    assert result.status_code == 502
    assert "upstream secret" not in result.text


async def test_generated_image_is_recorded_through_api(monkeypatch, tmp_path):
    monkeypatch.setattr(settings, "gallery_dir", str(tmp_path))

    async def provider(**_):
        return png_bytes()

    monkeypatch.setattr(generation_service, "_call_pollinations", provider)
    await init_db()
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        result = await client.post("/api/generate", json={"prompt": "blue square", "seed": 42})
        assert result.status_code == 200, result.text
        image_id = result.json()["id"]
        detail = await client.get(f"/api/gallery/{image_id}")
    assert detail.status_code == 200
    assert detail.json()["filename"] == result.json()["filename"]
    assert (tmp_path / result.json()["filename"]).is_file()
