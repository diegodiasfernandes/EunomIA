import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from fastapi.testclient import TestClient

from app.db import connect, initialize_database
from app.main import app


def parsed(intent, **fields):
    base = {"intent": intent, "title": "", "description": "", "date": "", "time": "", "duration_minutes": 0,
            "participants": [], "participants_changed": False, "responsible": "", "deadline_reference": "",
            "range_start": "", "range_end": "", "event_refs": []}
    base.update(fields)
    return base


class ChatEngineTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        env = patch.dict(os.environ, {"DATABASE_PATH": str(Path(self.temp.name) / "chat.sqlite")})
        env.start()
        self.addCleanup(env.stop)
        initialize_database()
        self.client = TestClient(app)
        busy = patch("app.features.chat_engine.busy_in_google", return_value=[])
        self.busy = busy.start()
        self.addCleanup(busy.stop)
        agenda = patch("app.calendar_agenda.list_agenda", return_value={"events": []})
        self.agenda = agenda.start()
        self.addCleanup(agenda.stop)
        self.session = None

    def say(self, text, interpretation):
        with patch("app.features.chat_engine.interpret", return_value=interpretation) as interpret:
            response = self.client.post("/api/chat", json={"message": text, "session_id": self.session})
        self.assertEqual(response.status_code, 200, response.text)
        body = response.json()
        self.session = body["session_id"]
        self.last_context = interpret.call_args.args[1]
        return body

    def add_event(self, title, start, end, status="confirmed"):
        event_id = str(uuid4())
        with connect() as connection:
            connection.execute(
                """INSERT INTO events(id,user_id,title,description,starts_at,ends_at,status,source,updated_at,provider_id)
                   VALUES (?,'demo',?,'',?,?,?,'manual','2031-01-01',?)""",
                (event_id, title, start, end, status, "gid-" + event_id if status == "confirmed" else None),
            )
        return event_id

    def event(self, event_id):
        with connect() as connection:
            return connection.execute("SELECT * FROM events WHERE id=?", (event_id,)).fetchone()

    def test_guided_creation_asks_one_thing_at_a_time_and_never_duplicates(self):
        mariana = [{"name": "Mariana", "email": ""}]
        first = self.say("Quero marcar uma reunião com a Mariana", parsed("create_meeting", participants=mariana))
        self.assertIn("objetivo ou contexto", first["reply"])
        self.assertIsNone(first["action"])

        second = self.say("Alinhamento do projeto", parsed(
            "provide_details", title="Alinhamento do projeto", description="Alinhar o andamento do projeto",
            participants=mariana))
        # Dia e horário são pedidos juntos (perguntas agrupadas); a duração vem na mesma resposta, se o usuário souber.
        self.assertEqual(second["reply"], "Para qual dia e horário? Se já souber, diga também a duração.")

        third = self.say("Quarta-feira", parsed("provide_details", date="2031-05-14", participants=mariana))
        self.assertEqual(third["reply"], "Qual horário e duração você prefere?")

        fourth = self.say("Às 15h, por uma hora", parsed("provide_details", time="15:00", duration_minutes=60, participants=mariana))
        self.assertEqual(self.last_context["draft"]["date"], "2031-05-14")  # memória do rascunho entre mensagens
        self.assertEqual([m["text"] for m in self.last_context["recent"]][-2:], ["Quarta-feira", "Qual horário e duração você prefere?"])
        self.assertIn("e-mail de Mariana", fourth["reply"])

        fifth = self.say("mariana@exemplo.com", parsed(
            "provide_details", participants=[{"name": "Mariana", "email": "mariana@exemplo.com"}], participants_changed=True))
        self.assertEqual(fifth["action"], "record_confirmation_required")
        self.assertEqual(fifth["record"]["participants"], ["mariana@exemplo.com"])
        self.assertEqual(fifth["record"]["title"], "Alinhamento do projeto")
        self.assertEqual(fifth["record"]["description"], "Alinhar o andamento do projeto")
        self.assertEqual(fifth["record"]["starts_at"], "2031-05-14T15:00:00-03:00")
        self.assertIn("nenhum conflito", fifth["reply"])
        draft_id = fifth["record"]["id"]

        corrected = self.say("na verdade às 16h", parsed("provide_details", time="16:00"))
        self.assertEqual(corrected["record"]["id"], draft_id)
        self.assertEqual(corrected["record"]["starts_at"], "2031-05-14T16:00:00-03:00")

        added = self.say("pode criar", parsed("confirm"))
        self.assertEqual(added["action"], "record_added")
        stored = self.event(draft_id)
        self.assertEqual(stored["status"], "pending")
        self.assertIn("mariana@exemplo.com", stored["participant_candidates_json"])

        moved = self.say("muda pra 17h", parsed("provide_details", time="17:00"))
        self.assertEqual(moved["action"], "record_updated")
        events = [e for e in self.client.get("/api/events").json()["events"] if e["title"] == "Alinhamento do projeto"]
        self.assertEqual(len(events), 1)
        self.assertEqual(events[0]["starts_at"], "2031-05-14T17:00:00-03:00")
        self.assertEqual(events[0]["participant_candidates"][0]["email"], "mariana@exemplo.com")

    def test_session_is_persisted_and_isolated_by_connected_accounts(self):
        self.say("Marcar reunião de planejamento", parsed("create_meeting", title="Planejamento"))
        history = self.client.get(f"/api/chat/{self.session}").json()
        self.assertEqual([m["role"] for m in history["messages"]], ["user", "assistant"])
        self.assertFalse(history["new_session"])

        with connect() as connection:
            connection.execute("UPDATE chat_sessions SET scope='outra-conta' WHERE id=?", (self.session,))
        previous = self.session
        body = self.say("oi", parsed("provide_details", date="2031-05-14"))
        self.assertTrue(body["new_session"])
        self.assertNotEqual(body["session_id"], previous)
        self.assertIsNone(self.last_context["draft"])

    def test_chat_sessions_lists_sessions_in_the_active_account_scope(self):
        session_id = str(uuid4())
        with connect() as connection:
            connection.execute(
                "INSERT INTO chat_sessions(id, scope, summary, updated_at) VALUES (?, ?, ?, ?)",
                (session_id, "offline", "", "2031-01-01T00:00:00"),
            )
            connection.execute(
                "INSERT INTO chat_messages(session_id, role, text, created_at) VALUES (?, ?, ?, ?)",
                (session_id, "user", "Planejar a semana", "2031-01-01T00:00:00"),
            )

        response = self.client.get("/api/chat/sessions")

        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["sessions"], [{
            "id": session_id,
            "title": "Planejar a semana",
            "updated_at": "2031-01-01T00:00:00",
        }])

    def test_context_keeps_last_15_messages(self):
        # A primeira resposta também é simulada: o teste não pode depender de GEMINI_API_KEY nem da rede.
        with patch("app.features.chat_engine.generate_natural_response", return_value="Olá!"):
            self.say("Primeira mensagem", parsed("smalltalk"))

        for index in range(1, 20):
            role = "Usuário" if index % 2 else "EunomIA"
            with connect() as connection:
                connection.execute(
                    "INSERT INTO chat_messages(session_id, role, text, payload_json, created_at) "
                    "VALUES (?,?,?,?,?)",
                    (self.session, "user" if role == "Usuário" else "assistant",
                     f"Mensagem {index}", "{}", "2031-01-01"),
                )

        with patch("app.features.chat_engine.generate_natural_response", return_value="Posso ajudar com sua agenda."):
            body = self.say("Mensagem atual", parsed("smalltalk"))
        self.assertEqual(body["reply"], "Posso ajudar com sua agenda.")
        recent = self.last_context["recent"]
        self.assertLessEqual(len(recent), 15)
        self.assertNotIn("Mensagem atual", [message["text"] for message in recent])

    def test_active_draft_keeps_details_when_interpreter_misclassifies_as_agenda(self):
        first = self.say(
            "Quero criar uma reunião com Pedro",
            parsed("create_meeting", title="Code review", description="Revisar as alterações do código",
                   participants=[{"name": "Pedro", "email": ""}]),
        )
        self.assertIn("Para qual dia", first["reply"])

        tomorrow = self.say("amanhã", parsed("query_agenda", date="2031-05-14"))
        self.assertIsNone(tomorrow["action"])
        self.assertIn("horário", tomorrow["reply"])

        confirm = self.say("às 15h, por uma hora", parsed(
            "provide_details", time="15:00", duration_minutes=60,
            participants=[{"name": "Pedro", "email": "pedro@exemplo.com"}],
        ))
        self.assertIn("Resumo", confirm["reply"])

    def test_summary_reports_local_conflicts_and_google_failures(self):
        self.add_event("Comitê", "2031-05-14T10:30:00-03:00", "2031-05-14T11:30:00-03:00")
        self.busy.side_effect = RuntimeError("offline")
        body = self.say("reunião com o time dia 14/05/2031 às 10h por 1h", parsed(
            "create_meeting", title="Time", date="2031-05-14", time="10:00", duration_minutes=60))
        self.assertIn("conflita com Comitê", body["reply"])
        self.assertIn("Não consegui consultar o Google Agenda", body["reply"])
        self.assertTrue(body["record"]["conflict"])

    def test_cancel_by_reference_requires_explicit_confirmation(self):
        first = self.add_event("Reunião A", "2031-05-14T10:00:00-03:00", "2031-05-14T11:00:00-03:00")
        second = self.add_event("Reunião B", "2031-05-14T14:00:00-03:00", "2031-05-14T15:00:00-03:00")
        listed = self.say("o que tenho dia 14/05/2031?", parsed("query_agenda", range_start="2031-05-14", range_end="2031-05-14"))
        self.assertEqual(listed["action"], "agenda")
        self.assertIn("2 compromissos", listed["reply"])
        self.assertIn("Reunião A", listed["reply"])

        proposal = self.say("cancela os dois", parsed("cancel_events", event_refs=[first, second]))
        self.assertEqual(proposal["action"], "cancel_confirmation_required")
        self.assertEqual({e["ref"] for e in proposal["events"]}, {first, second})
        typed = self.say("sim", parsed("confirm"))
        self.assertIn("Confirmar cancelamento", typed["reply"])
        self.assertEqual(self.event(first)["status"], "confirmed")
        self.assertEqual(self.event(second)["status"], "confirmed")

        note = self.client.post(f"/api/chat/{self.session}/notes", json={"text": "Cancelado: Reunião A e Reunião B."})
        self.assertEqual(note.status_code, 201)

    def test_rescheduling_a_confirmed_meeting_goes_to_approvals(self):
        event_id = self.add_event("Revisão", "2031-05-14T10:00:00-03:00", "2031-05-14T11:00:00-03:00")
        body = self.say("passa a revisão para as 16h", parsed("reschedule_event", event_refs=[event_id], time="16:00"))
        self.assertEqual(body["action"], "change_staged")
        stored = self.event(event_id)
        self.assertEqual(stored["pending_action"], "update")
        self.assertEqual(stored["starts_at"], "2031-05-14T10:00:00-03:00")
        self.assertIn("2031-05-14T16:00:00-03:00", stored["pending_payload"])

        with patch("app.main.update_calendar_event") as update:
            confirmed = self.client.patch(f"/api/events/{event_id}", json={"status": "confirmed"})
        self.assertEqual(confirmed.status_code, 200)
        update.assert_called_once()
        self.assertEqual(self.event(event_id)["starts_at"], "2031-05-14T16:00:00-03:00")

    def test_deadline_without_date_asks_once_and_can_be_confirmed(self):
        first = self.say("preciso entregar o relatório", parsed("create_deadline", title="Entregar relatório"))
        self.assertIn("Até quando", first["reply"])
        summary = self.say("sem prazo", parsed("provide_details"))
        self.assertEqual(summary["action"], "record_confirmation_required")
        self.assertEqual(summary["record_type"], "deadline")
        added = self.say("ok, pode registrar", parsed("confirm"))
        self.assertEqual(added["action"], "record_added")
        tasks = self.client.get("/api/dashboard").json()["tasks"]
        self.assertIn("Entregar relatório", [task["title"] for task in tasks])

    def test_smalltalk_uses_natural_reply_without_actions(self):
        with patch("app.features.chat_engine.generate_natural_response", return_value="Posso ajudar com sua agenda.") as natural:
            body = self.say("como você funciona?", parsed("smalltalk"))
        self.assertEqual(body["reply"], "Posso ajudar com sua agenda.")
        self.assertIsNone(body["action"])
        self.assertIn("NÃO executa nenhuma ação", natural.call_args.args[0])

    def test_invalid_interpretation_and_blank_message_are_errors(self):
        self.assertEqual(self.client.post("/api/chat", json={"message": "   "}).status_code, 422)
        with patch("app.features.chat_engine.generate_structured_response", return_value={"intent": "x"}):
            response = self.client.post("/api/chat", json={"message": "oi"})
        self.assertEqual(response.status_code, 502)

    def test_past_times_are_never_proposed(self):
        body = self.say("reunião ontem às 10h", parsed("create_meeting", title="Atrasada", date="2020-01-01", time="10:00", duration_minutes=30))
        self.assertIsNone(body["action"])
        self.assertIn("já passou", body["reply"])


if __name__ == "__main__":
    unittest.main()
