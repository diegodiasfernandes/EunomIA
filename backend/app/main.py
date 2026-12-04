import json
import os
from datetime import date, datetime, timedelta
from typing import Literal
from uuid import UUID, uuid4
from zoneinfo import ZoneInfo

from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import RedirectResponse
from google.auth.exceptions import GoogleAuthError
from googleapiclient.errors import HttpError
from pydantic import BaseModel, Field

from .account_session import account_operation, expected_connection
from .mail_scan import scan_timezone
from .google_accounts import AccountChangedError, disconnect_google
from .calendar_agenda import AgendaAuthorizationError, list_agenda
from .assistant import GeminiUnavailableError, generate_natural_response
from .db import connect, initialize_database
from .features.conflict_management import identify_conflicts
from .features.intent_detection import detect_intent
from .google_integration import (
    GoogleReauthorizationRequired,
    begin_oauth,
    create_calendar_event,
    create_google_task,
    delete_calendar_event,
    finish_oauth,
    integration_status,
    google_account_entries,
    sync_google,
    update_calendar_event,
)
from .models import MeetingRecord, TaskDeadlineRecord

app = FastAPI(
    title="EunomIA Assistant API",
    description="API de chat, agenda local e integração com Gmail e Google Calendar.",
    version="0.1.0",
)
frontend_origin = os.getenv("FRONTEND_ORIGIN", "http://localhost:5173").rstrip("/")
allowed_origins = [frontend_origin]
if frontend_origin in {"http://localhost:5173", "http://127.0.0.1:5173"}:
    allowed_origins = ["http://localhost:5173", "http://127.0.0.1:5173"]
