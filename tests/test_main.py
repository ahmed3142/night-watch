import json
import httpx
import pytest

from app.main import app


@pytest.fixture
async def client():
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as c:
        yield c


async def test_health(client):
    r = await client.get("/health")
    assert r.status_code == 200
    assert r.json() == {"status": "ok"}


@pytest.mark.parametrize("body", [b"{bad", b"[1]", b"", b"NaN", b'"x"'])
async def test_malformed_json(client, body):
    r = await client.post("/decide", content=body, headers={"content-type": "application/json"})
    assert r.status_code == 400
    assert r.json() == {"error": "MALFORMED_JSON"}


def test_responses_escape_lone_surrogates():
    from app.main import AsciiJSONResponse
    body = AsciiJSONResponse(content={"facts": {"f.last_geo": "\ud800", "name": "এন্টারপ্রাইজ"}}).body
    assert json.loads(body) == {"facts": {"f.last_geo": "\ud800", "name": "এন্টারপ্রাইজ"}}
