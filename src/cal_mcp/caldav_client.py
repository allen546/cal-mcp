"""Lightweight CalDAV client — raw HTTP, no heavy dependencies."""

from __future__ import annotations

import base64
import json
import os
import re
import ssl
import urllib.error
import urllib.request
import uuid
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Optional


@dataclass
class CalDAVConfig:
    server: str
    user: str
    password: str
    calendar: str = "allen/calendar.ics"
    reminders: str = "allen/reminders"
    verify_ssl: bool = True

    @classmethod
    def from_env(cls) -> CalDAVConfig:
        """Load config from env vars, falling back to CAL_CONFIG JSON file."""
        config_path = os.environ.get("CAL_CONFIG")
        if config_path and os.path.isfile(config_path):
            return cls.from_json(config_path)

        return cls(
            server=os.environ.get("CALDAV_URL", ""),
            user=os.environ.get("CALDAV_USER", ""),
            password=os.environ.get("CALDAV_PASSWORD", ""),
            calendar=os.environ.get("CALDAV_CALENDAR", "allen/calendar.ics"),
            reminders=os.environ.get("CALDAV_REMINDERS", "allen/reminders"),
            verify_ssl=os.environ.get("CALDAV_VERIFY_SSL", "true").lower()
            not in ("false", "0", "no"),
        )

    @classmethod
    def from_json(cls, path: str) -> CalDAVConfig:
        with open(path, encoding="utf-8") as f:
            d = json.load(f)
        return cls(
            server=d["server"],
            user=d["user"],
            password=d["password"],
            calendar=d.get("calendar", "allen/calendar.ics"),
            reminders=d.get("reminders", "allen/reminders"),
            verify_ssl=d.get("verify_ssl", True),
        )


@dataclass
class CalEvent:
    uid: str
    summary: str
    dtstart: str
    dtend: str = ""
    description: str = ""
    location: str = ""


@dataclass
class CalReminder:
    uid: str
    summary: str
    due: str
    status: str = "NEEDS-ACTION"
    description: str = ""