app.add_middleware(
    CORSMiddleware,
    allow_origins=allowed_origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


class GoogleSyncRequest(BaseModel):
    email_since: date = Field(default_factory=lambda: datetime.now(scan_timezone()).date() - timedelta(days=30))
    email_until: date = Field(default_factory=lambda: datetime.now(scan_timezone()).date())


class ChatRequest(BaseModel):
    message: str = Field(min_length=1)
    history: list[str] = Field(default_factory=list, max_length=10)


class EventConfirmationRequest(BaseModel):
    id: UUID
    title: str = Field(min_length=1)
    description: str = ""
    starts_at: datetime
    ends_at: datetime
    location: str = ""


class EventReviewRequest(BaseModel):
    status: Literal["pending", "rejected", "confirmed", "cancelled"] | None = None
    title: str | None = None
    description: str | None = None
    starts_at: datetime | None = None
    ends_at: datetime | None = None
    location: str | None = None


class TaskReviewRequest(BaseModel):
    status: Literal["pending", "rejected", "done", "confirmed", "cancelled"] | None = None
    title: str | None = None
    description: str | None = None
    responsible: str | None = None
    due_at: datetime | None = None
    deadline_reference: str | None = None


class TaskConfirmationRequest(BaseModel):
    id: UUID
    title: str = Field(min_length=1)
    description: str = ""
    responsible: str | None = None
    due_at: datetime | None = None
    deadline_reference: str | None = None


def _description_with_sender(description: str, sender: str) -> str:
    description = description.strip()
    if not sender:
        return description
    sender_line = f"Remetente(s): {sender}"
    if sender_line in description:
        return description
    return f"{sender_line}\n\n{description}" if description else sender_line


def _task_response(row) -> dict:
    result = dict(row)
    payload = json.loads(result.pop("pending_payload") or "{}")
    if result.get("pending_action") == "update":
        result.update(payload)
    result["inferred_fields"] = json.loads(result.get("inferred_fields") or "[]")
    return result


def _audit_decision(connection, record_type: str, record_id: str, action: str,
                    previous_status: str | None, new_status: str | None) -> None:
    connection.execute(
        """INSERT INTO decision_history(
               user_id, record_type, record_id, action, previous_status,
               new_status, details_json, created_at
           ) VALUES ('demo', ?, ?, ?, ?, ?, '{}', ?)""",
        (record_type, record_id, action, previous_status, new_status,
         datetime.now(ZoneInfo("America/Fortaleza")).isoformat()),
    )


@app.on_event("startup")
def startup():
    initialize_database()


@app.get("/api/dashboard")
@account_operation
def dashboard():
    with connect() as connection:
        tasks = connection.execute(
            """
            SELECT id, title, description, responsible, due_at,
                   deadline_reference, inferred_fields, sender, inbox_email, status, source,
                   pending_action, pending_payload, previous_status
            FROM tasks
            WHERE user_id = 'demo' AND status IN ('pending', 'detected')
            ORDER BY due_at
            """
        ).fetchall()

    return {
        "tasks": [
            _task_response(task)
            for task in tasks
        ],
        "google": integration_status(),
    }


@app.get("/api/tasks/history")
@account_operation
def task_history():
    with connect() as connection:
        rows = connection.execute(
            """
            SELECT id, title, description, responsible, due_at,
                   deadline_reference, inferred_fields, sender, inbox_email, status, source,
                   provider_id
            FROM tasks
            WHERE user_id = 'demo'
              AND status NOT IN ('pending', 'detected')
              AND (status != 'confirmed' OR provider_id IS NOT NULL)
            ORDER BY due_at
            """
        ).fetchall()

    return {
        "tasks": [
            {
                **{
                    key: value
                    for key, value in dict(row).items()
                    if key != "provider_id"
                },
                "google_tasks_synced": bool(row["provider_id"]),
                "inferred_fields": json.loads(row["inferred_fields"] or "[]"),
            }
            for row in rows
        ]
    }


@app.get("/api/events")
@account_operation
def events():
    with connect() as connection:
        rows = connection.execute(
            """
            SELECT id, title, description, starts_at, ends_at, location,
                   sender, status, source, provider_id, inferred_fields,
                   inbox_email,
                   pending_action, pending_payload, previous_status, all_day,
                   participants_json, duplicate_candidates_json, review_only
            FROM events
            WHERE user_id = 'demo'
            ORDER BY starts_at
            """
        ).fetchall()

    meetings = [
        MeetingRecord(
            id=row["id"],
            title=(json.loads(row["pending_payload"])["title"] if row["pending_action"] == "update" else row["title"]),
            description=(json.loads(row["pending_payload"])["description"] if row["pending_action"] == "update" else row["description"]),
            starts_at=(json.loads(row["pending_payload"])["starts_at"] if row["pending_action"] == "update" else row["starts_at"]),
            ends_at=(json.loads(row["pending_payload"])["ends_at"] if row["pending_action"] == "update" else row["ends_at"]),
            location=((json.loads(row["pending_payload"])["location"] if row["pending_action"] == "update" else row["location"]) or None),
            sender=row["sender"] or "",
            inbox_email=row["inbox_email"] or "",
            status=row["status"],
            source=row["source"],
            pending_action=row["pending_action"],
            previous_status=row["previous_status"],
            calendar_synced=bool(row["provider_id"]),
            all_day=bool(json.loads(row["pending_payload"]).get("all_day", row["all_day"]) if row["pending_action"] == "update" else row["all_day"]),
            participants=json.loads((json.loads(row["pending_payload"]).get("participants_json", row["participants_json"]) if row["pending_action"] == "update" else row["participants_json"]) or "[]"),
            possible_duplicate=bool(json.loads((json.loads(row["pending_payload"]).get("duplicate_candidates_json", row["duplicate_candidates_json"]) if row["pending_action"] == "update" else row["duplicate_candidates_json"]) or "[]")),
            duplicate_candidates=json.loads((json.loads(row["pending_payload"]).get("duplicate_candidates_json", row["duplicate_candidates_json"]) if row["pending_action"] == "update" else row["duplicate_candidates_json"]) or "[]"),
            review_only=bool(json.loads(row["pending_payload"]).get("review_only", row["review_only"]) if row["pending_action"] == "update" else row["review_only"]),
            inferred_fields=json.loads(row["inferred_fields"] or "[]"),
        )
        for row in rows
    ]
    return {"events": identify_conflicts(meetings)}


@app.patch("/api/events/{event_id}")
@account_operation
def review_event(event_id: UUID, request: EventReviewRequest):
    editable_fields = {
        "title",
        "description",
        "starts_at",
        "ends_at",
        "location",
    }
    supplied_fields = request.model_fields_set
    if not supplied_fields:
        raise HTTPException(status_code=422, detail="Informe as alterações do compromisso.")

    with connect() as connection:
        staged = connection.execute(
            """SELECT * FROM events WHERE id = ? AND user_id = 'demo'""",
            (str(event_id),),
        ).fetchone()
        if staged is not None and staged["pending_action"]:
            if supplied_fields != {"status"} or request.status not in {"confirmed", "cancelled", "rejected"}:
                raise HTTPException(status_code=422, detail="Confirme ou descarte a alteração pendente.")
            previous = staged["previous_status"] or "confirmed"
            if request.status == "rejected":
                connection.execute(
                    """UPDATE events SET status=?, pending_action=NULL,
                       pending_payload=NULL, previous_status=NULL WHERE id=?""",
                    (previous, str(event_id)),
                )
                _audit_decision(connection, "meeting", str(event_id), "proposal_rejected", "pending", previous)
                return {"id": str(event_id), "status": previous}
            if staged["pending_action"] == "cancel":
                if request.status != "cancelled":
                    raise HTTPException(status_code=422, detail="Confirme o cancelamento explicitamente.")
                try:
                    links = connection.execute(
                        "SELECT account_email, provider_id, calendar_id FROM event_calendar_links WHERE event_id=?",
                        (str(event_id),),
                    ).fetchall()
                    if links:
                        for link in links:
                            delete_calendar_event(
                                link["provider_id"], link["calendar_id"],
                                account_email=link["account_email"],
                            )
                    else:
                        delete_calendar_event(staged["provider_id"], **({"calendar_id": staged["provider_calendar_id"]} if staged["provider_calendar_id"] != "primary" else {}))
                except (HttpError, GoogleAuthError, OSError) as error:
                    raise HTTPException(status_code=502, detail=f"Não foi possível cancelar no Google Calendar: {error}") from error
                connection.execute(
                    """UPDATE events SET status='cancelled', pending_action=NULL,
                       pending_payload=NULL, previous_status=NULL, updated_at=? WHERE id=?""",
                    (datetime.now(ZoneInfo("America/Fortaleza")).isoformat(), str(event_id)),
                )
                _audit_decision(connection, "meeting", str(event_id), "cancellation_confirmed", previous, "cancelled")
                return {"id": str(event_id), "status": "cancelled", "calendar_synced": bool(staged["provider_id"])}
            payload = json.loads(staged["pending_payload"])
            try:
                links = connection.execute(
                    "SELECT account_email, provider_id, calendar_id FROM event_calendar_links WHERE event_id=?",
                    (str(event_id),),
                ).fetchall()
                targets = links or [None]
                for link in targets:
                    update_calendar_event(
                        link["provider_id"] if link else staged["provider_id"],
                        title=payload["title"], description=payload["description"],
                        starts_at=datetime.fromisoformat(payload["starts_at"]),
                        ends_at=datetime.fromisoformat(payload["ends_at"]), location=payload["location"],
                        all_day=bool(payload.get("all_day", staged["all_day"])),
                        calendar_id=link["calendar_id"] if link else staged["provider_calendar_id"],
                        **({"account_email": link["account_email"]} if link else {}),
                    )
            except (HttpError, GoogleAuthError, OSError) as error:
                raise HTTPException(status_code=502, detail=f"Não foi possível atualizar o Google Calendar: {error}") from error
            connection.execute(
                """UPDATE events SET title=?, description=?, starts_at=?, ends_at=?,
                   location=?, sender=?, preparation=?, inferred_fields=?, status=?,
                   pending_action=NULL, pending_payload=NULL, previous_status=NULL, updated_at=?
                   WHERE id=?""",
                (payload["title"], payload["description"], payload["starts_at"], payload["ends_at"],
                 payload["location"], payload["sender"], payload["preparation"], payload["inferred_fields"],
                 previous, datetime.now(ZoneInfo("America/Fortaleza")).isoformat(), str(event_id)),
            )
            connection.execute("UPDATE events SET all_day=? WHERE id=?", (bool(payload.get("all_day", staged["all_day"])), str(event_id)))
            if "participants_json" in payload:
                connection.execute("UPDATE events SET participants_json=? WHERE id=?", (payload["participants_json"], str(event_id)))
            connection.execute("UPDATE events SET duplicate_candidates_json='[]',review_only=0 WHERE id=?", (str(event_id),))
            _audit_decision(connection, "meeting", str(event_id), "change_confirmed", "pending", previous)
            return {"id": str(event_id), "status": previous, "calendar_synced": bool(staged["provider_id"])}

        if supplied_fields & editable_fields:
            if request.status is not None:
                raise HTTPException(
                    status_code=422,
                    detail="Edite ou revise o compromisso em ações separadas.",
                )
            current = connection.execute(
                """
                SELECT title, description, starts_at, ends_at, location, sender, status
                FROM events
                WHERE id = ? AND user_id = 'demo'
                  AND status IN ('detected', 'pending')
                """,
                (str(event_id),),
            ).fetchone()
            if current is None:
                raise HTTPException(
                    status_code=409,
                    detail="Só é possível editar compromissos que ainda estão em aberto ou aguardam revisão.",
                )

            values = {
                "title": current["title"],
                "description": current["description"],
                "starts_at": datetime.fromisoformat(current["starts_at"]),
                "ends_at": datetime.fromisoformat(current["ends_at"]),
                "location": current["location"],
            }
            for field in editable_fields & supplied_fields:
                value = getattr(request, field)
                if field == "title":
                    value = value.strip()
                    if not value:
                        raise HTTPException(
                            status_code=422,
                            detail="O título não pode ser vazio.",
                        )
                if field in {"description", "location"} and value is None:
                    value = ""
                if field in {"starts_at", "ends_at"}:
                    if value is None or value.utcoffset() is None:
                        raise HTTPException(
                            status_code=422,
                            detail="Data e horário precisam incluir fuso horário.",
                        )
                values[field] = value

            if values["ends_at"] <= values["starts_at"]:
                raise HTTPException(
                    status_code=422,
                    detail="O término deve ser posterior ao início.",
                )
            connection.execute(
                """
                UPDATE events
                SET title = ?, description = ?, starts_at = ?, ends_at = ?,
                    location = ?, inferred_fields = '[]', updated_at = ?
                WHERE id = ? AND user_id = 'demo'
                """,
                (
                    values["title"],
                    _description_with_sender(values["description"], current["sender"]),
                    values["starts_at"].isoformat(),
                    values["ends_at"].isoformat(),
                    values["location"],
                    datetime.now(ZoneInfo("America/Fortaleza")).isoformat(),
                    str(event_id),
                ),
            )
            return {"id": str(event_id), "status": current["status"]}

        if request.status is None:
            raise HTTPException(status_code=422, detail="Informe o novo status.")
        if request.status == "cancelled":
            event = connection.execute(
                """SELECT provider_id, provider_calendar_id, status FROM events
                   WHERE id = ? AND user_id = 'demo' AND status = 'confirmed'""",
                (str(event_id),),
            ).fetchone()
            if event is not None:
                if event["provider_id"]:
                    try:
                        links = connection.execute(
                            "SELECT account_email, provider_id, calendar_id FROM event_calendar_links WHERE event_id=?",
                            (str(event_id),),
                        ).fetchall()
                        if links:
                            for link in links:
                                delete_calendar_event(
                                    link["provider_id"], link["calendar_id"],
                                    account_email=link["account_email"],
                                )
                        else:
                            delete_calendar_event(
                                event["provider_id"],
                                **({"calendar_id": event["provider_calendar_id"]}
                                   if event["provider_calendar_id"] != "primary" else {}),
                            )
                    except (HttpError, GoogleAuthError, OSError, RuntimeError) as error:
                        raise HTTPException(
                            status_code=502,
                            detail=f"Não foi possível cancelar no Google Calendar: {error}",
                        ) from error
                connection.execute(
                    """UPDATE events SET status='cancelled', updated_at=?
                       WHERE id=? AND user_id='demo' AND status='confirmed'""",
                    (datetime.now(ZoneInfo("America/Fortaleza")).isoformat(), str(event_id)),
                )
                _audit_decision(connection, "meeting", str(event_id), "cancelled", "confirmed", "cancelled")
                return {"id": str(event_id), "status": "cancelled", "calendar_synced": bool(event["provider_id"])}
        if request.status == "confirmed":
            event = connection.execute(
                """
                SELECT id, title, description, starts_at, ends_at, location, all_day, review_only
                FROM events
                WHERE id = ? AND user_id = 'demo'
                  AND status IN ('pending', 'detected')
                """,
                (str(event_id),),
            ).fetchone()
            if event is None:
                raise HTTPException(
                    status_code=409,
                    detail="Este compromisso não pode ser confirmado neste estado.",
                )
            if datetime.fromisoformat(event["ends_at"]) <= datetime.now(ZoneInfo("UTC")):
                raise HTTPException(status_code=409, detail="Este compromisso já terminou. Atualize a varredura antes de continuar.")
            if event["review_only"]:
                raise HTTPException(status_code=409, detail="Confira a possível correspondência no Google Agenda. Nenhum evento será criado automaticamente para este cancelamento ambíguo.")

            candidate_start = datetime.fromisoformat(event["starts_at"])
            candidate_end = datetime.fromisoformat(event["ends_at"])
            confirmed = connection.execute(
                """SELECT title, starts_at, ends_at FROM events
                   WHERE user_id = 'demo' AND status = 'confirmed' AND id != ?""",
                (str(event_id),),
            ).fetchall()
            blocking = []
            for item in confirmed:
                try:
                    item_start = datetime.fromisoformat(item["starts_at"])
                    item_end = datetime.fromisoformat(item["ends_at"])
                    if item_start < candidate_end and candidate_start < item_end:
                        blocking.append(item)
                except ValueError:
                    continue
            if blocking:
                names = ", ".join(item["title"] for item in blocking[:3])
                raise HTTPException(
                    status_code=409,
                    detail=(
                        "Este horário conflita com compromisso(s) confirmado(s): "
                        f"{names}. Edite ou cancele um deles antes de confirmar."
                    ),
                )

            try:
                created_events = create_calendar_event(
                    title=event["title"],
                    description=event["description"],
                    starts_at=datetime.fromisoformat(event["starts_at"]),
                    ends_at=datetime.fromisoformat(event["ends_at"]),
                    location=event["location"],
                    all_day=bool(event["all_day"]),
                )
            except ValueError as error:
                raise HTTPException(status_code=400, detail=str(error)) from error
            except (HttpError, GoogleAuthError, OSError, RuntimeError) as error:
                raise HTTPException(
                    status_code=502,
                    detail=f"Não foi possível criar o evento no Google Calendar: {error}",
                ) from error
            account_event_ids = (
                created_events if isinstance(created_events, dict)
                else ({google_account_entries()[0]["account_email"]: created_events}
                      if created_events and google_account_entries() else {})
            )
            calendar_event_id = (
                next(iter(account_event_ids.values()))
                if account_event_ids else created_events if isinstance(created_events, str) else None
            )

            result = connection.execute(
                """
                UPDATE events
                SET status = 'confirmed', provider_id = COALESCE(?, provider_id), updated_at = ?,
                    duplicate_candidates_json='[]', review_only=0
                WHERE id = ? AND user_id = 'demo'
                  AND status IN ('pending', 'detected')
                """,
                (
                    calendar_event_id,
                    datetime.now(ZoneInfo("America/Fortaleza")).isoformat(),
                    str(event_id),
                ),
            )
            if result.rowcount:
                for email, provider_id in account_event_ids.items():
                    connection.execute(
                        "INSERT OR REPLACE INTO event_calendar_links(event_id, account_email, provider_id, calendar_id) VALUES (?, ?, ?, 'primary')",
                        (str(event_id), email, provider_id),
                    )
            if result.rowcount == 0:
                if account_event_ids:
                    for email, provider_id in account_event_ids.items():
                        try:
                            delete_calendar_event(provider_id, account_email=email)
                        except (HttpError, GoogleAuthError, OSError):
                            pass
                elif calendar_event_id:
                    try:
                        delete_calendar_event(calendar_event_id)
                    except (HttpError, GoogleAuthError, OSError):
                        pass
                raise HTTPException(status_code=409, detail="O compromisso foi alterado. Atualize a tela.")
            _audit_decision(connection, "meeting", str(event_id), "confirmed", None, "confirmed")
            return {
                "id": str(event_id),
                "status": "confirmed",
                "calendar_synced": bool(calendar_event_id),
            }

        result = connection.execute(
            """
            UPDATE events
            SET status = ?, updated_at = ?
            WHERE id = ? AND user_id = 'demo'
              AND (
                  (source = 'email' AND status = 'detected'
                   AND ? IN ('pending', 'rejected'))
                  OR
                  (status IN ('cancelled', 'rejected') AND ? = 'pending')
                  OR
                  (status IN ('pending', 'detected')
                   AND ? IN ('confirmed', 'cancelled'))
              )
            """,
            (
                request.status,
                datetime.now(ZoneInfo("America/Fortaleza")).isoformat(),
                str(event_id),
                request.status,
                request.status,
                request.status,
            ),
        )
        if result.rowcount == 0:
            existing = connection.execute(
                "SELECT id FROM events WHERE id = ? AND user_id = 'demo'",
                (str(event_id),),
            ).fetchone()
            if existing is None:
                raise HTTPException(status_code=404, detail="Compromisso não encontrado.")
            raise HTTPException(
                status_code=409,
                detail="Este compromisso não pode ser alterado neste estado.",
            )
        _audit_decision(connection, "meeting", str(event_id), request.status, None, request.status)

    return {"id": str(event_id), "status": request.status}


@app.patch("/api/tasks/{task_id}")
@account_operation
def review_or_complete_task(task_id: UUID, request: TaskReviewRequest):
    editable_fields = {
        "title",
        "description",
        "responsible",
        "due_at",
        "deadline_reference",
    }
    supplied_fields = request.model_fields_set
    if not supplied_fields:
        raise HTTPException(status_code=422, detail="Informe as alterações do prazo.")

    with connect() as connection:
        staged = connection.execute(
            "SELECT * FROM tasks WHERE id = ? AND user_id = 'demo'",
            (str(task_id),),
        ).fetchone()
        if staged is not None and staged["pending_action"]:
            if supplied_fields != {"status"} or request.status not in {"confirmed", "cancelled", "rejected"}:
                raise HTTPException(status_code=422, detail="Confirme ou descarte a alteração pendente.")
            previous = staged["previous_status"] or "pending"
            if request.status == "rejected":
                connection.execute(
                    """UPDATE tasks SET status=?, pending_action=NULL,
                       pending_payload=NULL, previous_status=NULL WHERE id=?""",
                    (previous, str(task_id)),
                )
                _audit_decision(connection, "deadline", str(task_id), "proposal_rejected", "pending", previous)
                return {"id": str(task_id), "status": previous}
            if staged["pending_action"] == "cancel":
                if request.status != "cancelled":
                    raise HTTPException(status_code=422, detail="Confirme o cancelamento explicitamente.")
                connection.execute(
                    """UPDATE tasks SET status='cancelled', pending_action=NULL,
                       pending_payload=NULL, previous_status=NULL WHERE id=?""",
                    (str(task_id),),
                )
                _audit_decision(connection, "deadline", str(task_id), "cancellation_confirmed", previous, "cancelled")
                return {"id": str(task_id), "status": "cancelled"}
            payload = json.loads(staged["pending_payload"])
            connection.execute(
                """UPDATE tasks SET title=?, description=?, sender=?, responsible=?,
                   due_at=?, deadline_reference=?, inferred_fields=?, status=?,
                   pending_action=NULL, pending_payload=NULL, previous_status=NULL WHERE id=?""",
                (payload["title"], payload["description"], payload["sender"], payload["responsible"],
                 payload["due_at"], payload["deadline_reference"], payload["inferred_fields"],
                 previous, str(task_id)),
            )
            _audit_decision(connection, "deadline", str(task_id), "change_confirmed", "pending", previous)
            return {"id": str(task_id), "status": previous, "google_tasks_synced": bool(staged["provider_id"])}

        if supplied_fields & editable_fields:
            if request.status is not None:
                raise HTTPException(
                    status_code=422,
                    detail="Edite ou revise o prazo em ações separadas.",
                )
            current = connection.execute(
                """
                SELECT title, description, responsible, due_at, deadline_reference,
                       sender, status
                FROM tasks
                WHERE id = ? AND user_id = 'demo'
                  AND (
                      (source = 'email' AND status = 'detected')
                      OR status = 'pending'
                  )
                """,
                (str(task_id),),
            ).fetchone()
            if current is None:
                raise HTTPException(
                    status_code=409,
                    detail="Só é possível editar prazos que ainda estão em aberto ou aguardam revisão.",
                )
            values = dict(current)
            for field in editable_fields & supplied_fields:
                value = getattr(request, field)
                if field == "title":
                    value = value.strip()
                    if not value:
                        raise HTTPException(
                            status_code=422,
                            detail="O título não pode ser vazio.",
                        )
                if field == "description" and value is None:
                    value = ""
                if field == "due_at" and value is not None and value.utcoffset() is None:
                    raise HTTPException(
                        status_code=422,
                        detail="O prazo precisa incluir fuso horário.",
                    )
                if field in {"responsible", "deadline_reference"} and value is not None:
                    value = value.strip() or None
                values[field] = value
            connection.execute(
                """
                UPDATE tasks
                SET title = ?, description = ?, responsible = ?, due_at = ?,
                    deadline_reference = ?, inferred_fields = '[]'
                WHERE id = ? AND user_id = 'demo'
                """,
                (
                    values["title"],
                    _description_with_sender(values["description"], current["sender"]),
                    values["responsible"],
                    values["due_at"].isoformat()
                    if isinstance(values["due_at"], datetime)
                    else values["due_at"],
                    values["deadline_reference"],
                    str(task_id),
                ),
            )
            return {"id": str(task_id), "status": current["status"]}

        if request.status is None:
            raise HTTPException(status_code=422, detail="Informe o novo status.")
        if request.status == "confirmed":
            task = connection.execute(
                """
                SELECT id, title, description, due_at
                FROM tasks
                WHERE id = ? AND user_id = 'demo'
                  AND status IN ('pending', 'detected')
                """,
                (str(task_id),),
            ).fetchone()
            if task is None:
                raise HTTPException(
                    status_code=409,
                    detail="Este prazo não pode ser confirmado neste estado.",
                )
            try:
                google_task_id = create_google_task(
                    title=task["title"],
                    description=task["description"],
                    due_at=(
                        datetime.fromisoformat(task["due_at"])
                        if task["due_at"]
                        else None
                    ),
                )
            except ValueError as error:
                raise HTTPException(status_code=400, detail=str(error)) from error
            except HttpError as error:
                if (
                    error.resp.status == 403
                    and b"accessNotConfigured" in error.content
                ):
                    detail = (
                        "A Google Tasks API está desativada no projeto Google Cloud "
                        "das credenciais. Habilite-a em "
                        "https://console.cloud.google.com/apis/library/tasks.googleapis.com "
                        "no mesmo projeto configurado para o OAuth e tente novamente "
                        "após a ativação."
                    )
                else:
                    detail = (
                        "Não foi possível criar a tarefa no Google Tasks: "
                        f"{error}"
                    )
                raise HTTPException(status_code=502, detail=detail) from error
            except (GoogleAuthError, OSError) as error:
                raise HTTPException(
                    status_code=502,
                    detail=f"Não foi possível criar a tarefa no Google Tasks: {error}",
                ) from error
            result = connection.execute(
                """
                UPDATE tasks
                SET status = 'confirmed', provider_id = COALESCE(?, provider_id)
                WHERE id = ? AND user_id = 'demo'
                  AND status IN ('pending', 'detected')
                """,
                (google_task_id, str(task_id)),
            )
            if result.rowcount == 0:
                raise HTTPException(status_code=409, detail="O prazo foi alterado. Atualize a tela.")
            _audit_decision(connection, "deadline", str(task_id), "confirmed", None, "confirmed")
            return {
                "id": str(task_id),
                "status": "confirmed",
                "google_tasks_synced": bool(google_task_id),
            }
    with connect() as connection:
        result = connection.execute(
            """
            UPDATE tasks
            SET status = ?
            WHERE id = ? AND user_id = 'demo'
              AND (
                  (source = 'email' AND status = 'detected'
                   AND ? IN ('pending', 'rejected'))
                  OR
                  (status = 'pending' AND source IN ('email', 'manual')
                   AND ? = 'done')
                  OR
                  (status IN ('pending', 'detected')
                   AND ? IN ('confirmed', 'cancelled'))
              )
            """,
            (
                request.status,
                str(task_id),
                request.status,
                request.status,
                request.status,
            ),
        )
        if result.rowcount == 0:
            existing = connection.execute(
                "SELECT id FROM tasks WHERE id = ? AND user_id = 'demo'",
                (str(task_id),),
            ).fetchone()
            if existing is None:
                raise HTTPException(status_code=404, detail="Prazo não encontrado.")
            raise HTTPException(
                status_code=409,
                detail="Este prazo não pode ser revisado neste estado.",
            )
        _audit_decision(connection, "deadline", str(task_id), request.status, None, request.status)

    return {"id": str(task_id), "status": request.status}


@app.post("/api/events", status_code=201)
@account_operation
def create_pending_event(request: EventConfirmationRequest):
    if request.starts_at.utcoffset() is None or request.ends_at.utcoffset() is None:
        raise HTTPException(
            status_code=422,
            detail="O compromisso precisa ter data e horário com fuso definido.",
        )
    if request.ends_at <= request.starts_at:
        raise HTTPException(
            status_code=422,
            detail="O horário de término deve ser posterior ao início.",
        )

    title = request.title.strip()
    if not title:
        raise HTTPException(status_code=422, detail="O título não pode ser vazio.")

    meeting = MeetingRecord(
        id=str(request.id),
        title=title,
        description=request.description.strip(),
        starts_at=request.starts_at,
        ends_at=request.ends_at,
        duration_minutes=int(
            (request.ends_at - request.starts_at).total_seconds() // 60
        ),
        status="pending",
        source="manual",
        location=request.location,
    )
    with connect() as connection:
        existing = connection.execute(
            "SELECT id FROM events WHERE id = ? AND user_id = 'demo'",
            (meeting.id,),
        ).fetchone()
        if existing is None:
            connection.execute(
                """
                INSERT INTO events(
                    id, user_id, title, description, starts_at, ends_at, location,
                    status, source, updated_at
                )
                VALUES (?, 'demo', ?, ?, ?, ?, ?, 'pending', 'manual', ?)
                """,
                (
                    meeting.id,
                    meeting.title,
                    meeting.description,
                    meeting.starts_at.isoformat(),
                    meeting.ends_at.isoformat(),
                    meeting.location or "",
                    datetime.now(ZoneInfo("America/Fortaleza")).isoformat(),
                ),
            )

    return {"meeting": meeting}


@app.post("/api/tasks", status_code=201)
@account_operation
def create_pending_task(request: TaskConfirmationRequest):
    title = request.title.strip()
    if not title:
        raise HTTPException(status_code=422, detail="O título não pode ser vazio.")
    if request.due_at is not None and request.due_at.utcoffset() is None:
        raise HTTPException(
            status_code=422,
            detail="O prazo precisa ter data e horário com fuso definido.",
        )

    task = TaskDeadlineRecord(
        id=str(request.id),
        title=title,
        description=request.description.strip(),
        responsible=request.responsible,
        due_at=request.due_at,
        deadline_reference=request.deadline_reference,
        status="pending",
        source="manual",
    )
    with connect() as connection:
        existing = connection.execute(
            "SELECT id FROM tasks WHERE id = ? AND user_id = 'demo'",
            (task.id,),
        ).fetchone()
        if existing is None:
            connection.execute(
                """
                INSERT INTO tasks(
                    id, user_id, title, description, responsible, due_at,
                    deadline_reference,
                    status, source
                )
                VALUES (?, 'demo', ?, ?, ?, ?, ?, 'pending', 'manual')
                """,
                (
                    task.id,
                    task.title,
                    task.description,
                    task.responsible,
                    task.due_at.isoformat() if task.due_at else None,
                    task.deadline_reference,
                ),
            )

    return {"task": task}


@app.post("/api/chat")
@account_operation
def chat(request: ChatRequest):
    message = request.message.strip()
    if not message:
        raise HTTPException(status_code=422, detail="A mensagem não pode ser vazia.")

    try:
        intent = detect_intent(message, request.history)
    except (LookupError, RuntimeError, ValueError) as error:
        raise HTTPException(status_code=502, detail=str(error)) from error

    if not isinstance(intent, dict) or intent.get("intent") not in {
        "create_event",
        "other",
    }:
        raise HTTPException(
            status_code=502,
            detail="O detector de intenção retornou um resultado inválido.",
        )

    record_type = intent.get("record_type")
    if record_type not in {"meeting", "deadline"}:
        raise HTTPException(
            status_code=502,
            detail="O detector não identificou se o registro é reunião ou prazo.",
        )

    if intent["intent"] == "other":
        if any(term in message.casefold() for term in ("cancel", "desmarc", "remov")):
            return {
                "reply": "Para cancelar ou alterar um compromisso, abra a Agenda ou Aprovações e use a ação do item.",
                "action": None,
            }
        try:
            reply = generate_natural_response(
                "Você é a EunomIA, uma assistente pessoal que conversa em português "
                "brasileiro de forma natural, clara e objetiva. Responda à mensagem "
                "do usuário sem retornar JSON.\n\n"
                f"Mensagem do usuário: {message}"
            )
        except (LookupError, RuntimeError, ValueError) as error:
            raise HTTPException(status_code=502, detail=str(error)) from error
        return {"reply": reply, "action": None}

    event_fields = {"title": "título"}
    if record_type == "meeting":
        event_fields.update({"date": "data", "time": "horário"})
    elif intent.get("time") and not intent.get("date"):
        event_fields["date"] = "data"
    missing_fields = [
        label
        for key, label in event_fields.items()
        if not isinstance(intent.get(key), str) or not intent[key].strip()
    ]
    if missing_fields:
        labels = ", ".join(missing_fields)
        return {
            "reply": f"Para criar o compromisso, preciso que você informe {labels}.",
            "action": None,
        }

    title = intent["title"].strip()
    if record_type == "deadline":
        due_at = None
        if intent.get("date"):
            deadline_time = intent.get("time") or "23:59"
            try:
                due_at = datetime.strptime(
                    f"{intent['date']} {deadline_time}",
                    "%Y-%m-%d %H:%M",
                ).replace(tzinfo=ZoneInfo("America/Fortaleza"))
            except ValueError as error:
                raise HTTPException(
                    status_code=502,
                    detail="O detector retornou um prazo com data ou horário inválido.",
                ) from error

        task = TaskDeadlineRecord(
            id=str(uuid4()),
            title=title,
            description=(intent.get("description") or "").strip(),
            responsible=(intent.get("responsible") or "").strip() or None,
            due_at=due_at,
            deadline_reference=(
                (intent.get("deadline_reference") or "").strip() or None
            ),
            status="pending",
            source="manual",
        )
        due_description = (
            f", com prazo em {due_at.strftime('%d/%m/%Y às %H:%M')}"
            if due_at
            else ""
        )
        return {
            "reply": (
                f"Encontrei esta tarefa: “{task.title}”{due_description}. "
                "Confirme para adicioná-la às pendências."
            ),
            "action": "record_confirmation_required",
            "record_type": "deadline",
            "record": task,
        }

    try:
        starts_at = datetime.strptime(
            f"{intent['date']} {intent['time']}",
            "%Y-%m-%d %H:%M",
        ).replace(tzinfo=ZoneInfo("America/Fortaleza"))
    except ValueError as error:
        raise HTTPException(
            status_code=502,
            detail="O detector retornou uma data ou horário inválido.",
        ) from error

    ends_at = starts_at + timedelta(hours=1)
    meeting = MeetingRecord(
        id=str(uuid4()),
        title=title,
        description=(intent.get("description") or "").strip(),
        starts_at=starts_at,
        ends_at=ends_at,
        duration_minutes=60,
        location="",
        status="detected",
        source="manual",
    )

    return {
        "reply": (
            f"Encontrei esta reunião: “{meeting.title}”, "
            f"{starts_at.strftime('%d/%m/%Y às %H:%M')}. "
            "Confirme para adicioná-la às pendências."
        ),
        "action": "record_confirmation_required",
        "record_type": "meeting",
        "record": meeting,
    }


@app.get("/api/integrations/google/status")
@account_operation
def google_status():
    return integration_status()


@app.get("/api/integrations/google/auth")
@account_operation
def google_auth():
    try:
        return RedirectResponse(begin_oauth())
    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error)) from error


