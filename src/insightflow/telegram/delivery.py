import asyncio


class DeliveryError(ValueError):
    pass


async def deliver(client, chat_id, message):
    try:
        async with asyncio.timeout(20):
            await client.send_message(chat_id, message)
    except Exception as exc:
        # Never retry sends after an ambiguous response.
        raise DeliveryError(
            "Отправка Telegram не подтверждена. Проверьте чат, доступ и сеть"
        ) from exc


async def live_send(cfg, message):
    from aiogram import Bot

    if not cfg.bot_token or not cfg.chat_id or cfg.chat_id not in cfg.allowed:
        raise DeliveryError("Укажите BOT_TOKEN и приватный TELEGRAM_CHAT_ID из ALLOWED_USER_IDS")
    try:
        async with Bot(cfg.bot_token).context() as client:
            await deliver(client, cfg.chat_id, message)
    except DeliveryError:
        raise
    except Exception as exc:
        raise DeliveryError("Проверьте BOT_TOKEN и доступ бота к приватному чату") from exc
