import asyncio
import logging

from aiogram import Bot, Dispatcher
from aiogram.exceptions import TelegramAPIError
from aiogram.types import BotCommand

from insightflow.ai import Provider
from insightflow.config import config
from insightflow.storage import Repository
from insightflow.telegram.controller import Controller

COMMANDS = {
    "start": "Главное меню",
    "upload": "Загрузить таблицу",
    "demo": "Демо",
    "last": "Последний отчёт",
    "reports": "История",
    "settings": "Настройки",
    "template": "Шаблон",
    "help": "Помощь и данные",
    "cancel": "Отменить шаг",
    "reset": "Сбросить диалог",
    "delete_data": "Удалить мои данные",
}


def dispatcher(controller):
    app = Dispatcher()
    app.message.register(controller.message)
    app.callback_query.register(controller.callback)
    return app


async def run():
    cfg = config(live=True)
    if not cfg.bot_token or not cfg.allowed:
        raise ValueError("Для запуска укажите BOT_TOKEN и ALLOWED_USER_IDS в локальном .env")
    logging.basicConfig(level=cfg.log_level)
    for namespace in ("aiogram", "httpx", "httpcore", "openai", "matplotlib"):
        logging.getLogger(namespace).setLevel(logging.CRITICAL + 1)
    controller = Controller(cfg, Repository(cfg.data_dir), Provider(cfg))
    async with Bot(cfg.bot_token).context() as bot:
        await bot.set_my_commands(
            [BotCommand(command=key, description=name) for key, name in COMMANDS.items()],
            request_timeout=15,
        )
        await dispatcher(controller).start_polling(
            bot,
            allowed_updates=["message", "callback_query"],
            tasks_concurrency_limit=32,
            close_bot_session=False,
        )


def main():
    try:
        asyncio.run(run())
    except (ValueError, TelegramAPIError, OSError):
        print(
            "Бот не запущен. Проверьте BOT_TOKEN, ALLOWED_USER_IDS, доступ к Telegram и каталог DATA_DIR."
        )
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