@app.get("/api/integrations/google/callback")
@account_operation
def google_callback(request: Request, code: str | None = None, state: str | None = None,
                    error: str | None = None):
    if error or not code or not state:
        return RedirectResponse(f"{frontend_origin}/?google=denied")
    try:
        finish_oauth(str(request.url), state)
    except (ValueError, RuntimeError) as error:
        return RedirectResponse(f"{frontend_origin}/?google=error")
    return RedirectResponse(f"{frontend_origin}/?google=connected")


@app.post("/api/integrations/google/sync")
@account_operation
def google_sync(request: GoogleSyncRequest | None = None):
    request = request or GoogleSyncRequest()
    if request.email_since > request.email_until:
        raise HTTPException(
            status_code=422,
            detail="A data inicial deve ser anterior ou igual à data final.",
        )
    if request.email_until > datetime.now(scan_timezone()).date():
        raise HTTPException(status_code=422, detail="A data final não pode ser futura.")
    try:
        result = sync_google(request.email_since, request.email_until)
    except GeminiUnavailableError as error:
        raise HTTPException(
            status_code=503, detail=str(error), headers={"Retry-After": "30"}
        ) from error
    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error)) from error
    except LookupError as error:
        raise HTTPException(
            status_code=503,
            detail=f"Não foi possível analisar os e-mails: {error}",
        ) from error
    except GoogleReauthorizationRequired as error:
        raise HTTPException(status_code=401, detail=str(error)) from error
    except (HttpError, GoogleAuthError, OSError, RuntimeError) as error:
        raise HTTPException(
            status_code=502,
            detail=f"Falha ao sincronizar com o Google: {error}",
        ) from error
    return {"result": result}


