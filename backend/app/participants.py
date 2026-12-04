"""EV-02: identifica convidados prováveis de uma conversa sem convidar a thread inteira."""

import re
from email.utils import getaddresses

EMAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)*\.[A-Za-z]{2,}")
AUTOMATED = re.compile(r"(?:^|[._-])(?:no-?reply|do-?not-?reply|mailer-daemon|notifications?|calendar-notification)(?:[._-]|@)", re.I)
RANK = {"participant": 3, "cc": 2, "mentioned": 1}
LABEL = {"participant": "Participou da conversa", "cc": "Em cópia", "mentioned": "Apenas mencionado"}
VALID_EMAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def valid_email(value: str) -> bool:
    return bool(VALID_EMAIL.match(str(value or "").strip()))


def _addresses(header: str):
    for name, address in getaddresses([str(header or "")]):
        address = address.strip().casefold()
        if EMAIL.fullmatch(address):
            yield name.strip().strip('"'), address


def candidates(messages: list[dict], own_emails: set[str], confirmed: list[str] | None = None) -> list[dict]:
    """Lista ordenada de pessoas da conversa com o papel de cada uma.

    - participant: escreveu na conversa ou estava em "Para";
    - cc: só apareceu em cópia;
    - mentioned: só citada no corpo.

    Quando a IA confirma os participantes da reunião, só eles e quem escreveu na conversa são
    sugeridos; sem essa confirmação, são sugeridos remetentes e destinatários diretos.
    As contas do próprio usuário e endereços automáticos nunca são sugeridos.
    """
    own = {email.casefold() for email in own_emails}
    confirmed_set = {email.casefold() for email in (confirmed or [])}
    people: dict[str, dict] = {}

    def add(address: str, name: str, role: str, wrote: bool = False):
        if address in own:
            return
        current = people.get(address)
        if current is None:
            people[address] = {"email": address, "name": name, "role": role, "wrote": wrote}
            return
        current["wrote"] = current["wrote"] or wrote
        if RANK[role] > RANK[current["role"]]:
            current["role"] = role
        if name and not current["name"]:
            current["name"] = name

    for message in messages:
        for name, address in _addresses(message.get("sender")):
            add(address, name, "participant", wrote=True)
        for name, address in _addresses(message.get("recipients")):
            add(address, name, "participant")
        for name, address in _addresses(message.get("cc")):
            add(address, name, "cc")
        for address in EMAIL.findall(str(message.get("body") or "")):
            add(address.casefold(), "", "mentioned")

    result = []
    for person in people.values():
        automated = bool(AUTOMATED.search(person["email"]))
        if confirmed_set:
            # A IA identificou quem participa da reunião: sugere essas pessoas e quem escreveu na conversa.
            effective = person["email"] in confirmed_set or person.pop("wrote")
        else:
            effective = person.pop("wrote") or person["role"] == "participant"
        person.pop("wrote", None)
        person["suggested"] = not automated and effective
        person["reason"] = LABEL[person["role"]]
        result.append(person)
    result.sort(key=lambda p: (not p["suggested"], -RANK[p["role"]], p["email"]))
    return result
