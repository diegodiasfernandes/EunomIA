"""EV-04: sentido Google → EunomIA da sincronização.

Para cada reunião confirmada pela EunomIA, consulta o evento vinculado (ID do evento +
calendário + conta) e reflete o que foi feito diretamente no Google:

- alteração de título, horário ou local → atualiza o registro local (não destrutivo);
- exclusão/cancelamento no Google → o vínculo daquela conta é removido; sem nenhum
  vínculo restante, o registro local passa a "cancelado" e o histórico registra a origem.

Registros com uma decisão pendente na EunomIA não são tocados: a revisão do usuário vence.
O sentido EunomIA → Google continua nos endpoints de aprovação/cancelamento.
"""

import json
from datetime import date, datetime, time, timezone

from google.auth.exceptions import GoogleAuthError
from googleapiclient.discovery import build
from googleapiclient.errors import HttpError

from .db import connect
from .google_integration import USER_ID, _audit, google_account_entries, google_credentials
from .mail_scan import normalized, scan_timezone


def _remote_times(event: dict) -> tuple[str, str, bool]:
    start, end = event.get("start", {}), event.get("end", {})
    if "date" in start:
        tz = scan_timezone()
        return (datetime.combine(date.fromisoformat(start["date"]), time.min, tz).isoformat(),
                datetime.combine(date.fromisoformat(end["date"]), time.min, tz).isoformat(), True)
    return start.get("dateTime"), end.get("dateTime"), False


def _same_instant(left: str, right: str) -> bool:
    try:
        return datetime.fromisoformat(left.replace("Z", "+00:00")) == datetime.fromisoformat(right.replace("Z", "+00:00"))
    except (AttributeError, ValueError):
        return left == right


def reconcile_calendar() -> dict:
    accounts = [account["account_email"] for account in google_account_entries()]
    summary = {"checked": 0, "updated": 0, "cancelled": 0, "errors": 0}
    if not accounts:
        return summary
    now = datetime.now(timezone.utc)
    services: dict[str, object] = {}

    def service(email: str):
        if email not in services:
            credentials = google_credentials(email)
            services[email] = build("calendar", "v3", credentials=credentials) if credentials else None
        return services[email]

    with connect() as connection:
        rows = connection.execute(
            """SELECT * FROM events WHERE user_id=? AND status='confirmed' AND pending_action IS NULL
               AND provider_id IS NOT NULL""",
            (USER_ID,),
        ).fetchall()
        for row in rows:
            try:
                if datetime.fromisoformat(row["ends_at"]) <= now:
                    continue
            except ValueError:
                continue
            links = [dict(link) for link in connection.execute(
                "SELECT account_email, provider_id, calendar_id FROM event_calendar_links WHERE event_id=?",
                (row["id"],),
            ).fetchall()]
            if not links:
                links = [{"account_email": accounts[0], "provider_id": row["provider_id"],
                          "calendar_id": row["provider_calendar_id"] or "primary", "legacy": True}]
            summary["checked"] += 1
            alive, gone, remote_state = [], [], None
            for link in links:
                if link["account_email"].casefold() not in {email.casefold() for email in accounts}:
                    continue
                try:
                    calendar = service(link["account_email"])
                    if calendar is None:
                        raise GoogleAuthError("missing credentials")
                    remote = calendar.events().get(calendarId=link["calendar_id"], eventId=link["provider_id"]).execute()
                except HttpError as error:
                    if error.resp.status in {404, 410}:
                        gone.append(link)
                    else:
                        summary["errors"] += 1
                    continue
                except (GoogleAuthError, OSError):
                    summary["errors"] += 1
                    continue
                if remote.get("status") == "cancelled":
                    gone.append(link)
                    continue
                alive.append(link)
                remote_state = remote_state or remote

            for link in gone:
                if not link.get("legacy"):
                    connection.execute(
                        "DELETE FROM event_calendar_links WHERE event_id=? AND account_email=?",
                        (row["id"], link["account_email"]),
                    )

            if gone and not alive:
                connection.execute(
                    "UPDATE events SET status='cancelled', updated_at=? WHERE id=? AND status='confirmed' AND pending_action IS NULL",
                    (now.isoformat(), row["id"]),
                )
                _audit(connection, "meeting", row["id"], "deleted_in_google", "confirmed", "cancelled",
                       {"accounts": [link["account_email"] for link in gone]})
                summary["cancelled"] += 1
                continue
            if gone and alive:
                connection.execute(
                    "UPDATE events SET provider_id=?, provider_calendar_id=? WHERE id=?",
                    (alive[0]["provider_id"], alive[0]["calendar_id"], row["id"]),
                )

            if remote_state is None:
                continue
            starts_at, ends_at, all_day = _remote_times(remote_state)
            if not starts_at or not ends_at:
                continue
            title = remote_state.get("summary") or row["title"]
            location = remote_state.get("location", "") or ""
            changed = (
                normalized(title) != normalized(row["title"])
                or not _same_instant(starts_at, row["starts_at"])
                or not _same_instant(ends_at, row["ends_at"])
                or normalized(location) != normalized(row["location"])
                or bool(row["all_day"]) != all_day
            )
            attendees = [person.get("email", "").casefold() for person in remote_state.get("attendees", [])
                         if person.get("email") and not person.get("self")]
            if attendees and sorted(attendees) != sorted(json.loads(row["attendees_json"] or "[]")):
                connection.execute("UPDATE events SET attendees_json=? WHERE id=?", (json.dumps(sorted(attendees)), row["id"]))
            if not changed:
                continue
            previous = {"title": row["title"], "starts_at": row["starts_at"], "ends_at": row["ends_at"], "location": row["location"]}
            connection.execute(
                """UPDATE events SET title=?, starts_at=?, ends_at=?, location=?, all_day=?, updated_at=?
                   WHERE id=? AND status='confirmed' AND pending_action IS NULL""",
                (title, starts_at, ends_at, location, all_day, now.isoformat(), row["id"]),
            )
            _audit(connection, "meeting", row["id"], "updated_from_google", "confirmed", "confirmed",
                   {"before": previous, "after": {"title": title, "starts_at": starts_at, "ends_at": ends_at, "location": location}})
            summary["updated"] += 1
    return summary
