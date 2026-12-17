"""Read-only Calendar projection. Never imports remote events into local approvals."""

from datetime import date, datetime, time, timedelta

from googleapiclient.discovery import build
from googleapiclient.errors import HttpError

from .db import connect
from .google_integration import google_account_entries, google_credentials
from .mail_scan import scan_timezone

CALENDAR_LIST_SCOPE = "https://www.googleapis.com/auth/calendar.calendarlist.readonly"


def __getattr__(name):
    # Mesmo fuso do restante do backend (USER_TIMEZONE), lido a cada consulta como em scan_timezone();
    # fixá-lo na importação fazia a agenda divergir do chat e da varredura quando o fuso mudava.
    if name == "TZ":
        return scan_timezone()
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


class AgendaAuthorizationError(ValueError):
    pass


def _commemorative_calendar(calendar: dict) -> bool:
    # Use Google's special calendar identifiers, not user-editable names.
    calendar_id = calendar["id"].casefold()
    return (
        calendar_id.endswith("#holiday@group.v.calendar.google.com")
        or calendar_id.endswith("@holiday.calendar.google.com")
        or calendar_id == "addressbook#contacts@group.v.calendar.google.com"
    )


def _pages(resource, **params):
    token = None
    while True:
        page = resource.list(**params, **({"pageToken": token} if token else {})).execute()
        yield from page.get("items", [])
        token = page.get("nextPageToken")
        if not token:
            break


