"""EV-05 / EV-07: origem rastreável de uma sugestão (histórico da decisão, e-mail e anexos).

Nada é copiado: os anexos aparecem só com nome/tipo e um link para a conversa no Gmail
(ou o link do Drive citado no e-mail), e o Google aplica as permissões da conta dona.
Os dados vêm apenas do workspace ativo, então contas desconectadas não aparecem.
"""

import json
import re
from urllib.parse import quote

from .db import connect

NAMESPACE = re.compile(r"^google-[0-9a-f]{16}:")


def _conversation(source_ref: str) -> str:
    return source_ref.removeprefix("email-deadline:").split(":item:")[0]


def gmail_thread_url(mailbox: str, thread_id: str) -> str | None:
    if not thread_id:
        return None
    account = f"?authuser={quote(mailbox)}" if mailbox else ""
    return f"https://mail.google.com/mail/u/0/{account}#all/{quote(thread_id)}"


def append_gmail_link(description: str, gmail_url: str | None) -> str:
    description = (description or "").strip()
    if not gmail_url:
        return description
    if gmail_url in description:
        return description
    gmail_line = f"Gmail: {gmail_url}"
    return f"{description}\n\n{gmail_line}" if description else gmail_line


def record_origin(table: str, record_id: str) -> dict | None:
    with connect() as connection:
        row = connection.execute(f"SELECT * FROM {table} WHERE id=? AND user_id='demo'", (record_id,)).fetchone()
        if row is None:
            return None
        conversation = _conversation(row["source_ref"] or "") if row["source"] == "email" else ""
        emails = []
        if conversation:
            emails = [dict(item) for item in connection.execute(
                "SELECT * FROM emails WHERE user_id='demo' AND conversation_id=? ORDER BY received_at",
                (conversation,),
            ).fetchall()]
        if table == "events" and not emails:
            emails = [dict(item) for item in connection.execute(
                """SELECT emails.* FROM emails JOIN email_events ON email_events.email_id = emails.id
                   WHERE email_events.event_id=? ORDER BY emails.received_at""",
                (record_id,),
            ).fetchall()]

    inbox = next(iter(filter(None, (row["inbox_email"] or "").split(","))), "")
    first = emails[0] if emails else {}
    mailbox = first.get("mailbox") or inbox
    thread_id = first.get("gmail_thread_id") or NAMESPACE.sub("", first.get("conversation_id") or conversation)
    url = gmail_thread_url(mailbox, thread_id) if (emails or conversation) else None

    by_id = {item["provider_id"]: item for item in emails}
    timeline = json.loads(row["timeline_json"] or "[]")
    timeline_source = "ai"
    if not timeline:
        timeline_source = "messages"
        timeline = [{"message_id": item["provider_id"], "author": item["sender"], "action": "information",
                     "summary": item["snippet"], "received_at": item["received_at"]} for item in emails]
    for entry in timeline:
        message = by_id.get(entry.get("message_id"))
        entry["subject"] = message["subject"] if message else ""

    attachments, links = [], []
    for item in emails:
        for attachment in json.loads(item.get("attachments_json") or "[]"):
            attachments.append({
                "filename": attachment.get("filename", ""),
                "mime_type": attachment.get("mime_type", ""),
                "size": attachment.get("size", 0),
                "analysis": attachment.get("analysis"),
                "message_id": item["provider_id"],
                "received_at": item["received_at"],
                "sender": item["sender"],
                "url": url,
            })
        for link in json.loads(item.get("links_json") or "[]"):
            if link not in links:
                links.append(link)

    return {
        "record_type": "meeting" if table == "events" else "deadline",
        "gmail_url": url,
        "mailbox": mailbox,
        "timeline": timeline,
        "timeline_source": timeline_source,
        "messages": [{"sender": item["sender"], "received_at": item["received_at"], "subject": item["subject"],
                      "snippet": item["snippet"]} for item in emails],
        "attachments": attachments,
        "drive_links": links,
    }


TASK_NOTES_LIMIT = 8000  # o Google Tasks aceita até 8192 caracteres em notes


def task_notes(task_id: str, description: str) -> str:
    """MEL-07: descrição da tarefa no Google Tasks com o contexto e as referências à origem.

    O Google Tasks não aceita anexos; os arquivos são citados pelo nome e abertos pela conversa
    original no Gmail ou pelo link do Drive, com as permissões da própria conta Google.
    """
    text = (description or "").strip()
    origin = record_origin("tasks", task_id)
    references = []
    if origin:
        if origin.get("gmail_url"):
            references.append(f"Conversa original: {origin['gmail_url']}")
        names = list(dict.fromkeys(item["filename"] for item in origin.get("attachments", []) if item.get("filename")))
        if names:
            references.append("Anexos na conversa: " + ", ".join(names))
        for link in origin.get("drive_links", [])[:5]:
            references.append(f"Documento: {link}")
    if references:
        text = (text + "\n\n" if text else "") + "Referências (EunomIA):\n" + "\n".join(references)
    return text[:TASK_NOTES_LIMIT]
