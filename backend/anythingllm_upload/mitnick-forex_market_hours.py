"""
Forex Market Hours Utility
Checks if the Forex market is open based on UTC time
"""
from datetime import datetime, timezone
from typing import Tuple


def is_forex_market_open(check_time: datetime = None) -> Tuple[bool, str]:
    """
    Check if the Forex market is open
    
    Forex Market Hours (UTC):
    - Opens: Sunday 22:00 UTC
    - Closes: Friday 22:00 UTC
    
    Args:
        check_time: datetime to check (defaults to now in UTC)
        
    Returns:
        Tuple[bool, str]: (is_open, reason)
    """
    if check_time is None:
        check_time = datetime.now(timezone.utc)
    elif check_time.tzinfo is None:
        # If naive datetime, assume it's UTC
        check_time = check_time.replace(tzinfo=timezone.utc)
    
    weekday = check_time.weekday()  # 0=Monday, 6=Sunday
    hour = check_time.hour
    
    # Friday after 22:00 UTC - Market CLOSED
    if weekday == 4 and hour >= 22:
        return False, "⏸️ Market closed - Friday after 22:00 UTC"
    
    # Saturday - Market CLOSED all day
    if weekday == 5:
        return False, "⏸️ Market closed - Saturday"
    
    # Sunday before 22:00 UTC - Market CLOSED
    if weekday == 6 and hour < 22:
        return False, "⏸️ Market closed - Sunday before 22:00 UTC"
    
    # Monday to Friday (before 22:00) - Market OPEN
    # Sunday after 22:00 - Market OPEN
    return True, "✅ Market is open"


def get_next_market_open(check_time: datetime = None) -> datetime:
    """
    Get the next time the Forex market will open
    
    Returns:
        datetime: Next market open time in UTC
    """
    if check_time is None:
        check_time = datetime.now(timezone.utc)
    elif check_time.tzinfo is None:
        check_time = check_time.replace(tzinfo=timezone.utc)
    
    weekday = check_time.weekday()
    hour = check_time.hour
    
    # If Friday after 22:00 or Saturday, next open is Sunday 22:00
    if (weekday == 4 and hour >= 22) or weekday == 5:
        # Calculate days until Sunday
        days_until_sunday = (6 - weekday) % 7
        if days_until_sunday == 0:
            days_until_sunday = 7
        next_open = check_time.replace(hour=22, minute=0, second=0, microsecond=0)
        next_open = next_open.replace(day=check_time.day + days_until_sunday)
        return next_open
    
    # If Sunday before 22:00, next open is today at 22:00
    if weekday == 6 and hour < 22:
        return check_time.replace(hour=22, minute=0, second=0, microsecond=0)
    
    # Market is open, return current time
    return check_time


def seconds_until_market_open(check_time: datetime = None) -> int:
    """
    Get seconds until the Forex market opens
    
    Returns:
        int: Seconds until market opens (0 if market is already open)
    """
    is_open, _ = is_forex_market_open(check_time)
    if is_open:
        return 0
    
    next_open = get_next_market_open(check_time)
    if check_time is None:
        check_time = datetime.now(timezone.utc)
    
    return int((next_open - check_time).total_seconds())


# For compatibility with existing code
BLOCKED_DAYS_WITH_HOURS = {
    # Friday: Block after 22:00 UTC
    4: lambda hour: hour >= 22,
    # Saturday: Block all day
    5: lambda hour: True,
    # Sunday: Block before 22:00 UTC
    6: lambda hour: hour < 22
}


if __name__ == "__main__":
    # Test the function
    from datetime import timedelta
    
    print("=== Forex Market Hours Test ===\n")
    
    # Test various times
    test_times = [
        datetime(2026, 1, 31, 12, 0, tzinfo=timezone.utc),   # Friday 12:00 UTC
        datetime(2026, 1, 31, 23, 0, tzinfo=timezone.utc),   # Friday 23:00 UTC
        datetime(2026, 2, 1, 12, 0, tzinfo=timezone.utc),    # Saturday 12:00 UTC
        datetime(2026, 2, 2, 12, 0, tzinfo=timezone.utc),    # Sunday 12:00 UTC
        datetime(2026, 2, 2, 23, 0, tzinfo=timezone.utc),    # Sunday 23:00 UTC
        datetime(2026, 2, 3, 12, 0, tzinfo=timezone.utc),    # Monday 12:00 UTC
    ]
    
    for test_time in test_times:
        is_open, reason = is_forex_market_open(test_time)
        day_name = test_time.strftime("%A")
        print(f"{day_name} {test_time.strftime('%H:%M UTC')}: {reason}")
        if not is_open:
            seconds = seconds_until_market_open(test_time)
            hours = seconds / 3600
            print(f"  → Opens in {hours:.1f} hours\n")
        else:
            print()