def list_agenda(start_day: date | None = None) -> dict:
    TZ = scan_timezone()
    today = datetime.now(TZ).date()
    start_day = max(start_day or today, today)
    end_day = start_day + timedelta(days=90)
    accounts = google_account_entries()
    targets = [
        (account["account_email"], google_credentials(account["account_email"]))
        for account in accounts
    ] if accounts else [("", google_credentials())]
    if any(credentials is None for _, credentials in targets):
        raise AgendaAuthorizationError("Uma das contas Google conectadas precisa ser reconectada.")
    if not targets:
        raise AgendaAuthorizationError("Conecte sua conta Google para consultar a agenda.")
    with connect() as connection:
        local_rows = connection.execute(
                "SELECT id, provider_id, status, previous_status, source, source_ref, provider_calendar_id FROM events "
                "WHERE user_id = 'demo' AND provider_id IS NOT NULL"
            ).fetchall()
        local_records = {row["id"]: dict(row) for row in local_rows}
        links = {
            (dict(row).get("provider_calendar_id", "primary"), row["provider_id"]): dict(row)
            for row in local_rows
        }
        local_ids = {
            row["id"] for row in connection.execute(
                "SELECT id FROM events WHERE user_id='demo'"
            ).fetchall()
        }
        account_links = {
            (row["account_email"], row["calendar_id"], row["provider_id"]): dict(row)
            for row in connection.execute(
                "SELECT event_id, account_email, provider_id, calendar_id FROM event_calendar_links"
            ).fetchall()
            if dict(row).get("event_id") in local_ids
        }
    events = {}
    warnings = []
    lower = datetime.combine(start_day, time.min, TZ)
    upper = datetime.combine(end_day, time.min, TZ)
    for account_email, credentials in targets:
        if not credentials.has_scopes([CALENDAR_LIST_SCOPE]):
            raise AgendaAuthorizationError(
                f"Reconecte {account_email or 'sua conta Google'} para autorizar a leitura dos calendários."
            )
        service = build("calendar", "v3", credentials=credentials)
        for calendar in _pages(service.calendarList(), minAccessRole="reader", showDeleted=False):
            if _commemorative_calendar(calendar):
                continue
            calendar_id = calendar["id"]
            try:
                for event in _pages(
                    service.events(), calendarId=calendar_id,
                    timeMin=lower.isoformat(), timeMax=upper.isoformat(),
                    singleEvents=True, orderBy="startTime", showDeleted=False, maxResults=2500,
                ):
                    if event.get("eventType") == "birthday":
                        continue
                    if event.get("status", "confirmed") != "confirmed" or any(
                        person.get("self") and person.get("responseStatus") == "declined"
                        for person in event.get("attendees", [])
                    ):
                        continue
                    start = event.get("start", {})
                    end = event.get("end", {})
                    all_day = "date" in start
                    starts_at = start.get("date") if all_day else start.get("dateTime")
                    ends_at = end.get("date") if all_day else end.get("dateTime")
                    if not starts_at or not ends_at:
                        continue
                    start_dt = (datetime.combine(date.fromisoformat(starts_at), time.min, TZ)
                                if all_day else datetime.fromisoformat(starts_at))
                    end_dt = (datetime.combine(date.fromisoformat(ends_at), time.min, TZ)
                              if all_day else datetime.fromisoformat(ends_at))
                    if end_dt <= lower or start_dt >= upper:
                        continue
                    linked = account_links.get((account_email, calendar_id, event["id"]))
                    linked = linked or account_links.get((account_email, calendar_id, event.get("recurringEventId")))
                    linked = linked or links.get((calendar_id, event["id"])) or links.get((calendar_id, event.get("recurringEventId")))
                    if linked is None and calendar.get("primary"):
                        linked = links.get(("primary", event["id"])) or links.get(("primary", event.get("recurringEventId")))
                    if linked and (linked["status"] in {"cancelled", "rejected"} or
                                   (linked["status"] != "confirmed" and linked["previous_status"] != "confirmed")):
                        continue
                    local_record = local_records.get(linked.get("event_id") or linked.get("id")) if linked else None
                    key = f"{account_email}:{calendar_id}:{event['id']}" if account_email else f"{calendar_id}:{event['id']}"
                    events[key] = {
                        "id": key, "google_event_id": event["id"],
                        "local_id": (linked.get("event_id") if "event_id" in linked else linked.get("id")) if linked else None,
                        "origin": "eunomia" if linked and linked.get("source") != "calendar" else "google",
                        "has_origin": bool(local_record and local_record.get("source") == "email" and local_record.get("source_ref")),
                        "title": event.get("summary") or "Sem título",
                        "description": event.get("description", ""),
                        "starts_at": starts_at, "ends_at": ends_at, "all_day": all_day,
                        "duration_minutes": int((end_dt - start_dt).total_seconds() / 60),
                        "location": event.get("location", ""),
                        "calendar_id": calendar_id,
                        "calendar_name": calendar.get("summaryOverride") or calendar.get("summary", calendar_id),
                        "time_zone": calendar.get("timeZone", "America/Sao_Paulo"),
                        "url": event.get("htmlLink"),
                        "account_email": account_email,
                        "accounts": [account_email] if account_email else [],
                        "calendar_copies": [{
                            "account_email": account_email,
                            "calendar_id": calendar_id,
                            "google_event_id": event["id"],
                        }],
                        "ical_uid": event.get("iCalUID") or "",
                        "sort_at": start_dt.timestamp(),
                    }
            except HttpError as error:
                if error.resp.status not in {403, 404}:
                    raise
                warnings.append(f"Não foi possível consultar o calendário {calendar.get('summary', calendar_id)} ({account_email}).")
    # EV-01: o mesmo convite pode aparecer em duas contas conectadas (organizador e convidado,
    # ou eventos legados criados em todas as contas). Mostra uma vez e informa as contas.
    kept: list[dict] = []
    seen: dict[tuple, dict] = {}
    for event in sorted(events.values(), key=lambda item: (item["origin"] != "eunomia", item["id"])):
        keys = [("uid", event["ical_uid"], event["starts_at"])] if event["ical_uid"] else []
        if event["local_id"]:
            keys.append(("local", event["local_id"], event["starts_at"]))
        existing = next((seen[key] for key in keys if key in seen), None)
        if existing is not None:
            for email in event["accounts"]:
                if email not in existing["accounts"]:
                    existing["accounts"].append(email)
            existing["calendar_copies"].extend(event["calendar_copies"])
            existing["local_id"] = existing["local_id"] or event["local_id"]
            target = existing
        else:
            kept.append(event)
            target = event
        for key in keys:
            seen.setdefault(key, target)
    ordered = sorted(kept, key=lambda item: (item["sort_at"], item["id"]))
    for event in ordered:
        del event["sort_at"]
        del event["ical_uid"]
    return {"events": ordered, "from_date": start_day.isoformat(),
            "next_from": end_day.isoformat(), "warnings": warnings}


