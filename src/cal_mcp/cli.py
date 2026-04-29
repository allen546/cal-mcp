"""cal — CLI for CalDAV calendar events and reminders."""

from __future__ import annotations

import argparse
import json
import sys
from dataclasses import asdict

from cal_mcp.caldav_client import CalDAVClient, CalDAVConfig


def _load_client() -> CalDAVClient:
    return CalDAVClient(CalDAVConfig.from_env())


def cmd_add(args: argparse.Namespace, client: CalDAVClient) -> None:
    event = client.add_event(
        title=args.title,
        start=args.start,
        end=args.end,
        description=args.description or "",
        location=args.location or "",
        alarm=args.alarm,
        uid=args.uid,
    )
    print(f"Created event: {event.summary} ({event.dtstart}) [uid={event.uid}]")


def cmd_remind(args: argparse.Namespace, client: CalDAVClient) -> None:
    reminder = client.add_reminder(
        title=args.title,
        due=args.due,
        description=args.description or "",
        alarm=args.alarm or "0m",
        uid=args.uid,
    )
    print(f"Created reminder: {reminder.summary} (due {reminder.due}) [uid={reminder.uid}]")


def cmd_list(args: argparse.Namespace, client: CalDAVClient) -> None:
    days = args.days or 7
    fmt = getattr(args, "format", None)
    is_json = fmt == "json" or (fmt is None and not sys.stdout.isatty())

    events = client.list_events(days=days)
    reminders = client.list_reminders()

    if is_json:
        print(json.dumps(
            {"events": [asdict(e) for e in events],
             "reminders": [asdict(r) for r in reminders]},
            ensure_ascii=False, indent=2,
        ))
        return

    print(f"=== Events (next {days} days) ===")
    if events:
        for e in events:
            print(f"  {e.dtstart}  {e.summary}  [uid={e.uid}]")
    else:
        print("  (none)")

    print(f"\n=== Reminders ===")
    if reminders:
        for r in reminders:
            marker = "x" if r.status == "COMPLETED" else " "
            print(f"  [{marker}] {r.due}  {r.summary}  [uid={r.uid}]")
    else:
        print("  (none)")


def cmd_delete(args: argparse.Namespace, client: CalDAVClient) -> None:
    uid = args.uid
    if client.delete_event(uid):
        print(f"Deleted event: {uid}")
        return
    if client.delete_reminder(uid):
        print(f"Deleted reminder: {uid}")
        return
    print(f"Not found: {uid}", file=sys.stderr)
    sys.exit(1)


def main() -> None:
    parser = argparse.ArgumentParser(prog="cal", description="CalDAV CLI")
    sub = parser.add_subparsers(dest="command", required=True)

    # add
    p_add = sub.add_parser("add", help="Add calendar event")
    p_add.add_argument("--title", "-t", required=True)
    p_add.add_argument("--start", "-s", required=True)
    p_add.add_argument("--end", "-e")
    p_add.add_argument("--alarm", "-a", help="e.g. 30m, 1h, 0m")
    p_add.add_argument("--description", "-d")
    p_add.add_argument("--location", "-l")
    p_add.add_argument("--uid")

    # remind
    p_rem = sub.add_parser("remind", help="Add reminder")
    p_rem.add_argument("--title", "-t", required=True)
    p_rem.add_argument("--due", required=True)
    p_rem.add_argument("--alarm", "-a", help="e.g. 30m, 1h, 0m (default: 0m)")
    p_rem.add_argument("--description", "-d")
    p_rem.add_argument("--uid")

    # list
    p_list = sub.add_parser("list", help="List upcoming events and reminders")
    p_list.add_argument("--days", type=int, default=7)
    p_list.add_argument("--format", choices=["pretty", "json"])

    # delete
    p_del = sub.add_parser("delete", help="Delete event or reminder")
    p_del.add_argument("--uid", required=True)

    args = parser.parse_args()
    client = _load_client()

    if args.command == "add":
        cmd_add(args, client)
    elif args.command == "remind":
        cmd_remind(args, client)
    elif args.command == "list":
        cmd_list(args, client)
    elif args.command == "delete":
        cmd_delete(args, client)


if __name__ == "__main__":
    main()
