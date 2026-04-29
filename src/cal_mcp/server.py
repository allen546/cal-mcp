"""cal-mcp — MCP server exposing CalDAV events and reminders as tools."""

from __future__ import annotations

import json
from dataclasses import asdict

from mcp.server.fastmcp import FastMCP

from cal_mcp.caldav_client import CalDAVClient, CalDAVConfig

mcp = FastMCP(
    "cal-mcp",
    instructions="CalDAV calendar and reminders — events, todos, alarms",
)

_client: CalDAVClient | None = None


def _get_client() -> CalDAVClient:
    global _client
    if _client is None:
        _client = CalDAVClient(CalDAVConfig.from_env())
    return _client


# ── Event tools ─────────────────────────────────────────────────────────


@mcp.tool()
def list_events(days: int = 7) -> str:
    """List calendar events for the next N days.

    Args:
        days: Number of days to look ahead (default: 7)

    Returns:
        JSON array of events with uid, summary, dtstart, dtend, description, location.
    """
    events = _get_client().list_events(days=days)
    return json.dumps([asdict(e) for e in events], ensure_ascii=False, indent=2)


@mcp.tool()
def add_event(
    title: str,
    start: str,
    end: str | None = None,
    description: str = "",
    location: str = "",
    alarm: str | None = None,
) -> str:
    """Create a calendar event.

    Args:
        title: Event title/summary
        start: Start datetime — supports "2026-05-01 09:00", "tomorrow 09:00", "today 15:00"
        end: End datetime (default: 1 hour after start)
        description: Event description
        location: Event location
        alarm: Reminder before event — "30m", "1h", "1d", "0m" for at-time

    Returns:
        JSON object of the created event.
    """
    event = _get_client().add_event(
        title=title,
        start=start,
        end=end,
        description=description,
        location=location,
        alarm=alarm,
    )
    return json.dumps(asdict(event), ensure_ascii=False)


@mcp.tool()
def delete_event(uid: str) -> str:
    """Delete a calendar event by UID.

    Args:
        uid: The event's unique identifier

    Returns:
        Confirmation message.
    """
    ok = _get_client().delete_event(uid)
    if ok:
        return json.dumps({"status": "deleted", "uid": uid})
    return json.dumps({"status": "not_found", "uid": uid})


# ── Reminder tools ──────────────────────────────────────────────────────


@mcp.tool()
def list_reminders() -> str:
    """List all reminders (todos).

    Returns:
        JSON array of reminders with uid, summary, due, status, description.
    """
    reminders = _get_client().list_reminders()
    return json.dumps([asdict(r) for r in reminders], ensure_ascii=False, indent=2)


@mcp.tool()
def add_reminder(
    title: str,
    due: str,
    description: str = "",
    alarm: str | None = "0m",
) -> str:
    """Create a reminder (todo/VTODO).

    Args:
        title: Reminder title
        due: Due datetime — supports "2026-05-01 09:00", "tomorrow 09:00", "today 15:00"
        description: Reminder description
        alarm: Reminder alarm — "30m", "1h", "0m" for at-time (default: 0m)

    Returns:
        JSON object of the created reminder.
    """
    reminder = _get_client().add_reminder(
        title=title,
        due=due,
        description=description,
        alarm=alarm,
    )
    return json.dumps(asdict(reminder), ensure_ascii=False)


@mcp.tool()
def delete_reminder(uid: str) -> str:
    """Delete a reminder by UID.

    Args:
        uid: The reminder's unique identifier

    Returns:
        Confirmation message.
    """
    ok = _get_client().delete_reminder(uid)
    if ok:
        return json.dumps({"status": "deleted", "uid": uid})
    return json.dumps({"status": "not_found", "uid": uid})


def main() -> None:
    mcp.run(transport="stdio")


if __name__ == "__main__":
    main()
