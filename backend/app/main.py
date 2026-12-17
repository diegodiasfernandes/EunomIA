import json
import os
from datetime import date, datetime, timedelta, timezone
from typing import Literal
from uuid import UUID, uuid4
from zoneinfo import ZoneInfo

from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, RedirectResponse
from google.auth.exceptions import GoogleAuthError
from googleapiclient.errors import HttpError
from pydantic import BaseModel, Field

from .account_session import account_operation, connection_token, expected_connection
from .mail_scan import scan_timezone
from .google_accounts import AccountChangedError, disconnect_google
from .availability import check_slot
from .calendar_agenda import AgendaAuthorizationError, busy_in_google, list_agenda
from .assistant import GeminiUnavailableError, generate_natural_response
from .db import connect, initialize_database
from .features.conflict_management import identify_conflicts
from .features.chat_engine import ChatError, append_message, chat_turn, load_session, save_session, session_messages
from .google_integration import (
    GoogleReauthorizationRequired,
    begin_oauth,
    create_calendar_event,
    create_google_task,
    tasks_account,
    TaskAccountError,
    tasks_default_account,
    set_tasks_default_account,
    delete_calendar_event,
    finish_oauth,
    integration_status,
    google_account_entries,
    google_credentials,
    sync_google,
    update_calendar_event,
)
from .models import MeetingRecord, TaskDeadlineRecord
from .calendar_sync import reconcile_calendar, reconcile_tasks
from .origin import append_gmail_link, record_origin, task_notes
from .participants import valid_email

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
    email_since: date | None = None
    email_until: date | None = None
    # MEL-05: "1 dia" significa as últimas 24 horas, não o dia civil; sem período, este é o padrão.
    last_hours: int | None = Field(default=None, ge=1, le=24 * 90)
    # Desde a última varredura concluída de cada conta (varredura automática ou "só o que é novo").
    incremental: bool = False


class ChatRequest(BaseModel):
    message: str = Field(min_length=1, max_length=4000)
    session_id: str | None = None
    history: list[str] = Field(default_factory=list, max_length=15)  # legado; a memória fica no servidor


class EventConfirmationRequest(BaseModel):
    id: UUID
    title: str = Field(min_length=1)
    description: str = ""
    starts_at: datetime
    ends_at: datetime
    location: str = ""
    participants: list[str] = Field(default_factory=list)
    created_from_chat: bool = False


class EventReviewRequest(BaseModel):
    status: Literal["pending", "rejected", "confirmed", "cancelled"] | None = None
    # EV-03: convidados revisados no modal e conta onde o evento será criado.
    attendees: list[str] | None = None
    calendar_account: str | None = None
    # Criação mantida pelo usuário depois de ver o conflito ou a falta de verificação no Google.
    acknowledge_conflicts: bool = False
    title: str | None = None
    description: str | None = None
    starts_at: datetime | None = None
    ends_at: datetime | None = None
    location: str | None = None


class TaskReviewRequest(BaseModel):
    status: Literal["pending", "rejected", "done", "confirmed", "cancelled"] | None = None
    # Conta Google escolhida pelo usuário para criar a tarefa; outra conta que não a de origem exige confirmação.
    target_account: str | None = None
    confirm_other_account: bool = False
    remember_account: bool = False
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
    result["has_origin"] = result.get("source") == "email"
    return result


def _audit_decision(connection, record_type: str, record_id: str, action: str,
                    previous_status: str | None, new_status: str | None, details: dict | None = None) -> None:
    connection.execute(
        """INSERT INTO decision_history(
               user_id, record_type, record_id, action, previous_status,
               new_status, details_json, created_at
           ) VALUES ('demo', ?, ?, ?, ?, ?, ?, ?)""",
        (record_type, record_id, action, previous_status, new_status, json.dumps(details or {}, ensure_ascii=False),
         datetime.now(ZoneInfo("America/Fortaleza")).isoformat()),
    )


