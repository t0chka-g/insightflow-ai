import asyncio
import io
import logging
import sqlite3
from dataclasses import dataclass, field
from pathlib import PurePath
from uuid import uuid4

from aiogram.exceptions import TelegramAPIError
from aiogram.types import BufferedInputFile, LinkPreviewOptions

from insightflow.config import CURRENCIES, DEMO, MAX_BYTES
from insightflow.dialogue import answer
from insightflow.exports import charts, excel, template
from insightflow.ingestion import ALIASES, ImportError, csv_dataset, inspect, label, normalize
from insightflow.models import Settings
from insightflow.service import Slots, create_report, work
from insightflow.spreadsheets import read_table, sheets
from insightflow.telegram.ui import (
    BACK,
    FIELD_NAMES,
    MENU,
    SETTING_NAMES,
    keyboard,
    report_keyboard,
)
from insightflow.text import chunks, details, summary

LOG = logging.getLogger(__name__)
TTL = 600
PENDING_LIMIT = 12
START = (
    "InsightFlow AI · аналитик магазина\n\n"
    "Отправьте таблицу дневных продаж, рекламы и остатков. "
    "Я покажу, что требует внимания и какие действия проверить. Можно начать с демо."
)
UPLOAD = (
    "Отправьте документ CSV, TSV, XLS или XLSX до 5 МиБ. Одна строка на дату и SKU. "
    "Обязательные поля: дата, SKU, заказы, выручка. Для рекламы и запаса полезны расходы, "
    "остаток и проданные единицы. Перед расчётом проверьте поля и подтвердите валюту."
)
HELP = (
    UPLOAD + "\n\nДРР требует полного покрытия расходов. Без проданных единиц запас в днях "
    "может оцениваться по заказам. Для короткой истории показывается изменение за день. "
    "Себестоимость, комиссии и причины изменений не определяются.\n\n"
    "AI выключен до вашего согласия. При включении внешнему API передаются ограниченные "
    "показатели, а в диалоге также вопросы и относящиеся к ним ответы инструментов с SKU. "
    "Файлы целиком, Telegram ID и секреты в модель не отправляются. Не вводите секреты в вопрос. "
    "Отчёты и настройки хранятся локально до удаления. "
    "/delete_data удаляет ваши данные, /reset сбрасывает диалог, /cancel отменяет текущий шаг."
)
STALE = "Этот выбор устарел. Откройте актуальный отчёт или повторите шаг."


class LimitedBuffer(io.BytesIO):
    def write(self, data):
        if self.tell() + len(data) > MAX_BYTES:
            raise ImportError("Полученный файл превышает 5 МиБ")
        return super().write(data)


@dataclass
class Session:
    kind: str
    item: object = None
    token: str = field(default_factory=lambda: uuid4().hex[:8])
    timer: asyncio.TimerHandle | None = None


@dataclass
class Upload:
    source: str
    data: bytes = b""
    options: tuple = ()
    sheet: str | None = None
    table: list = field(default_factory=list)
    warnings: tuple = ()
    header: int | None = None
    mapping: dict = field(default_factory=dict)
    currency: str = "RUB"
    date_format: str | None = None
    year: int | None = None
    dataset: object = None


