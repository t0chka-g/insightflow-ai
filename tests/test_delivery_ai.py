import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from insightflow.ai import Reply, advise
from insightflow.analytics import analyze
from insightflow.config import DEMO, Config
from insightflow.ingestion import csv_dataset
from insightflow.telegram.delivery import DeliveryError, deliver
from insightflow.text import chunks, summary


@pytest.mark.parametrize(
    "kind",
    [
        "valid",
        "unknown",
        "duplicate",
        "malformed",
        "unsupported",
        "timeout",
        "disabled",
        "unconfigured",
    ],
)
async def test_summary_grounding(tmp_path, kind):
    analysis = analyze(csv_dataset(DEMO.read_bytes(), "demo.csv"))
    action = analysis.signals[0].action
    item = {"signal_id": "s1", "action": action}
    if kind == "unknown":
        item["signal_id"] = "s90"
    if kind == "unsupported":
        item["action"] = "Снизьте расходы на 95%, прибыль вырастет"
    content = json.dumps({"recommendations": [item] * (2 if kind == "duplicate" else 1)})
    provider = SimpleNamespace(
        available=kind != "unconfigured",
        cfg=Config(tmp_path),
        complete=AsyncMock(
            return_value=Reply(SimpleNamespace(content="oops" if kind == "malformed" else content))
        ),
    )
    if kind == "timeout":
        provider.complete.side_effect = TimeoutError()
    advice = await advise(analysis, provider, enabled=kind != "disabled")
    assert advice.status == {
        "valid": "ok",
        "disabled": "disabled",
        "unconfigured": "unconfigured",
    }.get(kind, "fallback")
    if kind in {"disabled", "unconfigured"}:
        provider.complete.assert_not_awaited()
    else:
        provider.complete.assert_awaited_once()
        assert "TOWEL-03" not in str(provider.complete.call_args)
    assert "209 000,00 RUB" in summary(analysis, advice) and "95%" not in summary(analysis, advice)


async def test_telegram_delivery_does_not_retry():
    from insightflow.models import Advice

    analysis = analyze(csv_dataset(DEMO.read_bytes(), "demo.csv"))
    message = summary(analysis, Advice(status="offline"))
    client = SimpleNamespace(send_message=AsyncMock())
    await deliver(client, 123, message)
    client.send_message.assert_awaited_once_with(123, message)
    client.send_message.reset_mock(side_effect=True)
    client.send_message.side_effect = TimeoutError()
    with pytest.raises(DeliveryError, match="не подтверждена"):
        await deliver(client, 123, message)
    client.send_message.assert_awaited_once()


def test_plain_chunks():
    assert list(chunks("<sku>&\n" * 1000))
    assert all(len(chunk) <= 3500 for chunk in chunks("я" * 10000))


async def test_real_sdk_adapter_with_mock_http(monkeypatch, tmp_path):
    from decimal import Decimal

    import httpx
    from openai import AsyncOpenAI

    from insightflow.ai import Provider

    requests = []

    def respond(request):
        body = json.loads(request.content)
        requests.append(body)
        choices = json.loads(body["messages"][1]["content"])["signals"][0]["actions"]
        content = json.dumps({"recommendations": [{"signal_id": "s1", "action": choices[1]}]})
        return httpx.Response(
            200,
            json={
                "id": "test",
                "object": "chat.completion",
                "created": 123,
                "model": "test",
                "choices": [
                    {
                        "index": 0,
                        "finish_reason": "stop",
                        "message": {"role": "assistant", "content": content},
                    }
                ],
                "usage": {"prompt_tokens": 2000, "completion_tokens": 500, "total_tokens": 2500},
            },
        )

    def client(**kwargs):
        return AsyncOpenAI(
            **kwargs, http_client=httpx.AsyncClient(transport=httpx.MockTransport(respond))
        )

    monkeypatch.setattr("insightflow.ai.AsyncOpenAI", client)
    config = Config(
        tmp_path,
        api_key="fixture-value",
        model="test",
        base_url="https://api.example.test/v1",
        input_price=Decimal(1),
        output_price=Decimal(4),
    )
    result = await advise(
        analyze(csv_dataset(DEMO.read_bytes(), "demo.csv")), Provider(config), enabled=True
    )
    assert result.status == "ok" and result.estimated_cost == Decimal("0.004")
    assert result.input_tokens == 2000 and result.output_tokens == 500
    assert len(requests) == 1 and requests[0]["response_format"] == {"type": "json_object"}
    assert "fixture-value" not in str(requests[0]["messages"])


def test_telegram_chunks_keep_unicode_within_utf16_budget():
    from insightflow.text import chunks

    plain = "📦" * 1700 + "SKU" + "🧾" * 100
    pieces = list(chunks(plain))
    assert len(pieces) == 2
    assert "".join(pieces) == plain
    assert all(len(piece.encode("utf-16-le")) // 2 <= 3500 for piece in pieces)