@app.get("/api/agenda")
@account_operation
def agenda(from_date: date | None = None):
    try:
        return list_agenda(from_date)
    except AgendaAuthorizationError as error:
        raise HTTPException(status_code=403, detail=str(error)) from error
    except (HttpError, GoogleAuthError, OSError) as error:
        raise HTTPException(
            status_code=502,
            detail="Não foi possível atualizar a agenda do Google. Tente novamente em instantes; seus registros locais foram preservados.",
        ) from error


class GoogleDisconnectRequest(BaseModel):
    expected_email: str = Field(min_length=1)
    confirmed: Literal[True]


@app.post("/api/integrations/google/disconnect")
@account_operation
def google_disconnect(request: GoogleDisconnectRequest):
    try:
        return disconnect_google(request.expected_email)
    except AccountChangedError as error:
        raise HTTPException(status_code=409, detail=str(error)) from error
    except (RuntimeError, OSError, ValueError) as error:
        raise HTTPException(status_code=502, detail="A desconexão não foi concluída. Tente novamente em instantes.") from error


@app.middleware("http")
async def bind_account_connection(request: Request, call_next):
    expected = request.headers.get("X-Eunomia-Connection")
    if request.url.path in {"/api/dashboard", "/api/integrations/google/status", "/api/integrations/google/auth", "/api/integrations/google/callback"}:
        expected = None
    token = expected_connection.set(expected)
    try:
        response = await call_next(request)
        if request.url.path.startswith("/api/"):
            response.headers["Cache-Control"] = "no-store"
        return response
    finally:
        expected_connection.reset(token)
