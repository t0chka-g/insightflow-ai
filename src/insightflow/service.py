import asyncio
from contextlib import asynccontextmanager

from insightflow.ai import advise
from insightflow.analytics import analyze


async def work(function, *args, **kwargs):
    task = asyncio.create_task(asyncio.to_thread(function, *args, **kwargs))
    try:
        return await asyncio.shield(task)
    except asyncio.CancelledError:
        # Keep the caller's processing slot until the underlying thread actually exits.
        while not task.done():
            try:
                await asyncio.shield(task)
            except asyncio.CancelledError:
                continue
            except Exception:
                break
        if task.done() and not task.cancelled():
            task.exception()
        raise


class Slots:
    def __init__(self, capacity):
        self.capacity = capacity
        self.active = set()

    @asynccontextmanager
    async def claim(self, owner):
        if owner in self.active or len(self.active) >= self.capacity:
            yield False
            return
        self.active.add(owner)
        try:
            yield True
        finally:
            self.active.remove(owner)


async def create_report(repo, provider, owner, dataset, existing=None, *, status=None):
    settings = await work(repo.settings, owner)
    analysis = await work(analyze, dataset, settings)
    if status and settings.ai_enabled and provider.available and analysis.signals:
        await status()
    advice = await advise(analysis, provider, enabled=settings.ai_enabled)
    return await work(repo.save, owner, dataset, analysis, advice, existing)
