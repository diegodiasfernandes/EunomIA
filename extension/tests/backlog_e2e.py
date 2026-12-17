"""Teste ponta a ponta do backlog de evolução (EV-01 a EV-11) no navegador.

Sobe a API real (FastAPI + SQLite temporário) e o painel gerado em `extension/dist` num Chrome
headless. Só as fronteiras externas são simuladas, de forma determinística: Gemini (interpretação
do chat), Google Calendar (criação, exclusão, leitura) e a lista de agenda. Nenhuma conta real é usada.

Uso (na raiz, depois de `npm run build` em extension):
    backend\\.venv\\Scripts\\python.exe extension\\tests\\backlog_e2e.py
"""

import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
from datetime import datetime, timedelta
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import MagicMock, patch
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[2]
DIST = ROOT / "extension" / "dist"
sys.path.insert(0, str(ROOT / "backend"))
workdir = tempfile.TemporaryDirectory(prefix="eunomia-e2e-")
os.environ["DATABASE_PATH"] = str(Path(workdir.name) / "e2e.sqlite")
os.environ["USER_TIMEZONE"] = "America/Sao_Paulo"
os.environ.pop("GEMINI_API_KEY", None)

import uvicorn  # noqa: E402
from googleapiclient.errors import HttpError  # noqa: E402

from app.db import connect, initialize_database  # noqa: E402
from app.google_integration import SCOPES  # noqa: E402
from app.main import app  # noqa: E402

TZ = ZoneInfo("America/Sao_Paulo")
today = datetime.now(TZ).date()
DAY = today + timedelta(days=7)
DAY_A = today + timedelta(days=3)
log = {"created": [], "deleted": [], "fail_next_create": True, "analyzed": []}


def at(day, hour, minute=0):
    return datetime(day.year, day.month, day.day, hour, minute, tzinfo=TZ).isoformat()


