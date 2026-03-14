"""
Background service that keeps MongoDB open positions in sync with MT5.

The service periodically invokes the existing PositionMonitor using the
current MT5 connection (bridge, direct MT5 or mock). It is designed so the
UI can always reflect the latest trades even if the live trading loop is not
running or if trades were placed manually in MT5.
"""
from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timezone
from typing import Optional, Tuple, Any, List, Dict

from position_monitor import PositionMonitor
from realtime_monitor import get_realtime_monitor

logger = logging.getLogger(__name__)


class PositionSyncService:
    """Manage background synchronization of MT5 open positions to MongoDB."""

    def __init__(
        self,
        db,
        get_mt5_connection_cb,
        is_bridge_module_cb,
        interval_seconds: float = 15.0,
    ):
        """
        Args:
            db: Motor database instance.
            get_mt5_connection_cb: Callable returning (mt5_module, is_real, error).
            is_bridge_module_cb: Callable returning True if module is the MT5 bridge client.
            interval_seconds: Polling interval for MT5 sync.
        """
        self.db = db
        self._get_mt5_connection_fn = get_mt5_connection_cb
        self._is_bridge_module_fn = is_bridge_module_cb
        self.interval_seconds = max(5.0, float(interval_seconds))
        self._task: Optional[asyncio.Task] = None
        self._stop_event = asyncio.Event()
        self._position_monitor = PositionMonitor(self.db)
        self._realtime_monitor = get_realtime_monitor(self.db)

    def running(self) -> bool:
        return self._task is not None and not self._task.done()

    async def start(self):
        if self.running():
            logger.debug("PositionSyncService already running")
            return
        logger.info(
            "🛰️ Starting PositionSyncService (interval %.1fs)", self.interval_seconds
        )
        self._stop_event.clear()
        loop = asyncio.get_running_loop()
        self._task = loop.create_task(self._run())

    async def stop(self):
        if not self.running():
            return
        logger.info("🛑 Stopping PositionSyncService...")
        self._stop_event.set()
        if self._task:
            try:
                await asyncio.wait_for(self._task, timeout=self.interval_seconds + 5.0)
            except asyncio.TimeoutError:
                logger.warning("⚠️ PositionSyncService stop timed out; cancelling task")
                self._task.cancel()
            finally:
                self._task = None

    async def trigger_manual_sync(self) -> Tuple[bool, List[Dict]]:
        """Expose manual sync for API endpoints."""
        success, positions = await self._sync_once(track_source="manual")
        return success, positions

    async def _run(self):
        while not self._stop_event.is_set():
            await self._sync_once(track_source="scheduled")
            try:
                await asyncio.wait_for(self._stop_event.wait(), timeout=self.interval_seconds)
            except asyncio.TimeoutError:
                continue

    async def _sync_once(self, track_source: str) -> Tuple[bool, List[Dict]]:
        try:
            mt5_module, _, error = self._get_mt5_connection_fn()
        except Exception as exc:
            logger.error("❌ PositionSyncService: error obtaining MT5 connection: %s", exc)
            return False, []

        if mt5_module is None:
            if error:
                logger.warning(
                    "⚠️ PositionSyncService (%s): MT5 connection unavailable (%s)",
                    track_source,
                    error,
                )
            else:
                logger.warning(
                    "⚠️ PositionSyncService (%s): MT5 connection unavailable", track_source
                )
            return False, []

        try:
            start_time = datetime.now(timezone.utc)
            is_bridge = self._is_bridge_module_fn(mt5_module)
            positions = await self._position_monitor.sync_positions_from_mt5(mt5_module, is_bridge)
            current_tickets = {pos.get("ticket") for pos in positions if pos.get("ticket") is not None}

            # Remove closed positions that remain in DB
            db_positions = await self._position_monitor.get_open_positions_from_db()
            if not positions:
                for db_pos in db_positions:
                    ticket = db_pos.get("ticket")
                    if ticket is not None:
                        await self._position_monitor.remove_position(ticket)
            else:
                for db_pos in db_positions:
                    ticket = db_pos.get("ticket")
                    if ticket not in current_tickets:
                        await self._position_monitor.remove_position(ticket)

            # ⚡ Update real-time monitor cache (PERFORMANCE)
            end_time = datetime.now(timezone.utc)
            latency_ms = (end_time - start_time).total_seconds() * 1000
            
            metrics = await self._realtime_monitor.update_positions(positions)
            if metrics:
                metrics['performance']['update_latency_ms'] = round(latency_ms, 2)

            logger.info(
                "📡 PositionSyncService (%s) synced %d position(s) at %s (%.2fms)",
                track_source,
                len(positions),
                datetime.now(timezone.utc).isoformat(),
                latency_ms
            )
            return True, positions
        except Exception as exc:
            logger.error("❌ PositionSyncService (%s) sync error: %s", track_source, exc)
            return False, []




