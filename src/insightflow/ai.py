import asyncio
import json
import time
from dataclasses import dataclass
from decimal import Decimal
from urllib.parse import urlsplit

from openai import AsyncOpenAI, OpenAIError
from pydantic import Field

from insightflow.config import PACKAGE
from insightflow.models import Advice, Snapshot

ALTERNATIVES = {
    "OUT_OF_STOCK": "Сверить складской остаток и ближайшую поставку",
    "CRITICAL_STOCK": "Сверить дату поставки с оценкой запаса в днях",
    "LOW_STOCK": "Проверить срок доставки следующей партии",
    "CRITICAL_DRR": "Сверить цели кампаний и данные атрибуции перед корректировкой",
    "HIGH_DRR": "Проверить распределение затрат по кампаниям",
    "AD_WITHOUT_SALES": "Сверить доступность товара и настройки показов",
    "SALES_DROP": "Сопоставить изменения цены, остатков и рекламных настроек",
    "REVENUE_DROP": "Сопоставить заказы и средний чек по дням",
    "NO_SALES": "Проверить цену, видимость и доступность карточки",
}


class Recommendation(Snapshot):
    signal_id: str = Field(max_length=1800)
    action: str = Field(max_length=240)
    rationale: None = None


class SummaryResponse(Snapshot):
    recommendations: list[Recommendation] = Field(max_length=10)


@dataclass
class Reply:
    message: object
    input_tokens: int | None = None
    output_tokens: int | None = None


class Provider:
    def __init__(self, cfg):
        self.cfg = cfg

    @property
    def available(self):
        return bool(self.cfg.api_key and self.cfg.model)

    async def complete(self, messages, *, tokens, tools=None):
        options = {"tools": tools} if tools else {"response_format": {"type": "json_object"}}
        async with AsyncOpenAI(
            api_key=self.cfg.api_key, base_url=self.cfg.base_url, timeout=15, max_retries=0
        ) as client:
            response = await client.chat.completions.create(
                model=self.cfg.model, messages=messages, max_completion_tokens=tokens, **options
            )
        usage = response.usage
        return Reply(
            response.choices[0].message,
            usage.prompt_tokens if usage else None,
            usage.completion_tokens if usage else None,
        )


def prompt(name):
    return (PACKAGE / "prompts" / f"{name}.md").read_text(encoding="utf-8")


def json_data(data):
    return json.dumps(data, ensure_ascii=False, default=str, separators=(",", ":"), allow_nan=False)


def metadata(cfg, start, reply=None):
    in_tokens = reply.input_tokens if reply else None
    out_tokens = reply.output_tokens if reply else None
    cost = None
    if None not in (cfg.input_price, cfg.output_price, in_tokens, out_tokens):
        cost = (cfg.input_price * in_tokens + cfg.output_price * out_tokens) / Decimal(1_000_000)
    try:
        host = urlsplit(cfg.base_url).hostname if cfg.base_url else "api.openai.com"
    except ValueError:
        host = None
    return dict(
        model=cfg.model,
        provider=host,
        seconds=round(time.monotonic() - start, 3),
        input_tokens=in_tokens,
        output_tokens=out_tokens,
        estimated_cost=cost,
    )


AI_ERRORS = (OpenAIError, TimeoutError, ValueError, TypeError, IndexError, AttributeError, OSError)


async def advise(analysis, provider, *, enabled):
    if not enabled:
        return Advice(status="disabled")
    if not provider.available:
        return Advice(status="unconfigured")
    if not analysis.signals:
        return Advice(status="no_signals")
    start = time.monotonic()
    picked = analysis.signals[:10]
    # Short server-side aliases keep prompts bounded and exclude uploaded SKU strings.
    by_id = {f"s{i}": signal for i, signal in enumerate(picked, 1)}
    choices = {sid: (signal.action, ALTERNATIVES[signal.code]) for sid, signal in by_id.items()}
    payload = {
        "signals": [
            {
                "signal_id": sid,
                "code": s.code,
                "severity": s.severity,
                "metrics": [analysis.metrics[ref].model_dump(mode="json") for ref in s.refs],
                "actions": choices[sid],
            }
            for sid, s in by_id.items()
        ],
        "store": [
            analysis.metrics[analysis.store[k]].model_dump(mode="json")
            for k in ("revenue", "orders", "drr")
        ],
        "coverage": {"rows": analysis.quality.accepted, "days": analysis.quality.dates_observed},
    }
    reply = None
    try:
        async with asyncio.timeout(30):
            reply = await provider.complete(
                [
                    {"role": "system", "content": prompt("summary")},
                    {"role": "user", "content": json_data(payload)},
                ],
                tokens=1400,
            )
        content = reply.message.content
        if not content or len(content) > 16000:
            raise ValueError
        output = SummaryResponse.model_validate_json(content)
        actions = {}
        for item in output.recommendations:
            sid = item.signal_id
            if sid not in choices or by_id[sid].id in actions or item.action not in choices[sid]:
                raise ValueError
            actions[by_id[sid].id] = item.action
        return Advice(
            status="ok" if actions else "no_signals",
            actions=actions,
            **metadata(provider.cfg, start, reply),
        )
    except AI_ERRORS:
        return Advice(status="fallback", **metadata(provider.cfg, start, reply))