class CalDAVClient:
    def __init__(self, config: CalDAVConfig) -> None:
        self.config = config
        self._ssl_ctx = ssl.create_default_context()
        if not config.verify_ssl:
            self._ssl_ctx.check_hostname = False
            self._ssl_ctx.verify_mode = ssl.CERT_NONE

    # ── HTTP ────────────────────────────────────────────────────────────

    def _auth_header(self) -> str:
        cred = base64.b64encode(
            f"{self.config.user}:{self.config.password}".encode()
        ).decode()
        return f"Basic {cred}"

    def _request(
        self,
        method: str,
        url: str,
        body: Optional[str] = None,
        headers: Optional[dict[str, str]] = None,
    ) -> tuple[int, str]:
        hdrs: dict[str, str] = {"Authorization": self._auth_header()}
        if headers:
            hdrs.update(headers)
        data = body.encode("utf-8") if body else None
        req = urllib.request.Request(url, data=data, headers=hdrs, method=method)
        try:
            resp = urllib.request.urlopen(req, context=self._ssl_ctx, timeout=30)
            return resp.status, resp.read().decode("utf-8", errors="replace")
        except urllib.error.HTTPError as e:
            return e.code, e.read().decode("utf-8", errors="replace")

    # ── URL helpers ─────────────────────────────────────────────────────

    def _calendar_url(self) -> str:
        return f"{self.config.server}/{self.config.calendar}"

    def _reminders_url(self) -> str:
        return f"{self.config.server}/{self.config.reminders}"

    # ── Datetime parsing ────────────────────────────────────────────────

    @staticmethod
    def parse_datetime(dt_str: str) -> str:
        """Parse flexible datetime string into YYYYMMDDTHHMMSS."""
        for fmt in (
            "%Y-%m-%d %H:%M",
            "%Y-%m-%d %H:%M:%S",
            "%Y-%m-%dT%H:%M",
            "%Y-%m-%dT%H:%M:%S",
            "%Y/%m/%d %H:%M",
        ):
            try:
                return datetime.strptime(dt_str, fmt).strftime("%Y%m%dT%H%M%S")
            except ValueError:
                continue

        # Without year
        year = str(datetime.now().year)
        for fmt, prefix in (
            ("%Y-%m-%d %H:%M", year + "-"),
            ("%Y/%m/%d %H:%M", year + "/"),
        ):
            try:
                return datetime.strptime(prefix + dt_str, fmt).strftime(
                    "%Y%m%dT%H%M%S"
                )
            except ValueError:
                continue

        # Relative: "tomorrow 9:00", "today 15:00"
        parts = dt_str.lower().split()
        if parts[0] in ("tomorrow", "today"):
            day = datetime.now()
            if parts[0] == "tomorrow":
                day += timedelta(days=1)
            time_str = parts[1] if len(parts) > 1 else "09:00"
            h, m = time_str.split(":")
            return day.replace(
                hour=int(h), minute=int(m), second=0
            ).strftime("%Y%m%dT%H%M%S")

        raise ValueError(f"Cannot parse datetime: {dt_str!r}")

    @staticmethod
    def _build_alarm(alarm_str: Optional[str]) -> str:
        if not alarm_str:
            return ""
        alarm_str = alarm_str.strip().lower()
        if alarm_str.endswith("m"):
            minutes = int(alarm_str[:-1])
        elif alarm_str.endswith("h"):
            minutes = int(alarm_str[:-1]) * 60
        elif alarm_str.endswith("d"):
            minutes = int(alarm_str[:-1]) * 1440
        else:
            minutes = int(alarm_str)

        trigger = "TRIGGER:PT0S" if minutes == 0 else f"TRIGGER:-PT{minutes}M"
        return (
            "BEGIN:VALARM\r\n"
            f"{trigger}\r\n"
            "ACTION:DISPLAY\r\n"
            "DESCRIPTION:Reminder\r\n"
            "END:VALARM\r\n"
        )

    # ── Events ──────────────────────────────────────────────────────────

    def list_events(self, days: int = 7) -> list[CalEvent]:
        """List events in the next `days` days."""
        now = datetime.now()
        start = now.strftime("%Y%m%dT000000Z")
        end = (now + timedelta(days=days)).strftime("%Y%m%dT235959Z")

        body = (
            '<?xml version="1.0" encoding="utf-8"?>'
            '<C:calendar-query xmlns:D="DAV:" xmlns:C="urn:ietf:params:xml:ns:caldav">'
            "<D:prop><D:getetag/><C:calendar-data/></D:prop>"
            "<C:filter><C:comp-filter name=\"VCALENDAR\">"
            "<C:comp-filter name=\"VEVENT\">"
            f'<C:time-range start="{start}" end="{end}"/>'
            "</C:comp-filter></C:comp-filter></C:filter>"
            "</C:calendar-query>"
        )

        status, xml_body = self._request(
            "REPORT",
            f"{self._calendar_url()}/",
            body=body,
            headers={"Content-Type": "application/xml", "Depth": "1"},
        )
        if status != 207:
            return []

        return self._parse_events(xml_body)

    def add_event(
        self,
        title: str,
        start: str,
        end: Optional[str] = None,
        description: str = "",
        location: str = "",
        alarm: Optional[str] = None,
        uid: Optional[str] = None,
    ) -> CalEvent:
        """Create a VEVENT. Returns the created event."""
        uid = uid or str(uuid.uuid4())
        dtstart = self.parse_datetime(start)

        if end:
            dtend = self.parse_datetime(end)
        else:
            start_dt = datetime.strptime(dtstart, "%Y%m%dT%H%M%S")
            dtend = (start_dt + timedelta(hours=1)).strftime("%Y%m%dT%H%M%S")

        alarm_block = self._build_alarm(alarm)
        desc_line = f"DESCRIPTION:{description}\r\n" if description else ""
        loc_line = f"LOCATION:{location}\r\n" if location else ""

        ics = (
            "BEGIN:VCALENDAR\r\n"
            "VERSION:2.0\r\n"
            "PRODID:-//cal-mcp//EN\r\n"
            "BEGIN:VEVENT\r\n"
            f"UID:{uid}\r\n"
            f"DTSTAMP:{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')}\r\n"
            f"DTSTART:{dtstart}\r\n"
            f"DTEND:{dtend}\r\n"
            f"SUMMARY:{title}\r\n"
            f"{desc_line}"
            f"{loc_line}"
            f"{alarm_block}"
            "END:VEVENT\r\n"
            "END:VCALENDAR\r\n"
        )

        url = f"{self._calendar_url()}/{uid}.ics"
        status, resp_body = self._request(
            "PUT", url, body=ics, headers={"Content-Type": "text/calendar"}
        )
        if status not in (201, 204):
            raise RuntimeError(f"CalDAV PUT failed ({status}): {resp_body}")

        return CalEvent(
            uid=uid,
            summary=title,
            dtstart=dtstart,
            dtend=dtend,
            description=description,
            location=location,
        )

    def delete_event(self, uid: str) -> bool:
        """Delete a VEVENT by UID. Returns True if found and deleted."""
        url = f"{self._calendar_url()}/{uid}.ics"
        status, _ = self._request("DELETE", url)
        return status in (200, 204)

    # ── Reminders (VTODO) ───────────────────────────────────────────────

    def list_reminders(self) -> list[CalReminder]:
        """List all reminders (VTODOs)."""
        body = (
            '<?xml version="1.0" encoding="utf-8"?>'
            '<C:calendar-query xmlns:D="DAV:" xmlns:C="urn:ietf:params:xml:ns:caldav">'
            "<D:prop><D:getetag/><C:calendar-data/></D:prop>"
            "<C:filter><C:comp-filter name=\"VCALENDAR\">"
            '<C:comp-filter name="VTODO"/>'
            "</C:comp-filter></C:filter>"
            "</C:calendar-query>"
        )

        status, xml_body = self._request(
            "REPORT",
            f"{self._reminders_url()}/",
            body=body,
            headers={"Content-Type": "application/xml", "Depth": "1"},
        )
        if status != 207:
            return []

        return self._parse_reminders(xml_body)

    def add_reminder(
        self,
        title: str,
        due: str,
        description: str = "",
        alarm: Optional[str] = "0m",
        uid: Optional[str] = None,
    ) -> CalReminder:
        """Create a VTODO. Returns the created reminder."""
        uid = uid or str(uuid.uuid4())
        due_dt = self.parse_datetime(due)
        alarm_block = self._build_alarm(alarm)
        desc_line = f"DESCRIPTION:{description}\r\n" if description else ""

        ics = (
            "BEGIN:VCALENDAR\r\n"
            "VERSION:2.0\r\n"
            "PRODID:-//cal-mcp//EN\r\n"
            "BEGIN:VTODO\r\n"
            f"UID:{uid}\r\n"
            f"DTSTAMP:{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')}\r\n"
            f"DUE:{due_dt}\r\n"
            f"SUMMARY:{title}\r\n"
            f"{desc_line}"
            "STATUS:NEEDS-ACTION\r\n"
            f"{alarm_block}"
            "END:VTODO\r\n"
            "END:VCALENDAR\r\n"
        )

        url = f"{self._reminders_url()}/{uid}.ics"
        status, resp_body = self._request(
            "PUT", url, body=ics, headers={"Content-Type": "text/calendar"}
        )
        if status not in (201, 204):
            raise RuntimeError(f"CalDAV PUT failed ({status}): {resp_body}")

        return CalReminder(
            uid=uid, summary=title, due=due_dt, description=description
        )

    def delete_reminder(self, uid: str) -> bool:
        """Delete a VTODO by UID. Returns True if found and deleted."""
        url = f"{self._reminders_url()}/{uid}.ics"
        status, _ = self._request("DELETE", url)
        return status in (200, 204)

    # ── Parsing helpers ─────────────────────────────────────────────────

    @staticmethod
    def _ics_field(ics_text: str, field: str, comp: str = "VEVENT|VTODO") -> str:
        comp_match = re.search(
            rf"BEGIN:(?:{comp})(.*?)END:(?:{comp})", ics_text, re.DOTALL
        )
        search_text = comp_match.group(1) if comp_match else ics_text
        for line in search_text.replace("\r\n", "\n").split("\n"):
            if line.startswith(field + ":"):
                return line[len(field) + 1 :]
            if line.startswith(field + ";"):
                return line.split(":", 1)[-1] if ":" in line else line
        return ""

    def _parse_events(self, xml_body: str) -> list[CalEvent]:
        ns = {"D": "DAV:", "C": "urn:ietf:params:xml:ns:caldav"}
        try:
            root = ET.fromstring(xml_body)
        except ET.ParseError:
            return []

        events: list[CalEvent] = []
        for response in root.findall("D:response", ns):
            caldata_el = response.find(".//C:calendar-data", ns)
            if caldata_el is None or caldata_el.text is None:
                continue
            ics = caldata_el.text
            events.append(
                CalEvent(
                    uid=self._ics_field(ics, "UID"),
                    summary=self._ics_field(ics, "SUMMARY"),
                    dtstart=self._ics_field(ics, "DTSTART"),
                    dtend=self._ics_field(ics, "DTEND"),
                    description=self._ics_field(ics, "DESCRIPTION"),
                    location=self._ics_field(ics, "LOCATION"),
                )
            )
        return events

    def _parse_reminders(self, xml_body: str) -> list[CalReminder]:
        ns = {"D": "DAV:", "C": "urn:ietf:params:xml:ns:caldav"}
        try:
            root = ET.fromstring(xml_body)
        except ET.ParseError:
            return []

        reminders: list[CalReminder] = []
        for response in root.findall("D:response", ns):
            caldata_el = response.find(".//C:calendar-data", ns)
            if caldata_el is None or caldata_el.text is None:
                continue
            ics = caldata_el.text
            reminders.append(
                CalReminder(
                    uid=self._ics_field(ics, "UID", comp="VTODO"),
                    summary=self._ics_field(ics, "SUMMARY", comp="VTODO"),
                    due=self._ics_field(ics, "DUE", comp="VTODO"),
                    status=self._ics_field(ics, "STATUS", comp="VTODO"),
                    description=self._ics_field(ics, "DESCRIPTION", comp="VTODO"),
                )
            )
        return reminders
