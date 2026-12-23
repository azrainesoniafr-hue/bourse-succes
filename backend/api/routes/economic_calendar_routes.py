"""
Economic calendar routes — uses mitnick-economic_calendar for ForexFactory data.
"""
import asyncio
from fastapi import APIRouter
from typing import List, Dict, Any
from datetime import datetime, timezone

from config.logging_config import get_logger

logger = get_logger("economic_calendar")
router = APIRouter(prefix="/economic-calendar", tags=["Economic Calendar"])

_ec = None

def _get_ec():
    global _ec
    if _ec is None:
        # Load singleton directly from file path (hyphenated filename)
        import os
        import importlib.util

        # Works both locally and inside Docker where the working path can differ.
        _route_dir = os.path.dirname(__file__)  # .../api/routes
        _backend_dir = os.path.abspath(os.path.join(_route_dir, "..", ".."))  # .../backend

        candidate_paths = [
            os.path.join(_backend_dir, "mitnick-economic_calendar.py"),
            os.path.join(_backend_dir, "..", "mitnick-economic_calendar.py"),
            os.path.join(os.getcwd(), "mitnick-economic_calendar.py"),
            "/app/mitnick-economic_calendar.py",
        ]

        _ec_path = next((p for p in candidate_paths if os.path.exists(p)), candidate_paths[0])

        # Load module directly; do not register under a conflicting name
        spec = importlib.util.spec_from_file_location("_economic_calendar_module", _ec_path)
        if spec is None or spec.loader is None:
            raise ImportError(f"Cannot load economic calendar module from {_ec_path}")

        mod = importlib.util.module_from_spec(spec)
        # Ensure the module is importable by name for any internal relative imports
        import sys
        sys.modules[spec.name] = mod

        spec.loader.exec_module(mod)

        _ec = getattr(mod, "economic_calendar", None)
        if _ec is None:
            raise ImportError("economic_calendar singleton not found in loaded module")

        return _ec
    return _ec


def _format_event(event: Dict) -> Dict:
    """Normalize raw EconomicCalendar event dict to frontend shape."""
    raw_date = event.get("date") or event.get("time")
    if hasattr(raw_date, "isoformat"):
        date_str = raw_date.isoformat()
    elif raw_date:
        date_str = str(raw_date)
    else:
        date_str = ""

    return {
        "date":     date_str,
        "currency": event.get("currency", ""),
        "title":    event.get("title", ""),
        "impact":   str(event.get("impact", "")).capitalize(),
        "previous": event.get("previous", ""),
        "forecast": event.get("forecast", ""),
        "actual":   event.get("actual", ""),
    }


@router.get("/events")
async def get_calendar_events(hours: int = 168):
    """
    Fetch economic calendar events.
    Uses the shared EconomicCalendar singleton (ForexFactory scraping, cached).
    `fetch_error` says why the last fetch failed: the events are then the previous ones, or none at all.
    """
    try:
        ec = _get_ec()
        await ec.update_events(force=False)
        raw = ec.get_upcoming_events(hours=hours) or []
        events = [_format_event(e) for e in raw]

        return {
            "success": True,
            "events": events,
            "count": len(events),
            "fetch_error": ec.last_error,
        }

    except asyncio.TimeoutError:
        logger.error("Economic calendar fetch timed out")
        return {"success": False, "events": [], "error": "Request timed out"}
    except Exception as e:
        logger.error(f"Error fetching economic calendar: {e}")
        return {"success": False, "events": [], "error": str(e)}


@router.post("/refresh")
async def refresh_calendar():
    """Force-refresh economic calendar from ForexFactory."""
    try:
        ec = _get_ec()
        refreshed = await ec.update_events(force=True)
        raw = ec.get_upcoming_events(hours=168) or []
        events = [_format_event(e) for e in raw]
        return {
            "success": True,
            "refreshed": refreshed,
            "count": len(events),
            "events": events,
        }
    except Exception as e:
        logger.error(f"Error refreshing calendar: {e}")
        return {"success": False, "error": str(e)}