BLOCKING_EVENT_TYPES = {"outOfOffice", "focusTime"}


def classify_busy_event(event: dict, calendar: dict) -> tuple[str, str] | None:
    """Return (certainty, reason) when the event occupies the slot, or None when it does not.

    certainty is "confirmed" for the user's own busy time and "possible" when the event may
    not block the user (shared calendar, unanswered invite, all-day marked busy).
    """
    if event.get("status", "confirmed") != "confirmed":
        return None
    kind = event.get("eventType", "default")
    if kind in {"birthday", "workingLocation"}:
        return None
    me = next((person for person in event.get("attendees", []) if person.get("self")), None)
    if me and me.get("responseStatus") == "declined":
        return None
    if kind in BLOCKING_EVENT_TYPES:
        return "confirmed", "ausência" if kind == "outOfOffice" else "tempo de foco"
    if event.get("transparency") == "transparent":
        return None
    own = bool(calendar.get("primary")) or calendar.get("accessRole") == "owner"
    if "date" in event.get("start", {}):
        return "possible", "dia inteiro marcado como ocupado"
    if not own:
        return "possible", "calendário compartilhado"
    if me and me.get("responseStatus") in {"needsAction", "tentative"}:
        return "possible", "convite sem confirmação"
    return "confirmed", ""


def _event_bounds(event: dict) -> tuple[str, str]:
    start, end = event.get("start", {}), event.get("end", {})
    if "date" in start:
        TZ = scan_timezone()
        return (datetime.combine(date.fromisoformat(start["date"]), time.min, TZ).isoformat(),
                datetime.combine(date.fromisoformat(end["date"]), time.min, TZ).isoformat())
    return start.get("dateTime"), end.get("dateTime")


def busy_in_google(start: datetime, end: datetime) -> list[dict]:
    """Eventos do Google que ocupam o intervalo, em todas as contas conectadas.

    Sem conta conectada, ou com qualquer calendário inacessível, a consulta falha: quem chama
    deve tratar isso como disponibilidade não verificada, nunca como horário livre.
    """
    accounts = google_account_entries()
    if not accounts:
        raise AgendaAuthorizationError("Nenhuma conta Google conectada para verificar a agenda.")
    found = []
    for account in accounts:
        credentials = google_credentials(account["account_email"])
        if credentials is None or not credentials.has_scopes([CALENDAR_LIST_SCOPE]):
            raise AgendaAuthorizationError("Reconecte o Google para verificar conflitos na agenda.")
        service = build("calendar", "v3", credentials=credentials)
        for calendar in _pages(service.calendarList(), minAccessRole="reader", showDeleted=False):
            if _commemorative_calendar(calendar):
                continue
            for event in _pages(service.events(), calendarId=calendar["id"], timeMin=start.isoformat(),
                                timeMax=end.isoformat(), singleEvents=True, showDeleted=False, maxResults=250):
                verdict = classify_busy_event(event, calendar)
                if verdict is None:
                    continue
                starts_at, ends_at = _event_bounds(event)
                if not starts_at or not ends_at:
                    continue
                found.append({"title": event.get("summary") or "Sem título",
                              "starts_at": starts_at, "ends_at": ends_at,
                              "all_day": "date" in event.get("start", {}),
                              "certainty": verdict[0], "reason": verdict[1],
                              "account_email": account["account_email"], "provider_id": event.get("id"),
                              "recurring_id": event.get("recurringEventId") or ""})
    return found
