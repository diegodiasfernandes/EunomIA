"""Testes das demandas EV-01 a EV-07 do backlog de evolução."""

import base64
import io
import json
import os
import tempfile
import unittest
import zipfile
from datetime import date, datetime, timezone
from pathlib import Path
from unittest.mock import MagicMock, patch
from uuid import uuid4

from fastapi.testclient import TestClient
from googleapiclient.errors import HttpError

from app import attachments
from app.calendar_agenda import list_agenda
from app.calendar_sync import reconcile_calendar
from app.db import connect, initialize_database
from app.google_integration import SCOPES, create_calendar_event, delete_calendar_event, sync_google
from app.main import app
from app.origin import append_gmail_link, record_origin
from app.participants import candidates


def http_error(status):
    return HttpError(MagicMock(status=status, reason="erro"), b"{}")


class TempDatabase(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        environment = patch.dict(os.environ, {"DATABASE_PATH": str(Path(self.temp.name) / "backlog.sqlite"),
                                              "USER_TIMEZONE": "America/Sao_Paulo"})
        environment.start()
        self.addCleanup(environment.stop)
        initialize_database()
        with connect() as connection:
            for table in ("email_events", "emails", "tasks", "events", "decision_history"):
                connection.execute(f"DELETE FROM {table}")
        self.addCleanup(patch.stopall)

    def connect_account(self, email):
        credentials = {"token": "t", "refresh_token": "r", "client_id": "c", "client_secret": "s", "scopes": SCOPES}
        with connect() as connection:
            connection.execute(
                "INSERT INTO integrations(name, credentials_json, account_email, account_name, connection_id) VALUES (?,?,?,?,?)",
                ("google:" + email, json.dumps(credentials), email, "", str(uuid4())),
            )


class GmailDescriptionTests(unittest.TestCase):
    def test_appends_gmail_link_once(self):
        url = "https://mail.google.com/mail/u/0/#all/atlas"
        result = append_gmail_link("Alinhamento", url)
        self.assertEqual(result, "Alinhamento\n\nGmail: " + url)
        self.assertEqual(append_gmail_link(result, url), result)

    def test_without_gmail_origin_keeps_description(self):
        self.assertEqual(append_gmail_link("Alinhamento", None), "Alinhamento")


class ParticipantTests(unittest.TestCase):
    def test_roles_suggestions_and_exclusions(self):
        thread = [
            {"sender": "Ana <ana@ex.com>", "recipients": "Eu <me@ex.com>, Bob <bob@ex.com>",
             "cc": "Carol <carol@ex.com>", "body": "Falei com dave@ex.com. Copia noreply@ex.com"},
            {"sender": "Calendar <calendar-notification@google.com>", "recipients": "me@ex.com", "cc": "", "body": ""},
        ]
        found = {p["email"]: p for p in candidates(thread, {"ME@ex.com"})}
        self.assertNotIn("me@ex.com", found)
        self.assertEqual(found["ana@ex.com"]["role"], "participant")
        self.assertTrue(found["ana@ex.com"]["suggested"])
        self.assertTrue(found["bob@ex.com"]["suggested"])
        self.assertEqual(found["carol@ex.com"]["role"], "cc")
        self.assertFalse(found["carol@ex.com"]["suggested"])
        self.assertEqual(found["dave@ex.com"]["role"], "mentioned")
        self.assertFalse(found["dave@ex.com"]["suggested"])
        self.assertFalse(found["calendar-notification@google.com"]["suggested"])

    def test_ai_confirmed_participants_narrow_the_suggestion(self):
        thread = [{"sender": "ana@ex.com", "recipients": "bob@ex.com, lista@ex.com", "cc": "carol@ex.com", "body": ""}]
        found = {p["email"]: p["suggested"] for p in candidates(thread, set(), confirmed=["carol@ex.com"])}
        self.assertEqual(found, {"ana@ex.com": True, "carol@ex.com": True, "bob@ex.com": False, "lista@ex.com": False})


class AttachmentReaderTests(unittest.TestCase):
    def office(self, name, xml):
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w") as archive:
            archive.writestr(name, xml)
        return buffer.getvalue()

    def test_docx_and_xlsx_text_is_extracted(self):
        docx = self.office("word/document.xml", "<w:document><w:p><w:t>Reunião dia 10/12 às 15h</w:t></w:p></w:document>")
        self.assertIn("Reunião dia 10/12 às 15h", attachments.office_text(docx, attachments.DOCX))
        xlsx = self.office("xl/sharedStrings.xml", "<sst><si><t>Prazo 20/12</t></si></sst>")
        self.assertIn("Prazo 20/12", attachments.office_text(xlsx, attachments.XLSX))

    def test_report_statuses_and_limits(self):
        pdf = base64.urlsafe_b64encode(b"%PDF-1.4 reuniao").decode()
        message = {"id": "m1", "attachments": [
            {"filename": "pauta.pdf", "mime_type": "application/pdf", "size": 10},
            {"filename": "fotos.zip", "mime_type": "application/zip", "size": 10},
            {"filename": "grande.pdf", "mime_type": "application/pdf", "size": 50 * 1024 * 1024},
            {"filename": "quebrado.docx", "mime_type": attachments.DOCX, "size": 10},
        ]}
        index = {("m1", "pauta.pdf"): {"data": pdf}, ("m1", "quebrado.docx"): {"data": base64.urlsafe_b64encode(b"nada").decode()}}
        parts, report = attachments.prepare_parts(MagicMock(), [message], index)
        status = {item["filename"]: item["status"] for item in report}
        self.assertEqual(status, {"pauta.pdf": "analyzed", "fotos.zip": "unsupported", "grande.pdf": "too_large",
                                  "quebrado.docx": "unreadable"})
        self.assertEqual(parts[1]["inline_data"]["mime_type"], "application/pdf")
        self.assertIn("NÃO confiável", parts[0]["text"])
        with patch.dict(os.environ, {"EUNOMIA_ATTACHMENT_ANALYSIS": "off"}):
            self.assertEqual(attachments.prepare_parts(MagicMock(), [message], index), ([], []))


class ScanOriginTests(TempDatabase):
    def setUp(self):
        super().setUp()
        clock = patch("app.google_integration.datetime", wraps=datetime).start()
        clock.now.return_value = datetime(2026, 11, 5, 15, tzinfo=timezone.utc)
        self.threads = {"atlas": [
            {"id": "first", "thread_id": "atlas", "subject": "Projeto Atlas", "sender": "Ana <ana@ex.com>",
             "recipients": "Bob <bob@ex.com>", "cc": "Carol <carol@ex.com>", "received_at": "2026-11-04T10:00:00-03:00",
             "snippet": "Proponho 10h", "body": "Proponho 10h. Pauta em https://drive.google.com/file/d/abc/view.",
             "attachments": [{"filename": "pauta.pdf", "mime_type": "application/pdf", "size": 20}]},
            {"id": "second", "thread_id": "atlas", "subject": "Re: Projeto Atlas", "sender": "Bob <bob@ex.com>",
             "recipients": "Ana <ana@ex.com>", "cc": "", "received_at": "2026-11-04T11:00:00-03:00",
             "snippet": "Pode ser 11h?", "body": "Pode ser 11h?"},
        ]}

        def fake_load(gmail, since, until, attachment_index=None):
            attachment_index[("first", "pauta.pdf")] = {"data": base64.urlsafe_b64encode(b"%PDF pauta").decode()}
            return self.threads

        patch("app.google_integration.google_credentials", return_value=MagicMock()).start()
        patch("app.google_integration.build").start()
        patch("app.google_integration.load_threads", side_effect=fake_load).start()
        self.model = patch("app.google_integration.generate_structured_response").start()
        lookup = patch("app.google_integration.CalendarLookup").start().return_value
        lookup.matching.return_value = False

    def test_scan_stores_timeline_guests_attachments_and_links(self):
        self.model.return_value = {"records": [{
            "is_event": True, "record_type": "meeting", "title": "Projeto Atlas", "date": "2026-11-08", "time": "11:00",
            "duration_minutes": 60, "description": "", "location": "", "preparation": "", "cancelled": False,
            "origin_message_id": "first", "participants": ["ana@ex.com", "bob@ex.com"], "source_attachment": "pauta.pdf",
            "timeline": [
                {"message_id": "second", "author": "Bob", "action": "counterproposal", "summary": "Sugeriu 11h"},
                {"message_id": "first", "author": "Ana", "action": "proposal", "summary": "Propôs 10h"},
                {"message_id": "inventado", "author": "X", "action": "confirmation", "summary": "não existe"},
            ],
        }]}
        sync_google(date(2026, 11, 1), date(2026, 11, 5))

        prompt_kwargs = self.model.call_args.kwargs
        self.assertEqual(prompt_kwargs["attachments"][1]["inline_data"]["mime_type"], "application/pdf")
        with connect() as connection:
            event = dict(connection.execute("SELECT * FROM events").fetchone())
            stored_email = dict(connection.execute("SELECT * FROM emails WHERE provider_id='first'").fetchone())
        timeline = json.loads(event["timeline_json"])
        self.assertEqual([entry["message_id"] for entry in timeline], ["first", "second"])
        self.assertIn("anexo “pauta.pdf”", event["inferred_fields"])
        guests = {p["email"]: p for p in json.loads(event["participant_candidates_json"])}
        self.assertTrue(guests["ana@ex.com"]["suggested"] and guests["bob@ex.com"]["suggested"])
        self.assertFalse(guests["carol@ex.com"]["suggested"])
        self.assertEqual(json.loads(stored_email["attachments_json"])[0]["analysis"], "analyzed")

        origin = record_origin("events", event["id"])
        self.assertEqual(origin["timeline_source"], "ai")
        self.assertEqual(origin["gmail_url"], "https://mail.google.com/mail/u/0/#all/atlas")
        self.assertEqual(origin["attachments"][0]["filename"], "pauta.pdf")
        self.assertEqual(origin["drive_links"], ["https://drive.google.com/file/d/abc/view"])
        self.assertEqual(origin["timeline"][1]["subject"], "Re: Projeto Atlas")

        client = TestClient(app)
        listed = client.get("/api/events").json()["events"][0]
        self.assertTrue(listed["has_origin"])
        self.assertEqual(client.get(f"/api/events/{event['id']}/origin").json()["gmail_url"], origin["gmail_url"])
        self.assertEqual(client.get(f"/api/events/{uuid4()}/origin").status_code, 404)

    def test_origin_falls_back_to_messages_when_no_ai_timeline(self):
        self.model.return_value = {"records": [{
            "is_event": True, "record_type": "deadline", "title": "Enviar pauta", "date": "2026-11-09", "time": "",
            "duration_minutes": 0, "description": "", "location": "", "preparation": "", "cancelled": False,
            "responsible": "", "deadline_reference": "", "origin_message_id": "first"}]}
        sync_google(date(2026, 11, 1), date(2026, 11, 5))
        with connect() as connection:
            task = connection.execute("SELECT id FROM tasks").fetchone()
        origin = record_origin("tasks", task["id"])
        self.assertEqual(origin["timeline_source"], "messages")
        self.assertEqual([entry["author"] for entry in origin["timeline"]], ["Ana <ana@ex.com>", "Bob <bob@ex.com>"])


class ConfirmWithGuestsTests(TempDatabase):
    def setUp(self):
        super().setUp()
        busy = patch("app.main.busy_in_google", return_value=[])
        busy.start()
        self.addCleanup(busy.stop)
        self.connect_account("a@ex.com")
        self.connect_account("b@ex.com")
        self.client = TestClient(app)
        self.event_id = str(uuid4())
        with connect() as connection:
            connection.execute(
                """INSERT INTO events(id,user_id,title,description,starts_at,ends_at,status,source,updated_at,inbox_email)
                   VALUES (?,'demo','Revisão','', '2031-05-14T10:00:00-03:00','2031-05-14T11:00:00-03:00','pending','email','x','b@ex.com')""",
                (self.event_id,),
            )

    def confirm(self, body, created="gid"):
        with patch("app.main.create_calendar_event", return_value=created) as create:
            response = self.client.patch(f"/api/events/{self.event_id}", json={"status": "confirmed", **body})
        return response, create

    def test_guests_are_sent_only_to_the_origin_account(self):
        response, create = self.confirm({"attendees": ["Mariana@Ex.com", "b@ex.com", "mariana@ex.com", " "]})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(create.call_args.kwargs["account_emails"], ["b@ex.com"])
        self.assertEqual(create.call_args.kwargs["attendees"], ["mariana@ex.com"])
        self.assertEqual(response.json()["invited"], ["mariana@ex.com"])
        with connect() as connection:
            row = connection.execute("SELECT * FROM events WHERE id=?", (self.event_id,)).fetchone()
            link = connection.execute("SELECT account_email FROM event_calendar_links WHERE event_id=?", (self.event_id,)).fetchall()
        self.assertEqual(json.loads(row["attendees_json"]), ["mariana@ex.com"])
        self.assertEqual(row["calendar_account"], "b@ex.com")
        self.assertEqual([item["account_email"] for item in link], ["b@ex.com"])

    def test_chosen_account_and_validation(self):
        response, create = self.confirm({"attendees": ["não-é-email"]})
        self.assertEqual(response.status_code, 422)
        create.assert_not_called()
        response, create = self.confirm({"calendar_account": "c@ex.com"})
        self.assertEqual(response.status_code, 409)
        create.assert_not_called()
        bad = self.client.patch(f"/api/events/{self.event_id}", json={"status": "cancelled", "attendees": ["x@ex.com"]})
        self.assertEqual(bad.status_code, 422)
        response, create = self.confirm({"calendar_account": "A@EX.COM", "attendees": []})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(create.call_args.kwargs["account_emails"], ["a@ex.com"])

    def test_failure_is_reported_without_false_success(self):
        with patch("app.main.create_calendar_event", side_effect=http_error(500)):
            response = self.client.patch(f"/api/events/{self.event_id}", json={"status": "confirmed", "attendees": ["m@ex.com"]})
        self.assertEqual(response.status_code, 502)
        with connect() as connection:
            self.assertEqual(connection.execute("SELECT status FROM events WHERE id=?", (self.event_id,)).fetchone()[0], "pending")


class CalendarWriteTests(TempDatabase):
    def test_create_invites_guests_in_the_chosen_account_only(self):
        self.connect_account("a@ex.com")
        self.connect_account("b@ex.com")
        service = MagicMock()
        service.events.return_value.insert.return_value.execute.return_value = {"id": "new"}
        credentials = MagicMock()
        credentials.has_scopes.return_value = True
        with patch("app.google_integration.google_credentials", return_value=credentials), \
             patch("app.google_integration.build", return_value=service):
            result = create_calendar_event(title="T", description="", starts_at=datetime(2031, 5, 14, 10, tzinfo=timezone.utc),
                                           ends_at=datetime(2031, 5, 14, 11, tzinfo=timezone.utc), location="",
                                           attendees=["X@ex.com", "x@ex.com"], account_emails=["b@ex.com"])
        self.assertEqual(result, "new")
        insert = service.events.return_value.insert
        self.assertEqual(insert.call_count, 1)
        self.assertEqual(insert.call_args.kwargs["sendUpdates"], "all")
        self.assertEqual(insert.call_args.kwargs["body"]["attendees"], [{"email": "x@ex.com"}])

    def test_delete_tolerates_events_already_removed_in_google(self):
        service = MagicMock()
        service.events.return_value.delete.return_value.execute.side_effect = http_error(410)
        with patch("app.google_integration.google_credentials", return_value=MagicMock()), \
             patch("app.google_integration.build", return_value=service):
            delete_calendar_event("gone")
        service.events.return_value.delete.return_value.execute.side_effect = http_error(500)
        with patch("app.google_integration.google_credentials", return_value=MagicMock()), \
             patch("app.google_integration.build", return_value=service):
            with self.assertRaises(HttpError):
                delete_calendar_event("broken")


class ReconcileTests(TempDatabase):
    def setUp(self):
        super().setUp()
        self.connect_account("a@ex.com")
        self.connect_account("b@ex.com")
        patch("app.calendar_sync.google_credentials", return_value=MagicMock()).start()
        self.service = MagicMock()
        patch("app.calendar_sync.build", return_value=self.service).start()

    def add(self, links, pending_action=None):
        event_id = str(uuid4())
        with connect() as connection:
            connection.execute(
                """INSERT INTO events(id,user_id,title,description,starts_at,ends_at,location,status,source,updated_at,provider_id,pending_action)
                   VALUES (?,'demo','Atlas','','2031-05-14T10:00:00-03:00','2031-05-14T11:00:00-03:00','Sala 1','confirmed','manual','x',?,?)""",
                (event_id, links[0][1], pending_action),
            )
            for email, provider in links:
                connection.execute("INSERT INTO event_calendar_links VALUES (?,?,?,'primary')", (event_id, email, provider))
        return event_id

    def row(self, event_id):
        with connect() as connection:
            return connection.execute("SELECT * FROM events WHERE id=?", (event_id,)).fetchone()

    def test_changes_made_in_google_update_eunomia(self):
        event_id = self.add([("a@ex.com", "g1")])
        self.service.events.return_value.get.return_value.execute.return_value = {
            "status": "confirmed", "summary": "Atlas (remarcada)", "location": "Sala 2",
            "start": {"dateTime": "2031-05-15T14:00:00-03:00"}, "end": {"dateTime": "2031-05-15T15:30:00-03:00"},
            "attendees": [{"email": "Ana@ex.com"}, {"email": "a@ex.com", "self": True}]}
        self.assertEqual(reconcile_calendar()["updated"], 1)
        row = self.row(event_id)
        self.assertEqual((row["title"], row["starts_at"], row["location"]), ("Atlas (remarcada)", "2031-05-15T14:00:00-03:00", "Sala 2"))
        self.assertEqual(json.loads(row["attendees_json"]), ["ana@ex.com"])
        with connect() as connection:
            self.assertEqual(connection.execute("SELECT action FROM decision_history WHERE record_id=?", (event_id,)).fetchone()[0], "updated_from_google")
        self.assertEqual(reconcile_calendar()["updated"], 0)  # idempotente

    def test_deletion_in_google_cancels_only_when_no_link_remains(self):
        event_id = self.add([("a@ex.com", "g1"), ("b@ex.com", "g2")])
        alive = {"status": "confirmed", "summary": "Atlas", "location": "Sala 1",
                 "start": {"dateTime": "2031-05-14T10:00:00-03:00"}, "end": {"dateTime": "2031-05-14T11:00:00-03:00"}}
        self.service.events.return_value.get.return_value.execute.side_effect = [http_error(404), alive]
        self.assertEqual(reconcile_calendar()["cancelled"], 0)
        self.assertEqual(self.row(event_id)["status"], "confirmed")
        self.assertEqual(self.row(event_id)["provider_id"], "g2")
        self.service.events.return_value.get.return_value.execute.side_effect = [{"status": "cancelled"}]
        self.assertEqual(reconcile_calendar()["cancelled"], 1)
        self.assertEqual(self.row(event_id)["status"], "cancelled")
        self.assertEqual(TestClient(app).post("/api/calendar/reconcile").status_code, 200)

    def test_items_under_review_and_errors_are_left_untouched(self):
        reviewing = self.add([("a@ex.com", "g1")], pending_action="update")
        other = self.add([("a@ex.com", "g2")])
        self.service.events.return_value.get.return_value.execute.side_effect = [http_error(500)]
        result = reconcile_calendar()
        self.assertEqual((result["checked"], result["errors"], result["cancelled"]), (1, 1, 0))
        self.assertEqual(self.row(reviewing)["status"], "confirmed")
        self.assertEqual(self.row(other)["status"], "confirmed")


class AgendaDedupeTests(TempDatabase):
    def test_same_invite_in_two_accounts_is_listed_once(self):
        self.connect_account("a@ex.com")
        self.connect_account("b@ex.com")
        event = {"id": "e1", "iCalUID": "uid-1@google.com", "summary": "Atlas", "status": "confirmed",
                 "start": {"dateTime": "2031-05-14T10:00:00-03:00"}, "end": {"dateTime": "2031-05-14T11:00:00-03:00"}}

        def service_for(_name, _version, credentials=None):
            service = MagicMock()
            service.calendarList.return_value.list.return_value.execute.return_value = {"items": [{"id": "primary", "primary": True}]}
            service.events.return_value.list.return_value.execute.return_value = {"items": [dict(event, id=str(uuid4()))]}
            return service

        credentials = MagicMock()
        credentials.has_scopes.return_value = True
        with patch("app.calendar_agenda.google_credentials", return_value=credentials), \
             patch("app.calendar_agenda.build", side_effect=service_for):
            page = list_agenda(date(2031, 5, 10))
        self.assertEqual(len(page["events"]), 1)
        self.assertEqual(page["events"][0]["accounts"], ["a@ex.com", "b@ex.com"])


if __name__ == "__main__":
    unittest.main()
