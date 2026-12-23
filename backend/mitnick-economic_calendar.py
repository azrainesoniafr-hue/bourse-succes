"""
Economic Calendar - Real-time news filter using ForexFactory JSON API
Blocks trades around high-impact economic announcements to avoid volatility spikes
"""
import asyncio
import logging
from datetime import datetime, timezone, timedelta
from typing import List, Dict, Optional, Tuple
import aiohttp
from dateutil import parser as date_parser

logger = logging.getLogger(__name__)


class EconomicCalendar:
    """
    Real-time Economic Calendar using ForexFactory JSON API
    
    Features:
    - Fetches live economic events from ForexFactory
    - Filters by impact level (High, Medium, Low)
    - Smart blocking windows around high-impact news
    - Currency-specific filtering for forex pairs
    - Automatic cache refresh
    """
    
    # ForexFactory JSON API endpoint
    API_URL = "https://nfs.faireconomy.media/ff_calendar_thisweek.json"
    
    # Impact-based blocking windows (minutes before/after event)
    BLOCKING_WINDOWS = {
        "High": {"before": 15, "after": 15},      # High impact: 15min window
        "Medium": {"before": 5, "after": 5},      # Medium impact: 5min window (optional)
        "Low": {"before": 0, "after": 0}          # Low impact: no blocking
    }
    
    # Major forex currencies
    FOREX_CURRENCIES = ["USD", "EUR", "GBP", "JPY", "AUD", "NZD", "CAD", "CHF"]

    # Indices and oil have no currency in their name: owner's decision 2026-11-05, block them on USD news
    USD_NEWS_SYMBOLS = ("US30", "US100", "US500", "US2000", "NAS100", "SPX500", "GER40", "USOIL", "UKOIL", "WTI")
    
    def __init__(self):
        self.events_cache: List[Dict] = []
        self._events_by_currency: Dict[str, List[Dict]] = {}  # ✅ NEW: O(1) lookup
        self._high_impact_events: List[Dict] = []  # ✅ NEW: Pre-filtered
        self.last_update: Optional[datetime] = None
        self.last_error: Optional[str] = None  # Why the last fetch failed; None when it worked, even with no event left
        self.cache_duration_minutes = 30
        self._retry_after: Optional[datetime] = None  # ForexFactory answers 429 when polled in a loop
        
        # Configuration
        self.block_high_impact = True
        self.block_medium_impact = False
        self.block_low_impact = False
        
        logger.info("📅 Economic Calendar initialized (ForexFactory JSON API)")
        logger.info(f"   High Impact: ±{self.BLOCKING_WINDOWS['High']['before']}min blocking window")
        logger.info(f"   Medium Impact: {'Enabled' if self.block_medium_impact else 'Disabled'}")
        logger.info(f"   Cache refresh: every {self.cache_duration_minutes} minutes")
    
    async def fetch_events(self) -> List[Dict]:
        """
        Fetch economic events from ForexFactory JSON API
        
        Returns:
            List of parsed economic events
        """
        try:
            logger.info(f"📡 Fetching events from {self.API_URL}")
            
            async with aiohttp.ClientSession() as session:
                async with session.get(self.API_URL, timeout=10) as response:
                    if response.status != 200:
                        logger.error(f"❌ API returned status {response.status}")
                        self.last_error = f"ForexFactory HTTP {response.status}"
                        return []
                    
                    data = await response.json()
                    
                    if not isinstance(data, list):
                        logger.error("❌ Invalid API response format")
                        self.last_error = "ForexFactory: the answer is not a list of events"
                        return []
                    
                    logger.info(f"✅ Received {len(data)} raw events from API")
                    
                    # Parse and filter events
                    events = []
                    now = datetime.now(timezone.utc)
                    
                    for item in data:
                        try:
                            event = self._parse_event(item, now)
                            if event:
                                events.append(event)
                        except Exception as e:
                            logger.debug(f"Error parsing event: {e}")
                            continue
                    
                    # The feed holds the whole week, past events included: with none readable it is broken, not empty
                    if not events and not any(self._readable(item) for item in data):
                        logger.error(f"❌ No readable event in the {len(data)} received")
                        self.last_error = f"ForexFactory: no readable event in the {len(data)} received"
                        return []

                    self.last_error = None
                    logger.info(f"✅ Parsed {len(events)} valid events")
                    return events
                    
        except asyncio.TimeoutError:
            logger.error("❌ API request timeout")
            self.last_error = "ForexFactory: timeout"
            return []
        except Exception as e:
            logger.error(f"❌ Error fetching events: {e}")
            self.last_error = f"ForexFactory: {type(e).__name__} {e}"
            return []
    
    @staticmethod
    def _readable(item: Dict) -> bool:
        """A title and a date that parses: _parse_event also drops the readable events out of its window"""
        try:
            return bool(item["title"].strip()) and bool(date_parser.isoparse(item["date"]))
        except Exception:
            return False

    def _parse_event(self, item: Dict, now: datetime) -> Optional[Dict]:
        """
        Parse a single event from API response
        
        Args:
            item: Raw event data from API
            now: Current UTC time
            
        Returns:
            Parsed event dict or None if invalid
        """
        try:
            # Extract fields
            title = item.get("title", "").strip()
            country = item.get("country", "").strip().upper()
            if country == "ALL":
                country = "All"
            date_str = item.get("date", "")
            impact = item.get("impact", "Low").strip()
            forecast = item.get("forecast", "").strip()
            previous = item.get("previous", "").strip()
            
            # Validate required fields
            if not title or not date_str:
                return None
            
            # Parse datetime (ISO 8601 format with timezone)
            try:
                event_time = date_parser.isoparse(date_str)
                # Ensure timezone-aware
                if event_time.tzinfo is None:
                    event_time = event_time.replace(tzinfo=timezone.utc)
                else:
                    # Convert to UTC
                    event_time = event_time.astimezone(timezone.utc)
            except Exception as e:
                logger.debug(f"Failed to parse date '{date_str}': {e}")
                return None
            
            # Filter: only keep upcoming events (next 7 days)
            time_diff_hours = (event_time - now).total_seconds() / 3600
            if time_diff_hours < -1 or time_diff_hours > 168:  # -1h to +7 days
                return None
            
            # Filter: only forex-relevant currencies
            if country not in self.FOREX_CURRENCIES and country != "All":
                return None
            
            # Normalize impact level
            impact = impact.capitalize()  # High, Medium, Low
            if impact not in ["High", "Medium", "Low"]:
                impact = "Low"
            
            # Skip holidays (not tradeable events)
            if impact == "Holiday":
                return None
            
            return {
                "title": title,
                "currency": country,
                "time": event_time,
                "impact": impact,
                "forecast": forecast,
                "previous": previous,
                "time_until": time_diff_hours
            }
            
        except Exception as e:
            logger.debug(f"Error parsing event item: {e}")
            return None
    
    async def update_events(self, force: bool = False) -> bool:
        """
        Update the events cache
        
        Args:
            force: Force update even if cache is still valid
            
        Returns:
            True if update successful
        """
        try:
            # Check if cache is still valid
            if not force and self.last_update:
                age_minutes = (datetime.now(timezone.utc) - self.last_update).total_seconds() / 60
                if age_minutes < self.cache_duration_minutes:
                    logger.debug(f"📅 Cache still valid ({age_minutes:.1f}min old)")
                    return True
            
            if not force and self._retry_after and datetime.now(timezone.utc) < self._retry_after:
                return False

            logger.info("📅 Updating economic calendar...")
            
            # Fetch fresh events
            events = await self.fetch_events()
            
            if not events:
                logger.warning("⚠️ No events fetched, keeping old cache")
                self._retry_after = datetime.now(timezone.utc) + timedelta(minutes=5)
                return False
            
            # Keep what _parse_event kept (-1h to +7 days): an event just released
            # still blocks for BLOCKING_WINDOWS "after", and the News page asks 168h.
            now = datetime.now(timezone.utc)
            upcoming_events = events

            # Update cache
            self.events_cache = upcoming_events
            self.last_update = now
            
            # ✅ OPTIMIZATION: Index events by currency for O(1) lookup
            self._events_by_currency = {}
            self._high_impact_events = []
            
            for event in upcoming_events:
                curr = event.get('currency', '')
                if curr:
                    if curr not in self._events_by_currency:
                        self._events_by_currency[curr] = []
                    self._events_by_currency[curr].append(event)
                
                if event.get('impact') == 'High':
                    self._high_impact_events.append(event)
            
            logger.info(f"✅ Calendar updated: {len(upcoming_events)} events (-1h to +7 days)")
            logger.info(f"   Indexed: {len(self._high_impact_events)} high-impact across {len(self._events_by_currency)} currencies")
            
            # Log high-impact events
            high_impact = [e for e in upcoming_events if e["impact"] == "High"]
            if high_impact:
                logger.info(f"🚨 {len(high_impact)} HIGH IMPACT events (-1h to +7 days):")
                for event in high_impact[:5]:  # Show first 5
                    time_str = event['time'].strftime('%Y-%m-%d %H:%M UTC')
                    logger.info(f"   • {time_str} | {event['currency']} | {event['title']}")
            
            return True
            
        except Exception as e:
            logger.error(f"❌ Error updating calendar: {e}")
            self.last_error = f"calendar update: {type(e).__name__} {e}"
            return False
    
    def can_trade_now(self, symbol: str) -> Tuple[bool, str]:
        """
        Check if a trade can be opened now based on economic calendar
        
        Financial Logic:
        - Extract currencies from forex pair (e.g., GBPUSD -> GBP, USD)
        - Check for high-impact news affecting either currency
        - Block trades in the time window around the event
        - Allow trades while forex is closed (Saturday, Sunday before 21:00 UTC)

        Args:
            symbol: Trading symbol (e.g., "GBPUSD", "EURUSD")
            
        Returns:
            (can_trade, reason): True if trading allowed, False with reason if blocked
        """
        try:
            now = datetime.now(timezone.utc)
            
            # Forex reopens Sunday evening UTC, and Asian releases fall right after it
            if now.weekday() == 5 or (now.weekday() == 6 and now.hour < 21):
                return True, "✅ Weekend - No economic news"
            
            # Cache validation
            if not self.last_update:
                return False, "⛔ No calendar data loaded - blocked by precaution"
            
            cache_age_hours = (now - self.last_update).total_seconds() / 3600
            if cache_age_hours > 2:
                logger.warning(f"⚠️ Calendar cache is stale ({cache_age_hours:.1f}h old)")
                return False, f"⛔ Stale calendar data ({cache_age_hours:.1f}h) - blocked by precaution"
            
            # Extract currencies from symbol
            currencies = self._extract_currencies(symbol)
            if not currencies:
                return True, f"✅ Non-forex symbol ({symbol})"
            
            # ✅ OPTIMIZATION: Use indexed lookup (O(1) instead of O(n))
            events_to_check = []
            for curr in currencies:
                events_to_check.extend(self._events_by_currency.get(curr, []))
            
            # Add "All" currency events if any
            events_to_check.extend(self._events_by_currency.get('All', []))
            
            # Check for blocking events (much faster with indexed data)
            for event in events_to_check:
                # Filter by impact level
                impact = event["impact"]
                if impact == "High" and not self.block_high_impact:
                    continue
                if impact == "Medium" and not self.block_medium_impact:
                    continue
                if impact == "Low" and not self.block_low_impact:
                    continue
                
                # Skip low-impact events (never block)
                if impact == "Low":
                    continue
                
                # Calculate time difference
                event_time = event["time"]
                time_diff_minutes = (event_time - now).total_seconds() / 60
                
                # Get blocking window for this impact level
                window = self.BLOCKING_WINDOWS[impact]
                block_before = window["before"]
                block_after = window["after"]
                
                # Check if we're in the blocking window
                if -block_after <= time_diff_minutes <= block_before:
                    # Determine if before or after event
                    if time_diff_minutes > 0:
                        # Event is upcoming
                        minutes_to_event = int(time_diff_minutes)
                        return False, (
                            f"🚨 NEWS BLOCK: {event['title']} ({event['currency']}) "
                            f"in {minutes_to_event}min - {impact} impact event approaching"
                        )
                    else:
                        # Event already occurred
                        minutes_since_event = int(abs(time_diff_minutes))
                        return False, (
                            f"🚨 NEWS BLOCK: {event['title']} ({event['currency']}) "
                            f"occurred {minutes_since_event}min ago - waiting for market stabilization"
                        )
            
            return True, "✅ No major news events - trade allowed"
            
        except Exception as e:
            logger.error(f"❌ Error checking calendar: {e}")
            return False, "⛔ Calendar check error - blocked by precaution"
    
    def _extract_currencies(self, symbol: str) -> List[str]:
        """
        Extract currency codes from forex symbol
        
        Examples:
            GBPUSD -> [GBP, USD]
            EURUSD -> [EUR, USD]
            USDJPY -> [USD, JPY]
            XAUUSD -> [USD] (gold, only second currency is forex)
        
        Args:
            symbol: Forex symbol
            
        Returns:
            List of currency codes
        """
        try:
            symbol = symbol.upper().strip()

            if symbol.startswith(self.USD_NEWS_SYMBOLS):
                return ["USD"]

            # Standard forex pair (6 characters)
            if len(symbol) == 6:
                curr1 = symbol[:3]
                curr2 = symbol[3:6]
                
                currencies = []
                if curr1 in self.FOREX_CURRENCIES:
                    currencies.append(curr1)
                if curr2 in self.FOREX_CURRENCIES:
                    currencies.append(curr2)
                
                return currencies
            
            # Non-standard (e.g., XAUUSD - gold)
            # Extract the forex currency part
            for curr in self.FOREX_CURRENCIES:
                if curr in symbol:
                    return [curr]
            
            return []
            
        except Exception:
            return []
    
    def get_upcoming_events(
        self,
        hours: int = 24,
        currency: Optional[str] = None,
        min_impact: str = "Low"
    ) -> List[Dict]:
        """
        Get upcoming events within specified time window
        
        Args:
            hours: Number of hours to look ahead
            currency: Filter by specific currency (e.g., "USD")
            min_impact: Minimum impact level ("Low", "Medium", "High")
            
        Returns:
            List of upcoming events sorted by time
        """
        try:
            now = datetime.now(timezone.utc)
            future_limit = now + timedelta(hours=hours)
            
            # Impact hierarchy
            impact_levels = {"Low": 0, "Medium": 1, "High": 2}
            min_level = impact_levels.get(min_impact, 0)
            
            # Filter events
            events = [
                e for e in self.events_cache
                if now <= e["time"] <= future_limit
                and impact_levels.get(e["impact"], 0) >= min_level
            ]
            
            # Filter by currency if specified
            if currency:
                currency = currency.upper()
                events = [e for e in events if e["currency"] == currency or e["currency"] == "All"]
            
            # Sort by time
            events.sort(key=lambda x: x["time"])
            
            return events
            
        except Exception as e:
            logger.error(f"Error getting upcoming events: {e}")
            return []
    
    def get_next_high_impact_event(self, symbol: str) -> Optional[Dict]:
        """
        Get the next high-impact event for a specific trading symbol
        
        Args:
            symbol: Trading symbol (e.g., "GBPUSD")
            
        Returns:
            Next high-impact event dict or None
        """
        try:
            currencies = self._extract_currencies(symbol)
            if not currencies:
                return None
            
            now = datetime.now(timezone.utc)
            
            # Find high-impact events for these currencies
            relevant_events = [
                e for e in self.events_cache
                if e["impact"] == "High"
                and (e["currency"] in currencies or e["currency"] == "All")
                and e["time"] > now
            ]
            
            if relevant_events:
                # Return the closest event
                relevant_events.sort(key=lambda x: x["time"])
                return relevant_events[0]
            
            return None
            
        except Exception as e:
            logger.error(f"Error getting next event: {e}")
            return None
    
    def get_stats(self) -> Dict:
        """
        Get calendar statistics
        
        Returns:
            Dict with calendar stats
        """
        try:
            now = datetime.now(timezone.utc)
            
            total = len(self.events_cache)
            high = len([e for e in self.events_cache if e["impact"] == "High"])
            medium = len([e for e in self.events_cache if e["impact"] == "Medium"])
            low = len([e for e in self.events_cache if e["impact"] == "Low"])
            
            return {
                "total_events": total,
                "high_impact": high,
                "medium_impact": medium,
                "low_impact": low,
                "last_update": self.last_update.isoformat() if self.last_update else None,
                "cache_age_minutes": (now - self.last_update).total_seconds() / 60 if self.last_update else None
            }
            
        except Exception as e:
            logger.error(f"Error getting stats: {e}")
            return {}


# Global instance
economic_calendar = EconomicCalendar()


async def get_economic_calendar():
    """Get the global economic calendar instance"""
    return economic_calendar