def seed():
    initialize_database()
    credentials = json.dumps({"token": "t", "refresh_token": "r", "client_id": "c", "client_secret": "s", "scopes": SCOPES})
    with connect() as db:
        for table in ("email_events", "emails", "tasks", "events", "decision_history"):
            db.execute(f"DELETE FROM {table}")
        for email, name in (("a@ex.com", "Conta A"), ("b@ex.com", "Conta B")):
            db.execute("INSERT INTO integrations(name,credentials_json,account_email,account_name,connection_id) VALUES (?,?,?,?,?)",
                       ("google:" + email, credentials, email, name, "conn-" + email))
        candidates = [
            {"email": "mariana@exemplo.com", "name": "Mariana", "role": "participant", "suggested": True, "reason": "Participou da conversa"},
            {"email": "carolina@exemplo.com", "name": "Carolina", "role": "participant", "suggested": True, "reason": "Participou da conversa"},
            {"email": "chefe@exemplo.com", "name": "Chefe", "role": "cc", "suggested": False, "reason": "Em cópia"},
        ]
        conversation = "google-0123456789abcdef:thr1"
        timeline = [
            {"message_id": conversation[:24] + "m1", "author": "Mariana <mariana@exemplo.com>", "action": "proposal", "summary": "Propôs 10h para revisar os requisitos.", "received_at": at(today, 9)},
            {"message_id": conversation[:24] + "m2", "author": "Carolina <carolina@exemplo.com>", "action": "counterproposal", "summary": "Informou indisponibilidade às 10h e sugeriu 15h.", "received_at": at(today, 10)},
            {"message_id": conversation[:24] + "m3", "author": "Mariana <mariana@exemplo.com>", "action": "confirmation", "summary": "Confirmou 15h–16h.", "received_at": at(today, 11)},
        ]
        db.execute(
            """INSERT INTO events(id,user_id,source_ref,title,description,starts_at,ends_at,status,source,updated_at,
               inbox_email,sender,participant_candidates_json,timeline_json,inferred_fields)
               VALUES ('11111111-1111-4111-8111-111111111111','demo',?,?,'',?,?,'pending','email','x','b@ex.com',
               'Mariana <mariana@exemplo.com>, Carolina <carolina@exemplo.com>',?,?,?)""",
            (conversation, "Revisão de requisitos — Projeto Atlas", at(DAY, 15), at(DAY, 16),
             json.dumps(candidates), json.dumps(timeline),
             json.dumps(["Informação obtida do anexo “pauta.pdf”; confira o arquivo na origem."])),
        )
        for index, entry in enumerate(timeline):
            db.execute(
                """INSERT INTO emails(id,user_id,provider_id,conversation_id,subject,sender,received_at,snippet,
                   gmail_message_id,gmail_thread_id,mailbox,attachments_json,links_json) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (f"mail-{index}", "demo", entry["message_id"], conversation, "Revisão de requisitos", entry["author"],
                 entry["received_at"], entry["summary"], f"m{index + 1}", "thr1", "b@ex.com",
                 json.dumps([{"filename": "pauta.pdf", "mime_type": "application/pdf", "size": 2048, "analysis": "analyzed"},
                             {"filename": "image001.png", "mime_type": "image/png", "size": 3100, "inline": True,
                              "analysis": "embedded_image"}] if index == 0 else []),
                 json.dumps(["https://drive.google.com/file/d/pauta/view"] if index == 0 else [])),
            )
        db.execute(
            """INSERT INTO events(id,user_id,title,description,starts_at,ends_at,location,status,source,updated_at,provider_id,calendar_account)
               VALUES ('22222222-2222-4222-8222-222222222222','demo','Reunião A','',?,?,'Sala 1','confirmed','manual','x','gA','a@ex.com')""",
            (at(DAY_A, 10), at(DAY_A, 11)),
        )
        db.execute("INSERT INTO event_calendar_links VALUES ('22222222-2222-4222-8222-222222222222','a@ex.com','gA','primary')")


# ------------------------------------------------------------------ fronteiras simuladas

def fake_rescan(since, until, account_email=None, **kwargs):
    """Varredura do dia da mensagem após o pedido: a imagem pedida passa a ser enviada para análise."""
    with connect() as db:
        for request in db.execute("SELECT message_id, filename FROM attachment_requests").fetchall():
            log["analyzed"].append({"message_id": request["message_id"], "filename": request["filename"],
                                    "since": since.isoformat(), "account": account_email})
            row = db.execute("SELECT attachments_json FROM emails WHERE provider_id=?", (request["message_id"],)).fetchone()
            items = json.loads(row["attachments_json"])
            for item in items:
                if item["filename"] == request["filename"]:
                    item["analysis"] = "analyzed"
            db.execute("UPDATE emails SET attachments_json=? WHERE provider_id=?", (json.dumps(items), request["message_id"]))
    return {"emails": 1, "threads": 1, "email_threads_with_events": 0, "pending_items": 0, "skipped": {}}


def fake_create(**kwargs):
    if log["fail_next_create"]:
        log["fail_next_create"] = False
        raise HttpError(MagicMock(status=500, reason="erro simulado"), b"{}")
    log["created"].append({k: v for k, v in kwargs.items() if k in {"title", "attendees", "account_emails"}})
    return f"gid-{len(log['created'])}"


def fake_delete(provider_id, calendar_id="primary", account_email=None):
    log["deleted"].append({"provider_id": provider_id, "account_email": account_email})


def remote_event(calendarId, eventId):  # noqa: N803 - assinatura da API do Google
    request = MagicMock()
    with connect() as db:
        row = db.execute("""SELECT events.* FROM events JOIN event_calendar_links l ON l.event_id = events.id
                            WHERE l.provider_id=?""", (eventId,)).fetchone()
    if row is None:
        request.execute.side_effect = HttpError(MagicMock(status=404, reason="not found"), b"{}")
        return request
    title = row["title"]
    if eventId == "gA" and "remarcada" not in title:
        title = "Reunião A (remarcada no Google)"  # alteração feita direto no Google (EV-04)
    request.execute.return_value = {"status": "confirmed", "summary": title, "location": row["location"],
                                    "start": {"dateTime": row["starts_at"]}, "end": {"dateTime": row["ends_at"]}}
    return request


calendar_service = MagicMock()
calendar_service.events.return_value.get.side_effect = remote_event


def fake_agenda(start_day=None):
    def event(key, title, accounts, hour):
        return {"id": key, "google_event_id": key, "local_id": None, "origin": "google", "title": title, "description": "",
                "starts_at": at(DAY, hour), "ends_at": at(DAY, hour + 1), "all_day": False, "duration_minutes": 60,
                "location": "", "calendar_id": "primary", "calendar_name": "Principal", "time_zone": "America/Sao_Paulo",
                "url": None, "account_email": accounts[0], "accounts": accounts}
    return {"events": [event("x1", "Só da conta A", ["a@ex.com"], 8), event("x2", "Só da conta B", ["b@ex.com"], 9),
                       event("x3", "Daily compartilhada", ["a@ex.com", "b@ex.com"], 10)],
            "from_date": DAY.isoformat(), "next_from": (DAY + timedelta(days=90)).isoformat(), "warnings": []}


def parsed(intent, **fields):
    base = {"intent": intent, "title": "", "description": "", "date": "", "time": "", "duration_minutes": 0,
            "participants": [], "participants_changed": False, "responsible": "", "deadline_reference": "",
            "range_start": "", "range_end": "", "event_refs": []}
    return {**base, **fields}


def fake_interpret(message, context):
    """Interpretação determinística no lugar do Gemini; as decisões continuam no backend real."""
    text = message.casefold()
    if "marcar uma reunião com a mariana" in text:
        return parsed("create_meeting", participants=[{"name": "Mariana", "email": ""}])
    if "alinhamento do projeto" in text:
        # Resposta à pergunta de objetivo: vira a descrição da reunião.
        return parsed("provide_details", description="Alinhamento do projeto", participants=[{"name": "Mariana", "email": ""}])
    if text.startswith("quarta"):
        return parsed("provide_details", date=DAY.isoformat())
    if "15h, por uma hora" in text:
        return parsed("provide_details", time="15:00", duration_minutes=60)
    if "@" in text:
        return parsed("provide_details", participants=[{"name": "Mariana", "email": message.strip()}], participants_changed=True)
    if "na verdade às 16h" in text:
        return parsed("provide_details", time="16:00")
    if "pode criar" in text:
        return parsed("confirm")
    if "o que tenho" in text:
        return parsed("query_agenda", range_start=DAY_A.isoformat(), range_end=DAY_A.isoformat())
    if "cancela a reunião a" in text:
        ref = next(item["ref"] for item in context["referenced"] if item["title"].startswith("Reunião A"))
        return parsed("cancel_events", event_refs=[ref])
    return parsed("smalltalk")


# ------------------------------------------------------------------ roteiro no navegador

SCRIPT = r"""
const originalOpen=XMLHttpRequest.prototype.open;
XMLHttpRequest.prototype.open=function(method,url,...rest){
 const target=new URL(String(url),location.href);
 const mocked=target.pathname.startsWith('/api/')?location.origin+'/proxy'+target.pathname+target.search:String(url);
 return originalOpen.call(this,method,mocked,...rest);
};
window.addEventListener('load',async()=>{
 const pause=(ms=100)=>new Promise(r=>setTimeout(r,ms));
 const check=(v,m)=>{if(!v)throw new Error(m)};
 const wait=async(f,m='UI wait timed out')=>{for(let i=0;i<150;i++){try{if(f())return f()}catch{} await pause()}throw new Error(m)};
 const has=t=>document.body.textContent.includes(t);
 const button=(t,root=document)=>{const all=[...root.querySelectorAll('button')];return all.find(b=>b.textContent.trim().startsWith(t))||all.find(b=>b.textContent.includes(t))};
 const click=(el,m)=>{if(!el)throw new Error('Não encontrado: '+m);el.click()};
 const tab=t=>[...document.querySelectorAll('[role="tab"]')].find(b=>b.textContent.includes(t));
 const stats=()=>fetch('/stats').then(r=>r.json());
 const setValue=(el,v)=>{const proto=el.tagName==='TEXTAREA'?HTMLTextAreaElement.prototype:HTMLInputElement.prototype;Object.getOwnPropertyDescriptor(proto,'value').set.call(el,v);el.dispatchEvent(new Event('input',{bubbles:true}))};
 const steps=[];
 const done=(text)=>{const r=document.createElement('pre');r.id='ui-check';r.textContent=text;document.body.append(r)};
 const say=async(text,expect)=>{
   const box=document.querySelector('textarea'); setValue(box,text); await pause(50);
   document.querySelector('[aria-label="Enviar mensagem"]').click();
   await wait(()=>has(expect),'Resposta não chegou: '+expect);
 };
 try{
  if(sessionStorage.getItem('phase')==='restore'){
   (await wait(()=>tab('Conversa'),'Painel não recarregou')).click();
   await wait(()=>has('Quero marcar uma reunião com a Mariana')&&has('Cancelado:'),'Conversa não foi restaurada');
   check(has('Versão anterior deste rascunho'),'Cartões antigos voltaram acionáveis');
   steps.push('EV-08 restauração da conversa após recarregar');
   done('PASS: '+JSON.parse(sessionStorage.getItem('steps')).concat(steps).join(' | '));
   return;
  }
  await wait(()=>has('a@ex.com'),'Painel não carregou');
  await wait(()=>has('Sincronizado com o Google Agenda'),'EV-04 sem aviso de sincronização');
  steps.push('EV-04 alteração feita no Google refletida');

  tab('Aprovações').click();
  await wait(()=>has('Revisão de requisitos'),'Pendência não apareceu');
  button('Revisão de requisitos').click();
  await wait(()=>button('Origem da sugestão'));
  button('Origem da sugestão').click();
  await wait(()=>has('Mariana propôs')&&has('Carolina sugeriu outra opção')&&has('Mariana confirmou'),'EV-05 linha do tempo ausente');
  const gmail=[...document.querySelectorAll('a')].find(a=>a.textContent.includes('Abrir conversa original no Gmail'));
  check(gmail&&gmail.href.includes('#all/thr1')&&gmail.href.includes('authuser=b%40ex.com'),'EV-05 link do Gmail incorreto: '+gmail?.href);
  check(has('pauta.pdf')&&has('Conteúdo enviado para análise'),'EV-07 anexo ausente');
  check(has('image001.png')&&has('Imagem decorativa do corpo'),'Imagem decorativa sem status próprio');
  const analyzeButton=button('Analisar este anexo');
  check(analyzeButton,'Imagem não analisada sem opção de análise');
  analyzeButton.click();
  await wait(()=>has('“image001.png” enviado para análise'),'Análise a pedido não informada');
  await wait(()=>!has('Imagem decorativa do corpo')&&has('image001.png'),'Status da imagem não atualizado');
  check((await stats()).analyzed?.[0]?.filename==='image001.png','Pedido de análise não chegou à API');
  check([...document.querySelectorAll('a')].some(a=>a.href==='https://drive.google.com/file/d/pauta/view'),'EV-07 link do Drive ausente');
  check(has('anexo “pauta.pdf”'),'EV-06 origem do dado em anexo ausente');
  steps.push('EV-05 histórico + link Gmail','EV-06/07 anexo e Drive no detalhe','Imagem do corpo analisada a pedido');

  const sheet=document.querySelector('#detail-title').closest('section');
  button('Adicionar ao Calendar',sheet).click();
  const dialog=()=>document.querySelector('[aria-labelledby="confirm-meeting-title"]');
  await wait(dialog,'EV-03 modal não abriu');
  const box=email=>[...dialog().querySelectorAll('label')].find(l=>l.textContent.includes(email))?.querySelector('input');
  check(box('mariana@exemplo.com').checked&&box('carolina@exemplo.com').checked,'EV-02 participantes não sugeridos');
  check(!box('chefe@exemplo.com').checked,'EV-02 pessoa em cópia marcada por padrão');
  check(dialog().querySelector('select').value==='b@ex.com','EV-01 conta de origem não selecionada');
  button('Voltar',dialog()).click();
  await wait(()=>!dialog());
  check((await stats()).created.length===0,'Voltar criou evento');
  steps.push('EV-02 convidados por papel','EV-03 voltar sem criar');

  button('Adicionar ao Calendar',sheet).click();
  await wait(dialog);
  setValue(dialog().querySelector('#guest-email'),'email-invalido'); await pause(50);
  dialog().querySelector('form button[type="submit"]').click();
  await wait(()=>dialog().textContent.includes('Digite um e-mail válido'));
  setValue(dialog().querySelector('#guest-email'),'novo@ex.com'); await pause(50);
  dialog().querySelector('form button[type="submit"]').click();
  await wait(()=>box('novo@ex.com')?.checked,'E-mail adicionado não aparece');
  box('carolina@exemplo.com').click(); await pause(50);
  button('Confirmar e convidar',dialog()).click();
  await wait(()=>dialog()?.textContent.includes('Nada foi criado'),'EV-03 falha não informada');
  check(!has('Evento criado'),'EV-03 falso sucesso');
  button('Confirmar e convidar',dialog()).click();
  await wait(()=>!dialog()&&has('convite enviado para 2 pessoas'),'EV-03 confirmação não concluída');
  const created=(await stats()).created.at(-1);
  check(JSON.stringify(created.attendees)===JSON.stringify(['mariana@exemplo.com','novo@ex.com']),'Convidados enviados: '+JSON.stringify(created.attendees));
  check(JSON.stringify(created.account_emails)===JSON.stringify(['b@ex.com']),'Conta enviada: '+JSON.stringify(created.account_emails));
  steps.push('EV-03 falha sem falso sucesso + confirmação com convidados revisados');

  tab('Agenda').click();
  await wait(()=>has('Daily compartilhada')&&has('Só da conta B'),'Agenda não carregou');
  check(document.body.textContent.split('Daily compartilhada').length===2,'EV-01 evento duplicado na agenda');
  button('a@ex.com',document.querySelector('[aria-label="Filtrar por conta"]')).click();
  await wait(()=>!has('Só da conta B')&&has('Só da conta A'),'EV-01 filtro por conta não funcionou');
  steps.push('EV-01 agenda consolidada + filtro por conta');

  tab('Conversa').click();
  await say('Quero marcar uma reunião com a Mariana','objetivo ou contexto');
  await say('Alinhamento do projeto','Para qual dia e horário?');
  await say('Quarta-feira','Qual horário e duração');
  await say('Às 15h, por uma hora','e-mail de Mariana');
  await say('mariana@exemplo.com','Posso enviar para aprovações?');
  check(has('Nova reunião'),'Cartão de rascunho ausente');
  await say('na verdade às 16h','às 16:00');
  check(has('Versão anterior deste rascunho'),'EV-09 correção duplicou o cartão: '+document.querySelector('#panel-view').innerText.slice(-1500));
  await say('pode criar','enviei para Aprovações');
  steps.push('EV-08/09 diálogo guiado com memória e correção sem duplicar');
  await say('o que tenho nesse dia?','Reunião A (remarcada no Google)');
  await say('cancela a reunião A','Confirme no cartão abaixo');
  check((await stats()).deleted.length===0,'EV-10 cancelou sem confirmação');
  button('Confirmar cancelamento').click();
  await wait(()=>has('Cancelado: Reunião A'),'EV-10 resultado real não exibido');
  check((await stats()).deleted.some(d=>d.provider_id==='gA'),'EV-10 exclusão não chegou ao Google');
  steps.push('EV-10 consulta real, cancelamento só após confirmação');

  tab('Aprovações').click();
  await wait(()=>has('Reunião com Mariana'),'EV-10 criação pelo chat não apareceu em Aprovações');
  steps.push('EV-10 criação pelo chat visível em Aprovações');

  sessionStorage.setItem('steps',JSON.stringify(steps));
  sessionStorage.setItem('phase','restore');
  location.reload();
 }catch(e){done('FAIL: '+e.message+' | passos ok: '+JSON.parse(sessionStorage.getItem('steps')||'[]').concat(steps).join(' | '))}
});
"""


class Handler(SimpleHTTPRequestHandler):
    backend_port = 0

    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=str(DIST), **kwargs)

    def log_message(self, *args):
        pass

    def send_json(self, data, status=200):
        body = json.dumps(data).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def proxy(self):
        length = int(self.headers.get("Content-Length") or 0)
        body = self.rfile.read(length) if length else None
        url = f"http://127.0.0.1:{self.backend_port}{self.path.removeprefix('/proxy')}"
        headers = {key: value for key, value in self.headers.items()
                   if key.lower() in {"content-type", "x-eunomia-connection"}}
        request = urllib.request.Request(url, data=body, headers=headers, method=self.command)
        try:
            with urllib.request.urlopen(request, timeout=60) as response:
                status, payload, kind = response.status, response.read(), response.headers.get("Content-Type", "")
        except urllib.error.HTTPError as error:
            status, payload, kind = error.code, error.read(), error.headers.get("Content-Type", "")
        try:
            self.send_response(status)
            self.send_header("Content-Type", kind or "application/json")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)
        except ConnectionError:
            pass  # o navegador fecha no fim do roteiro com requisições ainda em voo

    def do_GET(self):
        if self.path == "/stats":
            return self.send_json(log)
        if self.path.startswith("/proxy/"):
            return self.proxy()
        if self.path == "/":
            html = (DIST / "src/panel/index.html").read_text(encoding="utf-8")
            html = html.replace("<head>", "<head><script>" + SCRIPT + "</script>")
            payload = html.encode()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)
            return
        return super().do_GET()

    do_POST = do_PATCH = do_DELETE = proxy


def chrome_executable():
    configured = os.environ.get("CHROME_PATH")
    if configured:
        return configured
    windows = Path(r"C:\Program Files\Google\Chrome\Application\chrome.exe")
    if windows.exists():
        return str(windows)
    for name in ("google-chrome", "google-chrome-stable", "chromium", "chromium-browser"):
        found = shutil.which(name)
        if found:
            return found
    raise SystemExit("Chrome não encontrado; defina CHROME_PATH.")


def run_browser(port):
    with tempfile.TemporaryDirectory(prefix="eunomia-ui-") as profile:
        browser = subprocess.Popen([
            chrome_executable(),
            "--headless=new", "--no-first-run", "--disable-extensions", "--disable-background-networking",
            "--window-size=420,900", "--remote-debugging-port=0", "--user-data-dir=" + profile,
            f"http://127.0.0.1:{port}/",
        ], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        try:
            port_file = Path(profile) / "DevToolsActivePort"
            for _ in range(100):
                if port_file.exists():
                    break
                time.sleep(.1)
            devtools = port_file.read_text().splitlines()[0]
            node = r'''
const list=async()=>fetch('http://127.0.0.1:'+process.argv[2]+'/json/list').then(r=>r.json());
let text='';
for(let n=0;n<1500 && !text;n++){
 try{
  const target=(await list()).find(t=>t.type==='page');
  const ws=new WebSocket(target.webSocketDebuggerUrl);
  await new Promise((resolve,reject)=>{ws.onopen=resolve;ws.onerror=reject});
  const r=await new Promise(resolve=>{ws.onmessage=e=>resolve(JSON.parse(e.data));
    ws.send(JSON.stringify({id:1,method:'Runtime.evaluate',params:{expression:'document.querySelector("#ui-check")?.textContent || ""',returnByValue:true}}))});
  text=r.result?.result?.value||'';
  if(text) ws.send(JSON.stringify({id:2,method:'Browser.close'}));
  ws.close();
 }catch{}
 if(!text) await new Promise(resolve=>setTimeout(resolve,100));
}
console.log(text||'FAIL: UI timeout');
process.exit(text.startsWith('PASS')?0:1);
'''
            result = subprocess.run(["node", "--input-type=module", "-", devtools], input=node,
                                    capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=240)
            print(result.stdout.strip() or result.stderr[-1500:])
            return result.returncode
        finally:
            if browser.poll() is None:
                browser.terminate()
            browser.wait(timeout=10)


def main():
    seed()
    patches = [
        patch("app.main.create_calendar_event", side_effect=fake_create),
        patch("app.main.sync_google", side_effect=fake_rescan),
        patch("app.main.delete_calendar_event", side_effect=fake_delete),
        patch("app.main.list_agenda", side_effect=fake_agenda),
        patch("app.calendar_agenda.list_agenda", side_effect=fake_agenda),
        patch("app.calendar_sync.google_credentials", return_value=MagicMock()),
        patch("app.calendar_sync.build", return_value=calendar_service),
        patch("app.features.chat_engine.interpret", side_effect=fake_interpret),
        patch("app.features.chat_engine.busy_in_google", return_value=[]),
        patch("app.main.busy_in_google", return_value=[]),
    ]
    for item in patches:
        item.start()
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=0, log_level="warning"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    for _ in range(100):
        if server.started:
            break
        time.sleep(.1)
    Handler.backend_port = server.servers[0].sockets[0].getsockname()[1]
    static = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=static.serve_forever, daemon=True).start()
    try:
        code = run_browser(static.server_port)
    finally:
        static.shutdown()
        server.should_exit = True
        thread.join(timeout=10)
        for item in patches:
            item.stop()
    raise SystemExit(code)


if __name__ == "__main__":
    main()
