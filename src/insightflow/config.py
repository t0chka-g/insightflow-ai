import os
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from pathlib import Path

from dotenv import load_dotenv

MAX_BYTES = 5 * 1024**2
MAX_ROWS = 20_000
MAX_COLS = 64
MAX_SHEETS = 20
CURRENCIES = ("RUB", "USD", "EUR", "KZT", "BYN", "CNY")
PACKAGE = Path(__file__).parent
DEMO = PACKAGE / "fixtures" / "demo.csv"


@dataclass(frozen=True)
class Config:
    data_dir: Path
    bot_token: str | None = None
    allowed: frozenset[int] = frozenset()
    chat_id: int | None = None
    api_key: str | None = None
    model: str | None = None
    base_url: str | None = None
    input_price: Decimal | None = None
    output_price: Decimal | None = None
    concurrency: int = 2
    log_level: str = "WARNING"


def config(*, live=False) -> Config:
    load_dotenv()
    data_dir = Path(os.getenv("DATA_DIR") or "data")
    if not live:
        return Config(data_dir)
    try:
        prices = [
            Decimal(os.environ[key]) if os.getenv(key) else None
            for key in ("LLM_INPUT_PRICE_PER_MILLION", "LLM_OUTPUT_PRICE_PER_MILLION")
        ]
        if any(value is not None and (not value.is_finite() or value < 0) for value in prices):
            raise ValueError
        count = int(os.getenv("MAX_CONCURRENT_ANALYSES") or "2")
        if not 1 <= count <= 4:
            raise ValueError
        allowed = frozenset(
            int(part.strip())
            for part in os.getenv("ALLOWED_USER_IDS", "").split(",")
            if part.strip()
        )
        if any(owner <= 0 for owner in allowed):
            raise ValueError
        chat = int(os.environ["TELEGRAM_CHAT_ID"]) if os.getenv("TELEGRAM_CHAT_ID") else None
        level = os.getenv("LOG_LEVEL", "WARNING").upper()
        if level not in {"DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"}:
            raise ValueError
    except (ValueError, InvalidOperation) as exc:
        raise ValueError("Проверьте ID, тарифы, LOG_LEVEL и лимит обработки в .env") from exc
    return Config(
        data_dir,
        os.getenv("BOT_TOKEN"),
        allowed,
        chat,
        os.getenv("LLM_API_KEY"),
        os.getenv("LLM_MODEL"),
        os.getenv("LLM_BASE_URL"),
        *prices,
        count,
        level,
    )
