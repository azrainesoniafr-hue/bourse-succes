"""
Validation Scheduler — runs all validations daily at 02:00 UTC.

Uses a pure asyncio sleep loop (no APScheduler dependency).
"""
from typing import Optional
from datetime import datetime, timezone, timedelta
import asyncio
import logging

logger = logging.getLogger("validation_scheduler")

_TARGET_HOUR = 2   # UTC hour for daily run
_TARGET_MIN  = 0   # UTC minute


def _seconds_until_next_run() -> float:
    """Compute seconds until next 02:00 UTC."""
    now = datetime.now(timezone.utc)
    next_run = now.replace(hour=_TARGET_HOUR, minute=_TARGET_MIN,
                           second=0, microsecond=0)
    if next_run <= now:
        next_run += timedelta(days=1)
    delta = (next_run - now).total_seconds()
    return max(delta, 1.0)


class ValidationScheduler:
    """
    Wraps ValidationEngine with a daily cron-style asyncio task.
    Start/stop are synchronous; the internal loop is a background task.
    """

    def __init__(self, engine, db):
        """
        Args:
            engine: ValidationEngine instance
            db:     AsyncIOMotorDatabase (or None)
        """
        self.engine = engine
        self.db     = db
        self._task: Optional[asyncio.Task] = None

    def start(self) -> None:
        if self._task is not None and not self._task.done():
            logger.warning("[Scheduler] Already running")
            return
        self._task = asyncio.create_task(self._loop())
        logger.info(
            f"[Scheduler] Started — next run at 0{_TARGET_HOUR}:0{_TARGET_MIN} UTC"
        )

    def stop(self) -> None:
        if self._task and not self._task.done():
            self._task.cancel()
            logger.info("[Scheduler] Stopped")
        self._task = None

    @property
    def is_running(self) -> bool:
        return self._task is not None and not self._task.done()

    # ── Internal loop ────────────────────────────────────────────────────────

    async def _loop(self) -> None:
        while True:
            wait_secs = _seconds_until_next_run()
            next_str  = datetime.now(timezone.utc) + __import__("datetime").timedelta(
                seconds=wait_secs
            )
            logger.info(
                f"[Scheduler] Sleeping {wait_secs/3600:.1f}h "
                f"until next validation run"
            )
            try:
                await asyncio.sleep(wait_secs)
            except asyncio.CancelledError:
                logger.info("[Scheduler] Cancelled during sleep")
                return

            logger.info("[Scheduler] Starting scheduled validation run")
            try:
                await self.engine.run_all(self.db)
            except asyncio.CancelledError:
                logger.info("[Scheduler] Cancelled during run")
                return
            except Exception as e:
                logger.error(f"[Scheduler] Run failed: {e}")