class Controller:
    def __init__(self, cfg, repo, provider):
        self.cfg = cfg
        self.repo = repo
        self.provider = provider
        self.slots = Slots(cfg.concurrency)
        self.sessions = {}
        self.selected = {}
        self.history = {}

    def authorized(self, msg, sender):
        return bool(
            sender
            and msg
            and msg.chat.type == "private"
            and msg.chat.id == sender.id
            and sender.id in self.cfg.allowed
        )

    def clear(self, owner):
        session = self.sessions.pop(owner, None)
        if session and session.timer:
            session.timer.cancel()

    def session(self, owner, kind, item=None):
        self.clear(owner)
        session = Session(kind, item)
        session.timer = asyncio.get_running_loop().call_later(
            TTL, self.expire, owner, session.token
        )
        self.sessions[owner] = session
        return session

    def expire(self, owner, token):
        session = self.sessions.get(owner)
        if session and session.token == token:
            if session.kind == "ask":
                self.history.pop(owner, None)
            self.clear(owner)

    def forget(self, owner):
        self.clear(owner)
        self.selected.pop(owner, None)
        self.history.pop(owner, None)

    async def say(self, msg, text, markup=None):
        pieces = list(chunks(text))
        for index, piece in enumerate(pieces):
            await msg.answer(
                piece,
                reply_markup=markup if index == len(pieces) - 1 else None,
                link_preview_options=LinkPreviewOptions(is_disabled=True),
            )

    async def guarded(self, owner, msg, action, *args):
        async with self.slots.claim(owner) as granted:
            if not granted:
                await self.say(
                    msg, "Обработка уже идёт или все слоты заняты. Повторите после завершения."
                )
                return
            try:
                await action(owner, msg, *args)
            except ImportError as exc:
                await self.say(msg, str(exc), keyboard((("Шаблон", "m:template"),), BACK))
            except asyncio.TimeoutError:
                await self.say(msg, "Операция не завершилась вовремя. Повторите действие.")
            except TelegramAPIError:
                LOG.warning("Telegram operation failed")
                try:
                    await self.say(
                        msg,
                        "Telegram не подтвердил операцию. Сохранённый отчёт доступен через /last.",
                    )
                except TelegramAPIError:
                    LOG.warning("Telegram notification failed")
            except (OSError, sqlite3.Error):
                LOG.warning("Local operation failed")
                await self.say(
                    msg, "Локальная операция недоступна. Проверьте место на диске и каталог данных."
                )

    async def message(self, msg):
        sender = msg.from_user
        if not self.authorized(msg, sender):
            if msg.chat.type == "private":
                await self.say(msg, "Для работы с ботом нужен доступ от администратора.")
            return
        if msg.document:
            await self.guarded(sender.id, msg, self.upload, msg.document)
            return
        if not msg.text:
            await self.say(msg, "Отправьте таблицу как документ или откройте /start.")
            return
        if msg.text.startswith("/"):
            action = msg.text.split(maxsplit=1)[0].split("@", 1)[0][1:]
            await self.guarded(sender.id, msg, self.menu, action)
        else:
            await self.guarded(sender.id, msg, self.input, msg.text)

    async def callback(self, query):
        msg = query.message
        if not self.authorized(msg, query.from_user) or not hasattr(msg, "answer"):
            await query.answer("Действие недоступно", show_alert=True)
            return
        await query.answer()
        await self.guarded(query.from_user.id, msg, self.route, query.data or "")

    async def menu(self, owner, msg, action):
        self.clear(owner)
        if action == "start":
            self.history.pop(owner, None)
            self.selected.pop(owner, None)
            await self.say(msg, START, keyboard(*MENU))
        elif action == "upload":
            self.session(owner, "upload")
            await self.say(msg, UPLOAD, keyboard((("Шаблон", "m:template"),), BACK))
        elif action == "demo":
            dataset = await work(lambda: csv_dataset(DEMO.read_bytes(), DEMO.name))
            await self.calculate(owner, msg, dataset)
        elif action == "last":
            await self.show_report(owner, msg, await work(self.repo.report, owner))
        elif action == "reports":
            await self.list_reports(owner, msg)
        elif action == "settings":
            await self.settings(owner, msg)
        elif action == "template":
            await msg.answer_document(
                BufferedInputFile(await work(template), "insightflow-template.xlsx")
            )
            await msg.answer_document(
                BufferedInputFile(DEMO.read_bytes(), "demo.csv"), reply_markup=keyboard(BACK)
            )
        elif action == "help":
            await self.say(msg, HELP, keyboard(BACK))
        elif action in {"cancel", "reset"}:
            self.history.pop(owner, None)
            await self.say(
                msg,
                "Текущий шаг отменён." if action == "cancel" else "Диалог сброшен.",
                self.back_to_report(owner),
            )
        elif action == "delete_data":
            state = self.session(owner, "delete_all")
            await self.confirm(msg, state, "Удалить все ваши отчёты, данные и настройки?")
        else:
            await self.say(msg, "Доступные действия в /start и /help.", keyboard(BACK))

    def back_to_report(self, owner):
        current = self.selected.get(owner)
        return report_keyboard(current) if current else keyboard(BACK)

    async def confirm(self, msg, state, text):
        await self.say(
            msg,
            text,
            keyboard((("Подтвердить", f"s:{state.token}:yes"), ("Отмена", "m:cancel")), BACK),
        )

    async def upload(self, owner, msg, document):
        source = label(document.file_name or "")
        if PurePath(source).suffix.lower() not in {".csv", ".tsv", ".xls", ".xlsx"}:
            raise ImportError("Поддерживаются CSV, TSV, XLS и XLSX")
        if document.file_size is not None and document.file_size > MAX_BYTES:
            raise ImportError("Лимит файла 5 МиБ. Отправьте таблицу меньшего размера")
        self.clear(owner)
        if sum(isinstance(state.item, Upload) for state in self.sessions.values()) >= PENDING_LIMIT:
            raise ImportError("Слишком много открытых загрузок. Повторите позже")
        size = f" · {document.file_size / 1024:.1f} КиБ" if document.file_size is not None else ""
        await self.say(msg, f"Получен {source}{size}. Проверяю структуру…")
        with LimitedBuffer() as buffer:
            async with asyncio.timeout(25):
                await msg.bot.download(document, destination=buffer, timeout=20)
            data = buffer.getvalue()
        options = await work(sheets, data, source)
        upload = Upload(source, data, options)
        if len(options) == 1:
            await self.choose_sheet(owner, msg, upload, 0)
            return
        state = self.session(owner, "sheet", upload)
        rows = [
            ((f"{index + 1}. {label(name)[:45]}", f"s:{state.token}:sheet:{index}"),)
            for index, name in enumerate(options)
        ]
        await self.say(
            msg, "Выберите лист для анализа.", keyboard(*rows, (("Отмена", "m:cancel"),))
        )

    async def choose_sheet(self, owner, msg, upload, index):
        if not 0 <= index < len(upload.options):
            await self.say(msg, STALE)
            return
        upload.sheet = upload.options[index]
        upload.table, upload.warnings = await work(
            read_table, upload.data, upload.source, upload.sheet
        )
        upload.data = b""
        await self.preflight(owner, msg, upload)

    async def preflight(self, owner, msg, upload):
        state = self.session(owner, "confirm_upload", upload)
        upload.dataset = None
        try:
            upload.dataset = await work(
                normalize,
                upload.table,
                source=upload.source,
                currency=upload.currency,
                sheet=upload.sheet,
                header_row=upload.header,
                mapping=upload.mapping,
                date_format=upload.date_format,
                year=upload.year,
                warnings=upload.warnings,
            )
        except ImportError as exc:
            await self.say(
                msg,
                str(exc),
                keyboard(
                    (("Исправить соответствия", f"s:{state.token}:edit"), ("Отмена", "m:cancel")),
                    (("Шаблон", "m:template"),),
                    BACK,
                ),
            )
            return
        data = upload.dataset
        q = data.quality
        first, last = data.period
        fields = "\n".join(f"{FIELD_NAMES[key]} ← {value}" for key, value in data.mapping.items())
        missing = [
            f"{FIELD_NAMES[key]} {q.coverage[key]}/{q.accepted}"
            for key in ("ad_spend", "stock", "units_sold", "ad_revenue")
            if q.coverage[key] < q.accepted
        ]
        source = upload.source
        if upload.sheet:
            source += f" · лист {label(upload.sheet)}"
        text = (
            f"Проверьте структуру · {source}\n{first} — {last} · {data.currency} · "
            f"{len({r.sku for r in data.rows})} SKU · {q.accepted}/{q.read} строк принято\n\n{fields}"
        )
        if missing:
            text += "\nНеполное покрытие: " + ", ".join(missing)
        if q.coverage["units_sold"] < q.accepted:
            text += "\nПри отсутствии проданных единиц запас может оцениваться по заказам."
        if q.warnings:
            text += "\n" + "\n".join(warning[:450] for warning in q.warnings)
        await self.say(
            msg,
            text,
            keyboard(
                ((f"Анализировать · {data.currency}", f"s:{state.token}:run"),),
                (("Исправить соответствия", f"s:{state.token}:edit"), ("Отмена", "m:cancel")),
                BACK,
            ),
        )

    async def edit_upload(self, owner, msg, upload):
        self.session(owner, "edit_upload", upload)
        try:
            number, headers, _ = await work(inspect, upload.table, upload.header)
            description = f"Строка заголовка: {number}\n" + "\n".join(
                f"{i + 1}. {name}" for i, name in enumerate(headers)
            )
        except ImportError:
            description = "Строки: " + ", ".join(str(number) for number, _ in upload.table[:10])
        await self.say(
            msg,
            description + "\n\n"
            "Отправьте назначения через пробел, например orders=3 revenue=4. "
            "Поля: " + ", ".join(ALIASES) + ".\n"
            "Дополнительно: header=2, currency=RUB, date_format=%d/%m/%Y, year=2026. "
            "Валюты: " + ", ".join(CURRENCIES) + ".",
            keyboard((("Отмена", "m:cancel"),), BACK),
        )

    async def calculate(self, owner, msg, dataset, existing=None):
        self.clear(owner)

        async def progress(text):
            try:
                await self.say(msg, text)
            except TelegramAPIError:
                LOG.warning("Telegram progress notification failed")

        await progress("Рассчитываю показатели…")
        report = await create_report(
            self.repo,
            self.provider,
            owner,
            dataset,
            existing,
            status=lambda: progress("Готовлю рекомендации…"),
        )
        await self.show_report(owner, msg, report)

    async def show_report(self, owner, msg, report):
        self.clear(owner)
        if report is None:
            await self.say(
                msg, "Отчётов пока нет. Отправьте таблицу или запустите демо.", keyboard(*MENU)
            )
            return
        if self.selected.get(owner) != report.id:
            self.history.pop(owner, None)
        self.selected[owner] = report.id
        await self.say(
            msg, summary(report.analysis, report.advice, report.id), report_keyboard(report.id)
        )

    async def list_reports(self, owner, msg):
        history = await work(self.repo.history, owner)
        if not history:
            await self.show_report(owner, msg, None)
            return
        token = self.session(owner, "history", {entry["id"] for entry in history}).token
        entries = [
            f"{i + 1}. {item['created'][:10]} · {item['source']} · {item['period']} · "
            f"сигналов: {item['signal_count']}"
            for i, item in enumerate(history)
        ]
        buttons = [(str(i + 1), f"s:{token}:open:{entry['id']}") for i, entry in enumerate(history)]
        await self.say(
            msg,
            "История отчётов\n" + "\n".join(entries),
            keyboard(*(buttons[i : i + 5] for i in range(0, len(buttons), 5)), BACK),
        )

    async def settings(self, owner, msg):
        settings = await work(self.repo.settings, owner)
        token = self.session(owner, "settings").token
        buttons = [
            ((f"{name}: {getattr(settings, key)}", f"s:{token}:setting:{key}"),)
            for key, name in SETTING_NAMES.items()
        ]
        ai = "AI: включён" if settings.ai_enabled else "AI: выключен"
        if not self.provider.available:
            ai += " (API не настроен)"
        await self.say(
            msg,
            "Настройки применяются к следующему анализу. Выберите порог.",
            keyboard(
                *buttons,
                ((ai, f"s:{token}:ai"),),
                (("Сбросить настройки", f"s:{token}:defaults"),),
                BACK,
            ),
        )

    async def route(self, owner, msg, data):
        parts = data.split(":")
        if len(parts) == 2 and parts[0] == "m":
            await self.menu(owner, msg, parts[1])
            return
        if len(parts) in (3, 4) and parts[0] == "r" and self.selected.get(owner) == parts[1]:
            report = await work(self.repo.report, owner, parts[1])
            if report:
                await self.report_action(owner, msg, report, parts[2], parts[3:])
                return
        state = self.sessions.get(owner)
        if (
            len(parts) in (3, 4)
            and parts[0] == "s"
            and state
            and state.token == parts[1]
            and await self.session_action(owner, msg, state, parts[2], parts[3:])
        ):
            return
        await self.say(msg, STALE, self.back_to_report(owner))

    async def session_action(self, owner, msg, state, action, args):
        kind, item = state.kind, state.item
        if kind == "sheet" and action == "sheet" and args and args[0].isdigit():
            await self.choose_sheet(owner, msg, item, int(args[0]))
        elif kind == "confirm_upload" and action == "edit":
            await self.edit_upload(owner, msg, item)
        elif kind == "confirm_upload" and action == "run" and item.dataset:
            await self.calculate(owner, msg, item.dataset)
        elif kind == "history" and action == "open" and args and args[0] in item:
            await self.show_report(owner, msg, await work(self.repo.report, owner, args[0]))
        elif kind == "settings" and action == "setting" and args and args[0] in SETTING_NAMES:
            self.session(owner, "setting", args[0])
            await self.say(
                msg,
                f"Отправьте число для порога «{SETTING_NAMES[args[0]]}».",
                keyboard((("Отмена", "m:cancel"),), BACK),
            )
        elif kind == "settings" and action == "defaults":
            await self.confirm(
                msg, self.session(owner, "defaults"), "Вернуть пороги по умолчанию и выключить AI?"
            )
        elif kind == "settings" and action == "ai":
            settings = await work(self.repo.settings, owner)
            if settings.ai_enabled:
                await work(
                    self.repo.save_settings,
                    owner,
                    settings.model_copy(update={"ai_enabled": False}),
                )
                self.history.pop(owner, None)
                await self.settings(owner, msg)
            elif not self.provider.available:
                await self.say(msg, "Оператору нужно настроить LLM_API_KEY и LLM_MODEL.")
            else:
                await self.confirm(
                    msg,
                    self.session(owner, "ai"),
                    "Разрешить передачу внешнему AI агрегатов, "
                    "выбранных SKU и ваших вопросов? Доступ можно выключить в настройках.",
                )
        elif action == "yes" and kind in {"delete_report", "delete_all", "defaults", "ai"}:
            await self.apply_confirmation(owner, msg, kind, item)
        else:
            return False
        return True

    async def apply_confirmation(self, owner, msg, kind, item):
        self.clear(owner)
        if kind == "delete_report":
            removed = await work(self.repo.delete_report, owner, item)
            self.forget(owner)
            await self.say(
                msg, "Отчёт удалён." if removed else "Отчёт уже недоступен.", keyboard(*MENU)
            )
        elif kind == "delete_all":
            await work(self.repo.delete_all, owner)
            self.forget(owner)
            await self.say(msg, "Ваши отчёты, наборы и настройки удалены.", keyboard(*MENU))
        elif kind == "defaults":
            await work(self.repo.save_settings, owner, Settings())
            self.history.pop(owner, None)
            await self.settings(owner, msg)
        else:
            settings = await work(self.repo.settings, owner)
            await work(
                self.repo.save_settings, owner, settings.model_copy(update={"ai_enabled": True})
            )
            await self.settings(owner, msg)

    async def report_action(self, owner, msg, report, action, args):
        self.clear(owner)
        analysis = report.analysis
        if action == "signals" and args and args[0].isdigit():
            page = int(args[0])
            size = 8
            start = page * size
            if page and start >= len(analysis.signals):
                await self.say(msg, STALE, report_keyboard(report.id))
                return
            subset = analysis.model_copy(update={"signals": analysis.signals[start : start + size]})
            buttons = []
            if page:
                buttons.append(("‹ Назад", f"r:{report.id}:signals:{page - 1}"))
            if start + size < len(analysis.signals):
                buttons.append(("Далее ›", f"r:{report.id}:signals:{page + 1}"))
            page_keyboard = (
                keyboard(buttons, (("К отчёту", f"r:{report.id}:view"),), BACK)
                if buttons
                else report_keyboard(report.id)
            )
            await self.say(
                msg, f"Сигналы · {report.id} · стр. {page + 1}\n\n" + details(subset), page_keyboard
            )
        elif action == "view" and not args:
            await self.show_report(owner, msg, report)
        elif action == "delete":
            await self.confirm(
                msg, self.session(owner, "delete_report", report.id), "Удалить выбранный отчёт?"
            )
        elif action == "charts":
            for key, payload in (await work(charts, analysis)).items():
                await msg.answer_photo(BufferedInputFile(payload, f"{report.id}-{key}.png"))
        elif action in {"excel", "reanalyze"}:
            dataset = await work(self.repo.dataset, owner, report.dataset_id)
            if dataset is None:
                await self.say(msg, "Исходный набор недоступен.")
            elif action == "excel":
                payload = await work(excel, report, dataset)
                await msg.answer_document(
                    BufferedInputFile(payload, f"insightflow-{report.id}.xlsx")
                )
            else:
                await self.calculate(owner, msg, dataset, report.dataset_id)
        elif action == "ask":
            settings = await work(self.repo.settings, owner)
            if not self.provider.available:
                await self.say(
                    msg,
                    "AI API не настроен. Сигналы, Excel и графики доступны.",
                    report_keyboard(report.id),
                )
            elif not settings.ai_enabled:
                await self.say(
                    msg,
                    "Разрешите передачу данных AI в настройках.",
                    keyboard((("Настройки", "m:settings"),), BACK),
                )
            else:
                self.session(owner, "ask", report.id)
                await self.say(
                    msg,
                    f"Введите вопрос к отчёту {report.id} за {analysis.period[0]} — "
                    f"{analysis.period[1]}. Например: «Какие товары скоро закончатся?»",
                    keyboard((("Отмена", "m:cancel"),), BACK),
                )
        else:
            await self.say(msg, STALE, report_keyboard(report.id))

    async def input(self, owner, msg, text):
        state = self.sessions.get(owner)
        if not state:
            await self.say(
                msg, "Отправьте таблицу или выберите действие в /start.", keyboard(*MENU)
            )
        elif state.kind == "setting":
            try:
                current = await work(self.repo.settings, owner)
                cleaned = text.strip().replace(",", ".")
                if len(cleaned) > 16:
                    raise ValueError
                updated = Settings.model_validate(current.model_dump() | {state.item: cleaned})
            except ValueError:
                limits = (
                    "Допустимые пороги: ДРР 1–100 / 1–300%, запас 1–60 / 1–30 дней, "
                    "падение 1–100%, без заказов 2–14 целых дней. "
                    "Критический ДРР выше обычного, критический запас ниже обычного."
                )
                await self.say(msg, limits)
                return
            await work(self.repo.save_settings, owner, updated)
            await self.settings(owner, msg)
        elif state.kind == "edit_upload":
            await self.edit_input(owner, msg, state.item, text)
        elif state.kind == "ask":
            await self.ask(owner, msg, state.item, text)
        else:
            await self.say(msg, "Завершите текущий шаг кнопкой или отправьте таблицу документом.")

    async def edit_input(self, owner, msg, upload, text):
        try:
            entries = dict(part.split("=", 1) for part in text.split())
            allowed = ALIASES.keys() | {"header", "year", "date_format", "currency"}
            if not entries or set(entries) - allowed:
                raise ValueError
            metadata = {
                "header": int(entries.get("header", upload.header or 0)) or None,
                "year": int(entries.get("year", upload.year or 0)) or None,
                "currency": entries.get("currency", upload.currency).upper(),
                "date_format": entries.get("date_format", upload.date_format),
            }
            if metadata["currency"] not in CURRENCIES or (
                metadata["year"] is not None and not 2 <= metadata["year"] <= 9998
            ):
                raise ValueError
            mapping = {} if "header" in entries else upload.mapping.copy()
            mapping.update({key: int(val) - 1 for key, val in entries.items() if key in ALIASES})
        except ValueError:
            await self.say(
                msg,
                "Проверьте формат: orders=3 revenue=4 currency=RUB. "
                "Поля и номера можно отправить одним сообщением.",
            )
            return
        for key, value in metadata.items():
            setattr(upload, key, value)
        upload.mapping = mapping
        await self.preflight(owner, msg, upload)

    async def ask(self, owner, msg, report_id, question):
        if len(question) > 1000:
            await self.say(msg, "Сократите вопрос до 1000 символов.")
            return
        report = await work(self.repo.report, owner, report_id)
        settings = await work(self.repo.settings, owner)
        if not report or self.selected.get(owner) != report_id or not settings.ai_enabled:
            self.clear(owner)
            await self.say(msg, STALE)
            return
        dataset = await work(self.repo.dataset, owner, report.dataset_id)
        if dataset is None:
            await self.say(msg, "Исходный набор недоступен.")
            return
        self.session(owner, "ask", report_id)
        history = self.history.get(owner, ())
        result = await answer(self.provider, dataset, report.analysis, question, history)
        self.history[owner] = (*history, (question, result))[-4:]
        await self.say(
            msg,
            f"Отчёт {report_id} · {report.analysis.period[0]} — {report.analysis.period[1]}\n\n"
            + result,
            keyboard((("Завершить диалог", "m:cancel"),), BACK),
        )
