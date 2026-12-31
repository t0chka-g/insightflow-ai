import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from aiogram import Bot
from aiogram.methods import AnswerCallbackQuery, SendDocument, SendMessage, SendPhoto
from aiogram.types import Update

from insightflow.config import DEMO, Config
from insightflow.service import Slots, work
from insightflow.storage import Repository
from insightflow.telegram.bot import dispatcher
from insightflow.telegram.controller import Controller


class Harness:
    def __init__(self, path, monkeypatch):
        self.payload = DEMO.read_bytes()
        self.requests = []
        self.failure = False
        self.downloads = 0
        self.repo = Repository(path)
        self.provider = SimpleNamespace(available=False)
        self.controller = Controller(
            Config(path, allowed=frozenset({1, 2})), self.repo, self.provider
        )
        self.app = dispatcher(self.controller)
        self.bot = Bot("12345:mock-token")
        self.sequence = 0
        monkeypatch.setattr(self.bot, "download", self.download)
        monkeypatch.setattr(self.bot.session, "make_request", self.request)

    async def download(self, document, destination, **kwargs):
        self.downloads += 1
        destination.write(self.payload)
        return destination

    async def request(self, bot, method, **kwargs):
        self.requests.append(method)
        if self.failure and isinstance(method, SendMessage) and method.text.startswith("Сводка"):
            from aiogram.exceptions import TelegramNetworkError

            raise TelegramNetworkError(method=method, message="test transport timeout")
        return True

    async def feed(self, *, owner=1, text=None, click=None, file=None, chat="private"):
        self.sequence += 1
        sender = {"id": owner, "is_bot": False, "first_name": "Test"}
        message = {
            "message_id": self.sequence,
            "from": sender,
            "date": 1760000000,
            "chat": {"id": owner if chat == "private" else -100, "type": chat},
        }
        update = {"update_id": self.sequence}
        if click is not None:
            update["callback_query"] = {
                "id": str(self.sequence),
                "from": sender,
                "chat_instance": "mock",
                "message": message,
                "data": click,
            }
        else:
            if file:
                message["document"] = {
                    "file_name": file,
                    "file_id": "id",
                    "file_unique_id": "u",
                    "file_size": len(self.payload),
                }
            else:
                message["text"] = text
            update["message"] = message
        await self.app.feed_update(
            self.bot, Update.model_validate(update, context={"bot": self.bot})
        )

    @property
    def messages(self):
        return [r.text for r in self.requests if isinstance(r, SendMessage)]

    def button(self, label):
        for request in reversed(self.requests):
            if markup := getattr(request, "reply_markup", None):
                for row in markup.inline_keyboard:
                    for button in row:
                        if button.text == label:
                            return button.callback_data
        raise AssertionError(f"Missing button {label}")

    async def click(self, label, owner=1):
        await self.feed(click=self.button(label), owner=owner)


@pytest.fixture
async def bot(tmp_path, monkeypatch):
    harness = Harness(tmp_path, monkeypatch)
    yield harness
    for owner in list(harness.controller.sessions):
        harness.controller.clear(owner)
    await harness.bot.session.close()


async def test_bot_offline_full_routes(bot):
    await bot.feed(text="/start")
    await bot.click("Демо")
    first = bot.repo.report(1)
    assert "209 000,00 RUB" in bot.messages[-1]
    stale_excel = bot.button("Excel")
    await bot.click("Все сигналы")
    assert "CRITICAL" not in bot.messages[-1] and "TOWEL-03" in bot.messages[-1]
    await bot.click("Далее ›")
    assert "стр. 2" in bot.messages[-1]
    await bot.feed(click=stale_excel)
    assert isinstance(bot.requests[-1], SendDocument)
    await bot.click("Графики")
    assert isinstance(bot.requests[-1], SendPhoto)
    await bot.click("Спросить AI")
    assert "не настроен" in bot.messages[-1]
    await bot.feed(text="/settings")
    await bot.click("ДРР: внимание, %: 15")
    await bot.feed(text="28")
    assert bot.repo.settings(1).drr_warning_pct == 28
    await bot.click("Сбросить настройки")
    await bot.click("Отмена")
    assert bot.repo.settings(1).drr_warning_pct == 28
    await bot.feed(text="/last")
    await bot.click("Повторить анализ")
    assert bot.repo.report(1).id != first.id
    assert bot.repo.report(1).analysis.settings.drr_warning_pct == 28
    assert bot.repo.report(1, first.id).analysis.settings.drr_warning_pct == 15
    await bot.feed(click=stale_excel)
    assert "устарел" in bot.messages[-1]
    await bot.feed(text="/reports")
    await bot.click("2")
    assert first.id in bot.messages[-1]
    await bot.click("Удалить отчёт")
    await bot.click("Подтвердить")
    assert bot.repo.report(1, first.id) is None
    await bot.feed(text="/template")
    assert [r.document.filename for r in bot.requests if isinstance(r, SendDocument)][-2:] == [
        "insightflow-template.xlsx",
        "demo.csv",
    ]
    await bot.feed(text="/help")
    assert "/delete_data" in bot.messages[-1]
    await bot.feed(text="/delete_data")
    await bot.click("Подтвердить")
    assert bot.repo.report(1) is None
    assert any(isinstance(req, AnswerCallbackQuery) for req in bot.requests)


