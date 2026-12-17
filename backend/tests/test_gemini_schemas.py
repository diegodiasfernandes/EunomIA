"""Os testes simulam o Gemini, então um schema que a API real recusa passaria despercebido.

A API responde HTTP 400 ao pedido inteiro quando o responseSchema tem, por exemplo, uma opção de enum vazia
("enum[0]: cannot be empty") — foi o que quebrou todas as mensagens do chat. Estes testes conferem, sem rede,
as regras do formato de schema do Gemini em todos os schemas enviados a ele.
"""
import unittest

from app import google_integration
from app.features import chat_engine, intent_detection, productivity

TYPES = {"STRING", "NUMBER", "INTEGER", "BOOLEAN", "ARRAY", "OBJECT"}
SCHEMAS = {
    "chat": chat_engine.CHAT_SCHEMA,
    "dialogue": chat_engine.DIALOGUE_SCHEMA,
    "intent_detection": intent_detection.EVENT_SCHEMA,
    "search_answer": productivity.SEARCH_ANSWER_SCHEMA,
    "delegation": productivity.DELEGATION_SCHEMA,
    "email_event": google_integration.EMAIL_EVENT_SCHEMA,
    "thread": google_integration.THREAD_SCHEMA,
}


def problems(schema, path="$"):
    found = []
    if not isinstance(schema, dict):
        return [f"{path}: schema não é um objeto"]
    kind = schema.get("type")
    if kind not in TYPES:
        found.append(f"{path}: tipo {kind!r} não suportado")
    if "enum" in schema:
        values = schema["enum"]
        if kind != "STRING":
            found.append(f"{path}: enum só é aceito em STRING")
        if not isinstance(values, list) or not values:
            found.append(f"{path}: enum precisa de ao menos uma opção")
        else:
            found += [f"{path}.enum[{index}]: opção vazia ou não textual ({value!r})"
                      for index, value in enumerate(values) if not isinstance(value, str) or not value]
            if len(set(values)) != len(values):
                found.append(f"{path}: enum com opções repetidas")
    if kind == "OBJECT":
        properties = schema.get("properties")
        if not isinstance(properties, dict) or not properties:
            found.append(f"{path}: OBJECT precisa de properties")
            properties = {}
        missing = [name for name in schema.get("required", []) if name not in properties]
        if missing:
            found.append(f"{path}: required cita campos inexistentes {missing}")
        for name, child in properties.items():
            found += problems(child, f"{path}.{name}")
    if kind == "ARRAY":
        if "items" not in schema:
            found.append(f"{path}: ARRAY precisa de items")
        else:
            found += problems(schema["items"], f"{path}[]")
    return found


class GeminiSchemaTests(unittest.TestCase):
    def test_every_schema_sent_to_gemini_follows_the_api_rules(self):
        for name, schema in SCHEMAS.items():
            with self.subTest(schema=name):
                self.assertEqual(problems(schema), [])

    def test_optional_chat_fields_have_no_empty_choice(self):
        # O "vazio" desses campos é a ausência do campo; o código lê tudo com _text(parsed.get(...)).
        for field in ("selector", "status_filter", "record_type", "time_window", "recurrence"):
            with self.subTest(field=field):
                self.assertNotIn("", chat_engine.CHAT_SCHEMA["properties"][field]["enum"])
                self.assertNotIn(field, chat_engine.CHAT_SCHEMA["required"])

    def test_checker_catches_the_original_failure(self):
        self.assertTrue(problems({"type": "OBJECT", "properties": {"x": {"type": "STRING", "enum": ["", "a"]}}}))


if __name__ == "__main__":
    unittest.main()