def _target_account(requested: str | None, inbox_email: str, connected: list[str]) -> str | None:
    """Conta onde a reunião será criada: a escolhida, ou a caixa de origem, ou a primeira conectada."""
    by_key = {email.casefold(): email for email in connected}
    if requested:
        if requested.casefold() not in by_key:
            raise HTTPException(status_code=409, detail="A conta escolhida não está mais conectada. Atualize o painel.")
        return by_key[requested.casefold()]
    for inbox in filter(None, (item.strip() for item in (inbox_email or "").split(","))):
        if inbox.casefold() in by_key:
            return by_key[inbox.casefold()]
    return connected[0] if connected else None


def _clean_attendees(values: list[str], organizer: str | None) -> list[str]:
    cleaned = []
    for value in values:
        email = str(value or "").strip().casefold()
        if not email:
            continue
        if not valid_email(email):
            raise HTTPException(status_code=422, detail=f"E-mail de convidado inválido: {value}")
        if organizer and email == organizer.casefold():
            continue
        if email not in cleaned:
            cleaned.append(email)
    if len(cleaned) > 100:
        raise HTTPException(status_code=422, detail="Informe no máximo 100 convidados.")
    return cleaned


from .productivity_api import router as productivity_router  # noqa: E402
from .features.productivity import realign_preparation  # noqa: E402

app.include_router(productivity_router)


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
                   pending_action, pending_payload, previous_status, snoozed_until, event_id, estimate_minutes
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
                   provider_id, provider_account, provider_link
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
                    if key not in {"provider_id", "provider_link"}
                },
                "google_tasks_synced": bool(row["provider_id"]),
                "google_link_unverified": row["provider_link"] == "unverified",
                "has_origin": row["source"] == "email",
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
                   participants_json, duplicate_candidates_json, review_only,
                   attendees_json, participant_candidates_json, calendar_account, source_ref, snoozed_until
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
            attendees=json.loads(row["attendees_json"] or "[]"),
            participant_candidates=json.loads(row["participant_candidates_json"] or "[]"),
            calendar_account=row["calendar_account"] or "",
            created_from_chat=row["source_ref"] == "chat",
            has_origin=row["source"] == "email" and bool(row["source_ref"]),
            snoozed_until=row["snoozed_until"],
        )
        for row in rows
    ]
    return {"events": identify_conflicts(meetings)}


@app.patch("/api/events/{event_id}")
@account_operation
def review_event(event_id: UUID, request: EventReviewRequest):
    result = _review_event(event_id, request)
    # Remarcação ou cancelamento da reunião refletem nas tarefas preparatórias ligadas a ela.
    with connect() as connection:
        realign_preparation(connection)
    return result