async def test_bot_invalid_upload_confirm_cancel_and_delivery_error(bot):
    await bot.feed(file="demo.csv", owner=999)
    await bot.feed(file="demo.csv", chat="group")
    assert bot.downloads == 0
    bot.payload = b"date,sku,quantity,revenue\n2026-01-01,A,1,123"
    await bot.feed(file="sales.csv")
    assert "orders" in bot.messages[-1]
    await bot.click("Исправить соответствия")
    await bot.feed(text="orders=3 currency=EUR")
    confirm = bot.button("Анализировать · EUR")
    await bot.feed(click=confirm, owner=2)
    assert bot.repo.report(2) is None
    await bot.feed(text="/cancel")
    await bot.feed(click=confirm)
    assert "устарел" in bot.messages[-1]
    assert bot.repo.report(1) is None
    bot.payload = DEMO.read_bytes()
    await bot.feed(file="demo.csv")
    assert "Дата ← date" in bot.messages[-1]
    assert "Расходы на рекламу 42/45" in bot.messages[-1]
    bot.failure = True
    await bot.click("Анализировать · RUB")
    assert "через /last" in bot.messages[-1]
    saved = bot.repo.report(1)
    assert saved is not None and len(bot.repo.history(1)) == 1
    bot.failure = False
    await bot.feed(text="/last")
    assert saved.id in bot.messages[-1]
    bot.payload = b"\x00bad"
    await bot.feed(file="invalid.csv")
    assert "двоичных" in bot.messages[-1]
    assert bot.repo.report(1).id == saved.id


async def test_multisheet_and_ai_consent(bot, monkeypatch):
    from test_spreadsheets import make_xlsx

    bot.payload = make_xlsx()
    await bot.feed(file="demo.xlsx")
    await bot.click("2. Данные")
    assert "2026-12-26" in bot.messages[-1]
    await bot.click("Анализировать · RUB")
    assert bot.repo.report(1).analysis.store
    bot.provider.available = True
    await bot.click("Спросить AI")
    assert "Разрешите" in bot.messages[-1]
    await bot.click("Настройки")
    await bot.click("AI: выключен")
    assert not bot.repo.settings(1).ai_enabled
    await bot.click("Подтвердить")
    assert bot.repo.settings(1).ai_enabled
    await bot.feed(text="/last")
    await bot.click("Спросить AI")
    stub = AsyncMock(return_value="Данные отчёта")
    monkeypatch.setattr("insightflow.telegram.controller.answer", stub)
    await bot.feed(text="Что с выручкой?")
    await bot.feed(text="А раньше?")
    assert len(stub.await_args.args[-1]) == 1
    await bot.feed(text="/reset")
    await bot.click("Спросить AI")
    await bot.feed(text="Что с остатками?")
    assert not stub.await_args.args[-1]


async def test_slots_hold_after_cancellation():
    import threading

    entered, release = threading.Event(), threading.Event()

    def worker():
        entered.set()
        release.wait(5)

    slots = Slots(2)

    async def start():
        async with slots.claim(1) as granted:
            assert granted
            await work(worker)

    task = asyncio.create_task(start())
    try:
        assert await asyncio.to_thread(entered.wait, 2)
        task.cancel()
        await asyncio.sleep(0)
        async with slots.claim(1) as same:
            assert not same
        async with slots.claim(2) as second:
            assert second
            async with slots.claim(3) as third:
                assert not third
    finally:
        release.set()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert not slots.active


async def test_progress_delivery_failure_does_not_abort_analysis(bot):
    from aiogram.exceptions import TelegramNetworkError

    original = bot.bot.session.make_request

    async def transport(client, method, **kwargs):
        if isinstance(method, SendMessage) and method.text == "Рассчитываю показатели…":
            raise TelegramNetworkError(method=method, message="test transport timeout")
        return await original(client, method, **kwargs)

    bot.bot.session.make_request = transport
    await bot.feed(text="/demo")
    assert len(bot.repo.history(1)) == 1
    assert "209 000,00 RUB" in bot.messages[-1]


async def test_return_from_signal_page_to_current_report(bot):
    await bot.feed(text="/demo")
    report = bot.repo.report(1)
    await bot.click("Все сигналы")
    await bot.click("Далее ›")
    await bot.click("К отчёту")
    assert report.id in bot.messages[-1]
    await bot.click("Excel")
    assert isinstance(bot.requests[-1], SendDocument)
