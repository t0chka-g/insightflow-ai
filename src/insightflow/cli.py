import argparse
import asyncio
import json
from pathlib import Path
from tempfile import NamedTemporaryFile

from insightflow.analytics import analyze
from insightflow.config import CURRENCIES, DEMO, MAX_BYTES, config
from insightflow.ingestion import ImportError, inspect, normalize, text_table
from insightflow.models import Advice
from insightflow.text import summary


def arguments():
    parser = argparse.ArgumentParser(description="Аналитика магазина по таблице")
    commands = parser.add_subparsers(dest="command", required=True)
    for command in ("demo", "analyze"):
        sub = commands.add_parser(command)
        mode = sub.add_mutually_exclusive_group(required=True)
        mode.add_argument("--dry-run", action="store_true", help="Полностью offline")
        mode.add_argument(
            "--send", action="store_true", help="Разрешить реальную отправку Telegram"
        )
        sub.add_argument(
            "--ai", action="store_true", help="С --send разрешить передачу агрегатов LLM"
        )
        sub.add_argument("--output", type=Path, help="Путь к локальному JSON")
        if command == "analyze":
            sub.add_argument("path", type=Path)
            sub.add_argument(
                "--currency", choices=CURRENCIES, default="RUB", help="Валюта (RUB по умолчанию)"
            )
            sub.add_argument("--sheet")
            sub.add_argument("--mapping", type=Path)
            sub.add_argument("--header-row", type=int)
            sub.add_argument("--date-format")
            sub.add_argument("--year", type=int, choices=range(2, 9999), metavar="YEAR")
    return parser


def read_limited(path):
    with path.open("rb") as stream:
        data = stream.read(MAX_BYTES + 1)
    if len(data) > MAX_BYTES:
        raise ImportError("Файл превышает лимит 5 МиБ")
    return data


def write_output(target, payload):
    target.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    temporary = None
    try:
        with NamedTemporaryFile(
            mode="w", encoding="utf-8", dir=target.parent, prefix=".insightflow-", delete=False
        ) as stream:
            temporary = Path(stream.name)
            json.dump(payload, stream, ensure_ascii=False, indent=2)
        temporary.replace(target)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


async def run(args):
    cfg = config(live=args.send)
    if args.send and (not cfg.bot_token or not cfg.chat_id or cfg.chat_id not in cfg.allowed):
        raise ValueError("Укажите BOT_TOKEN и приватный TELEGRAM_CHAT_ID из ALLOWED_USER_IDS")
    path = DEMO if args.command == "demo" else args.path
    target = args.output or cfg.data_dir / f"{args.command}.json"
    mapping_path = getattr(args, "mapping", None)
    if any(target.resolve() == item.resolve() for item in (path, mapping_path) if item):
        raise ImportError("Для отчёта укажите другой путь через --output")

    options = {
        k: getattr(args, k)
        for k in ("currency", "header_row", "date_format", "year")
        if hasattr(args, k)
    }
    data = read_limited(path)
    sheet = getattr(args, "sheet", None)
    if path.suffix.lower() in {".csv", ".tsv"}:
        if sheet is not None:
            raise ImportError("--sheet применяется к файлам Excel")
        table, warnings = text_table(data, path.suffix.lower()), ()
    else:
        from insightflow.spreadsheets import read_table, sheets

        options_sheets = sheets(data, path.name)
        if sheet not in options_sheets:
            if sheet is None and len(options_sheets) == 1:
                sheet = options_sheets[0]
            else:
                raise ImportError("Укажите --sheet: " + ", ".join(options_sheets))
        table, warnings = read_table(data, path.name, sheet)
    edits = {}
    if mapping_path:
        mapping = json.loads(read_limited(mapping_path))
        _, headers, _ = inspect(table, options.get("header_row"))
        if not isinstance(mapping, dict):
            raise ImportError("--mapping: нужен JSON-объект поле → заголовок")
        for key, name in mapping.items():
            if headers.count(name) != 1:
                raise ImportError(f"--mapping: для {key} нужно уникальное имя заголовка")
            edits[key] = headers.index(name)
    dataset = normalize(
        table, source=path.name, sheet=sheet, mapping=edits, warnings=warnings, **options
    )
    analysis = analyze(dataset)
    advice = Advice(status="offline" if args.dry_run else "disabled")
    if getattr(args, "ai", False):
        if not args.send:
            raise ValueError("--ai поддерживается только с --send")
        from insightflow.ai import Provider, advise

        advice = await advise(analysis, Provider(cfg), enabled=True)
    message = summary(analysis, advice)
    write_output(
        target,
        {
            "source": dataset.source,
            "analysis": analysis.model_dump(mode="json"),
            "advice": advice.model_dump(mode="json"),
            "text": message,
        },
    )
    print(message)
    print(f"JSON: {target}")
    if args.send:
        from insightflow.telegram.delivery import live_send

        await live_send(cfg, message)
        print("Telegram подтвердил отправку.")
    return 0


def main():
    parser = arguments()
    try:
        return asyncio.run(run(parser.parse_args()))
    except (ValueError, OSError) as exc:
        parser.exit(2, f"Ошибка: {exc}\n")


if __name__ == "__main__":
    raise SystemExit(main())