def _review_event(event_id: UUID, request: EventReviewRequest):
    editable_fields = {
        "title",
        "description",
        "starts_at",
        "ends_at",
        "location",
    }
    supplied_fields = request.model_fields_set - {"attendees", "calendar_account", "acknowledge_conflicts"}
    if request.model_fields_set & {"attendees", "calendar_account", "acknowledge_conflicts"} and request.status != "confirmed":
        raise HTTPException(status_code=422, detail="Convidados e conta só podem ser informados ao confirmar a reunião.")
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
            origin = record_origin("events", str(event_id))
            payload["description"] = append_gmail_link(
                payload.get("description", ""),
                origin["gmail_url"] if origin else None,
            )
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
                SELECT id, title, description, starts_at, ends_at, location, all_day, review_only,
                       inbox_email, source_ref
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

            connected = [entry["account_email"] for entry in google_account_entries()]
            if event["source_ref"] == "chat" and not request.calendar_account and connected:
                raise HTTPException(
                    status_code=422,
                    detail="Selecione a conta Google onde esta reunião deve ser criada.",
                )
            if connected and not request.acknowledge_conflicts:
                # BUG-01: a agenda pode ter mudado desde a sugestão; consulta de novo antes de criar.
                check = check_slot(candidate_start, candidate_end, str(event_id), busy_in_google)
                remote = [item for item in check["conflicts"] if item["origin"] == "google"]
                if not check["verified"]:
                    raise HTTPException(status_code=409, detail={
                        "code": "availability_unverified",
                        "message": "Não consegui consultar o Google Agenda para confirmar que o horário está livre. "
                                   "Tente de novo ou confirme para criar mesmo assim.",
                        "conflicts": [],
                    })
                if remote:
                    names = ", ".join(item["title"] for item in remote[:3])
                    certain = any(item["certainty"] == "confirmed" for item in remote)
                    raise HTTPException(status_code=409, detail={
                        "code": "calendar_conflict",
                        "message": ("O Google Agenda tem compromisso nesse horário: " if certain else
                                    "Possível conflito no Google Agenda: ") + f"{names}. Confirme para criar mesmo assim.",
                        "conflicts": [{"title": item["title"], "starts_at": item["starts_at"], "ends_at": item["ends_at"],
                                       "certainty": item["certainty"], "reason": item.get("reason", ""),
                                       "account_email": item.get("account_email", "")} for item in remote[:5]],
                    })
            target_account = _target_account(request.calendar_account, event["inbox_email"], connected)
            attendees = _clean_attendees(request.attendees or [], target_account)
            origin = record_origin("events", str(event_id))
            calendar_description = append_gmail_link(
                event["description"] or "",
                origin["gmail_url"] if origin else None,
            )
            try:
                created_events = create_calendar_event(
                    title=event["title"],
                    description=calendar_description,
                    starts_at=datetime.fromisoformat(event["starts_at"]),
                    ends_at=datetime.fromisoformat(event["ends_at"]),
                    location=event["location"],
                    all_day=bool(event["all_day"]),
                    attendees=attendees,
                    account_emails=[target_account] if target_account else None,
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
                else ({(target_account or google_account_entries()[0]["account_email"]): created_events}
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
                    duplicate_candidates_json='[]', review_only=0,
                    attendees_json = ?, calendar_account = ?, description = ?
                WHERE id = ? AND user_id = 'demo'
                  AND status IN ('pending', 'detected')
                """,
                (
                    calendar_event_id,
                    datetime.now(ZoneInfo("America/Fortaleza")).isoformat(),
                    json.dumps(attendees if calendar_event_id else []),
                    target_account or "",
                    calendar_description,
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
                "calendar_account": target_account or "",
                "invited": attendees if calendar_event_id else [],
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
                SELECT id, title, description, due_at, inbox_email, source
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
                decision = tasks_account(task["inbox_email"], source=task["source"], requested=request.target_account,
                                         confirm_other=request.confirm_other_account)
            except TaskAccountError as error:
                raise HTTPException(status_code=409, detail=error.detail()) from error
            account = decision["account"]
            try:
                google_task_id = create_google_task(
                    account_email=account,
                    title=task["title"],
                    description=task_notes(str(task_id), task["description"]),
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
                SET status = 'confirmed', provider_id = COALESCE(?, provider_id),
                    provider_account = CASE WHEN ? IS NOT NULL THEN ? ELSE provider_account END
                WHERE id = ? AND user_id = 'demo'
                  AND status IN ('pending', 'detected')
                """,
                (google_task_id, google_task_id, account or "", str(task_id)),
            )
            if result.rowcount == 0:
                raise HTTPException(status_code=409, detail="O prazo foi alterado. Atualize a tela.")
            _audit_decision(connection, "deadline", str(task_id), "confirmed", None, "confirmed",
                            {"account": account or "", "origin_accounts": decision["origin"],
                             "cross_account": decision["cross_account"]})
            if request.remember_account and account and not decision["origin"]:
                set_tasks_default_account(account, connection)
            return {
                "id": str(task_id),
                "status": "confirmed",
                "google_tasks_synced": bool(google_task_id),
                "account": account or "",
                "origin_accounts": decision["origin"],
                "cross_account": decision["cross_account"],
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
        created_from_chat=request.created_from_chat,
        location=request.location,
    )
    with connect() as connection:
        existing = connection.execute(
            "SELECT id FROM events WHERE id = ? AND user_id = 'demo'",
            (meeting.id,),
        ).fetchone()
        participants = [email for email in dict.fromkeys(p.strip().casefold() for p in request.participants) if valid_email(email)]
        if existing is None:
            connection.execute(
                """
                INSERT INTO events(
                    id, user_id, title, description, starts_at, ends_at, location,
                    status, source, source_ref, updated_at, participant_candidates_json
                )
                VALUES (?, 'demo', ?, ?, ?, ?, ?, 'pending', 'manual', ?, ?, ?)
                """,
                (
                    meeting.id,
                    meeting.title,
                    meeting.description,
                    meeting.starts_at.isoformat(),
                    meeting.ends_at.isoformat(),
                    meeting.location or "",
                    "chat" if request.created_from_chat else None,
                    datetime.now(ZoneInfo("America/Fortaleza")).isoformat(),
                    json.dumps([{"email": email, "name": "", "role": "participant", "suggested": True,
                                 "reason": "Informado no chat"} for email in participants]),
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


@app.get("/api/chat/sessions")
@account_operation
def chat_sessions():
    with connect() as connection:
        scope = connection_token(connection)
        rows = connection.execute(
            """
            SELECT s.id, s.summary, s.updated_at,
                   COALESCE(
                       (SELECT m.text FROM chat_messages m
                        WHERE m.session_id=s.id AND m.role='user'
                        ORDER BY m.id LIMIT 1),
                       ''
                   ) AS first_message
            FROM chat_sessions s
            WHERE s.scope=? AND EXISTS (
                SELECT 1 FROM chat_messages m WHERE m.session_id=s.id
            )
            ORDER BY s.updated_at DESC
            LIMIT 30
            """,
            (scope,),
        ).fetchall()
    return {
        "sessions": [
            {
                "id": row["id"],
                "title": (row["summary"] or row["first_message"] or "Conversa").strip()[:80],
                "updated_at": row["updated_at"],
            }
            for row in rows
        ]
    }


@app.post("/api/chat")
@account_operation
def chat(request: ChatRequest):
    """EV-08/09/10: conversa com memória persistente e ações reais (ver app.features.chat_engine)."""
    message = request.message.strip()
    if not message:
        raise HTTPException(status_code=422, detail="A mensagem não pode ser vazia.")
    try:
        return chat_turn(request.session_id, message)
    except (ChatError, RuntimeError, LookupError, ValueError) as error:
        raise HTTPException(status_code=502, detail=str(error)) from error


@app.get("/api/chat/{session_id}")
@account_operation
def chat_history(session_id: str):
    session = load_session(session_id)
    return {"session_id": session["id"], "new_session": session["is_new"],
            "messages": [] if session["is_new"] else session_messages(session["id"])}


class ChatNoteRequest(BaseModel):
    text: str = Field(min_length=1, max_length=2000)


@app.post("/api/chat/{session_id}/notes", status_code=201)
@account_operation
def chat_note(session_id: str, request: ChatNoteRequest):
    """Registra na memória da conversa o resultado real de uma ação feita pelos botões do chat."""
    session = load_session(session_id)
    if session["is_new"]:
        raise HTTPException(status_code=409, detail="A conversa mudou. Atualize o painel.")
    append_message(session["id"], "assistant", request.text.strip(), {"action": "note"})
    session["state"].pop("pending_cancel", None)
    save_session(session)
    return {"ok": True}


@app.get("/api/events/{event_id}/origin")
@account_operation
def event_origin(event_id: UUID):
    origin = record_origin("events", str(event_id))
    if origin is None:
        raise HTTPException(status_code=404, detail="Compromisso não encontrado.")
    return origin


@app.get("/api/tasks/{task_id}/origin")
@account_operation
def task_origin(task_id: UUID):
    origin = record_origin("tasks", str(task_id))
    if origin is None:
        raise HTTPException(status_code=404, detail="Prazo não encontrado.")
    return origin


@app.post("/api/calendar/reconcile")
@account_operation
def calendar_reconcile():
    """EV-04: reflete na EunomIA exclusões e alterações feitas direto no Google Calendar."""
    try:
        result = reconcile_calendar()
        try:
            result["tasks"] = reconcile_tasks()
        except HttpError:
            result["tasks"] = {"errors": 1}
        return result
    except GoogleReauthorizationRequired as error:
        raise HTTPException(status_code=401, detail=str(error)) from error


class TaskSettingsRequest(BaseModel):
    tasks_default_account: str = ""


@app.get("/api/settings")
@account_operation
def get_settings():
    return {"tasks_default_account": tasks_default_account()}


@app.put("/api/settings")
@account_operation
def update_settings(request: TaskSettingsRequest):
    email = request.tasks_default_account.strip()
    if email:
        connected = {account["email"].casefold(): account for account in integration_status()["accounts"] if account.get("email")}
        account = connected.get(email.casefold())
        if account is None or not account["tasks_connected"]:
            raise HTTPException(status_code=422, detail="Escolha uma conta conectada com permissão do Google Tasks.")
        email = account["email"]
    set_tasks_default_account(email)
    return {"tasks_default_account": email}


@app.get("/api/integrations/google/status")
@account_operation
def google_status():
    return integration_status()


@app.get("/api/integrations/google/auth")
@account_operation
def google_auth(account: str | None = None):
    try:
        return RedirectResponse(begin_oauth(account))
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


def _run_sync(run):
    """Executa uma varredura e traduz as falhas do Gemini e do Google em respostas com orientação."""
    try:
        return run()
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
    except HttpError as error:
        # O cliente do Google já repetiu a chamada com espera; aqui só resta orientar o usuário.
        if error.resp.status == 429 or (error.resp.status == 403 and b"ateLimitExceeded" in (error.content or b"")):
            raise HTTPException(
                status_code=503,
                detail="O Google limitou temporariamente as consultas ao Gmail. Nada foi perdido; "
                       "tente a varredura de novo em alguns minutos.",
                headers={"Retry-After": "120"},
            ) from error
        raise HTTPException(status_code=502, detail=f"Falha ao sincronizar com o Google: {error}") from error
    except (GoogleAuthError, OSError, RuntimeError) as error:
        raise HTTPException(
            status_code=502,
            detail=f"Falha ao sincronizar com o Google: {error}",
        ) from error


@app.post("/api/integrations/google/sync")
@account_operation
def google_sync(request: GoogleSyncRequest | None = None):
    request = request or GoogleSyncRequest()
    now = datetime.now(scan_timezone())
    if request.incremental:
        result = _run_sync(lambda: sync_google(incremental=True))
        starts = [item["since"] for item in result.get("account_ranges", [])]
        return {"result": {**result, "range": {"since": min(starts) if starts else (now - timedelta(hours=24)).isoformat(),
                                               "until": now.isoformat(), "last_hours": None, "incremental": True}}}
    since_at = None
    if request.last_hours is not None or (request.email_since is None and request.email_until is None):
        since_at = now - timedelta(hours=request.last_hours or 24)
        email_since, email_until = since_at.date(), now.date()
    else:
        email_until = request.email_until or now.date()
        email_since = request.email_since or email_until
    if email_since > email_until:
        raise HTTPException(
            status_code=422,
            detail="A data inicial deve ser anterior ou igual à data final.",
        )
    if email_until > now.date():
        raise HTTPException(status_code=422, detail="A data final não pode ser futura.")
    result = _run_sync(lambda: sync_google(email_since, email_until, since_at=since_at) if since_at
                       else sync_google(email_since, email_until))
    result = {**result, "range": {"since": since_at.isoformat() if since_at else email_since.isoformat(),
                                  "until": now.isoformat() if since_at else email_until.isoformat(),
                                  "last_hours": request.last_hours or (24 if since_at else None)}}
    return {"result": result}


class AttachmentAnalysisRequest(BaseModel):
    message_id: str = Field(min_length=1)
    filename: str = Field(min_length=1)


@app.post("/api/attachments/analyze")
@account_operation
def analyze_attachment(request: AttachmentAnalysisRequest):
    """Analisa um anexo que a varredura não leu (imagem decorativa ou acima do limite), a pedido do usuário."""
    with connect() as connection:
        email = connection.execute(
            "SELECT provider_id, mailbox, received_at, attachments_json FROM emails WHERE provider_id=? AND user_id='demo'",
            (request.message_id,)).fetchone()
        if email is None:
            raise HTTPException(status_code=404, detail="Mensagem não encontrada. Faça uma nova varredura.")
        attachments = json.loads(email["attachments_json"] or "[]")
        if not any(item.get("filename") == request.filename for item in attachments):
            raise HTTPException(status_code=404, detail="Anexo não encontrado nesta mensagem.")
        connection.execute(
            "INSERT INTO attachment_requests(message_id, filename, requested_at) VALUES (?,?,?) "
            "ON CONFLICT(message_id, filename) DO NOTHING",
            (request.message_id, request.filename, datetime.now(timezone.utc).isoformat()))
    day = datetime.fromisoformat(email["received_at"]).astimezone(scan_timezone()).date()
    result = _run_sync(lambda: sync_google(day, day, email["mailbox"] or None))
    with connect() as connection:
        row = connection.execute("SELECT attachments_json FROM emails WHERE provider_id=?", (request.message_id,)).fetchone()
    status = next((item.get("analysis") for item in json.loads(row["attachments_json"] or "[]")
                   if item.get("filename") == request.filename), None)
    return {"filename": request.filename, "analysis": status, "pending_items": result.get("pending_items", 0)}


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


class GoogleAgendaCalendarCopy(BaseModel):
    account_email: str = ""
    calendar_id: str = Field(min_length=1)
    google_event_id: str = Field(min_length=1)


class GoogleAgendaDeleteRequest(BaseModel):
    copies: list[GoogleAgendaCalendarCopy] = Field(min_length=1)


@app.post("/api/agenda/delete")
@account_operation
def delete_agenda_event(request: GoogleAgendaDeleteRequest):
    try:
        accounts = {entry["account_email"].casefold() for entry in google_account_entries()}
        if any(copy.account_email.casefold() not in accounts for copy in request.copies):
            raise HTTPException(status_code=403, detail="A conta Google deste evento não está conectada.")
        if any(google_credentials(copy.account_email or None) is None for copy in request.copies):
            raise HTTPException(status_code=403, detail="Reconecte sua conta Google para excluir eventos.")
        deleted = 0
        for copy in request.copies:
            delete_calendar_event(
                copy.google_event_id,
                calendar_id=copy.calendar_id,
                account_email=copy.account_email or None,
            )
            deleted += 1
    except HTTPException:
        raise
    except (HttpError, GoogleAuthError, OSError) as error:
        raise HTTPException(
            status_code=502,
            detail="Não foi possível excluir o evento no Google Agenda. Verifique a permissão da conta e tente novamente.",
        ) from error
    return {"deleted": deleted}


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
async def reject_cross_site_writes(request: Request, call_next):
    """Uma página qualquer pode enviar POST "simples" sem passar pelo CORS; só o painel e a extensão gravam."""
    origin = (request.headers.get("origin") or "").rstrip("/")
    if (request.method in {"POST", "PUT", "PATCH", "DELETE"} and origin
            and origin not in allowed_origins and not origin.startswith("chrome-extension://")):
        return JSONResponse({"detail": "Origem não autorizada."}, status_code=403)
    return await call_next(request)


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
