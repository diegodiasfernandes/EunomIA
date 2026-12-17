"""Teste ponta a ponta das correções de confiabilidade e usabilidade no painel.

Sobe a API real (FastAPI + SQLite temporário) e o painel gerado em `extension/dist` num Chrome
headless. Gemini, Google Calendar, Gmail e o armazenamento de sessão do Chrome são simulados de
forma determinística; nenhuma conta real é usada. As capturas de tela são gravadas em
EUNOMIA_SHOTS (padrão: pasta temporária) e mostram a interface real com dados sintéticos.

Uso (na raiz, depois de `npm run build` em extension):
    backend/.venv/bin/python extension/tests/quality_e2e.py
"""

import base64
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
from unittest.mock import patch
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[2]
DIST = ROOT / "extension" / "dist"
sys.path.insert(0, str(ROOT / "backend"))
workdir = tempfile.TemporaryDirectory(prefix="eunomia-quality-")
os.environ["DATABASE_PATH"] = str(Path(workdir.name) / "quality.sqlite")
os.environ["USER_TIMEZONE"] = "America/Sao_Paulo"
os.environ.pop("GEMINI_API_KEY", None)
SHOTS = Path(os.environ.get("EUNOMIA_SHOTS") or Path(workdir.name) / "shots")
SHOTS.mkdir(parents=True, exist_ok=True)
WINDOW = os.environ.get("EUNOMIA_WINDOW", "420,900")

import uvicorn  # noqa: E402

from app.db import connect, initialize_database  # noqa: E402
from app.google_integration import SCOPES  # noqa: E402
from app.main import app  # noqa: E402

TZ = ZoneInfo("America/Sao_Paulo")
today = datetime.now(TZ).date()
DAY_A = today + timedelta(days=3)
DAY_B = today + timedelta(days=5)
PENDING = "33333333-3333-4333-8333-333333333333"
CONFIRMED = "44444444-4444-4444-8444-444444444444"
CHAT_CONFIRMED = "55555555-5555-4555-8555-555555555555"
CHAT_PENDING = "66666666-6666-4666-8666-666666666666"
log = {"created": [], "deleted": [], "sync": [], "busy_calls": 0}


def at(day, hour, minute=0):
    return datetime(day.year, day.month, day.day, hour, minute, tzinfo=TZ).isoformat()


def seed():
    initialize_database()
    credentials = json.dumps({"token": "t", "refresh_token": "r", "client_id": "c", "client_secret": "s", "scopes": SCOPES})
    with connect() as db:
        for table in ("email_events", "emails", "tasks", "events", "decision_history", "event_calendar_links"):
            db.execute(f"DELETE FROM {table}")
        db.execute("INSERT INTO integrations(name,credentials_json,account_email,account_name,connection_id) VALUES (?,?,?,?,?)",
                   ("google:a@ex.com", credentials, "a@ex.com", "Conta A", "conn-a"))
        rows = [
            (PENDING, "Revisão de requisitos", at(DAY_A, 15), at(DAY_A, 16), "pending", None, "[]"),
            (CONFIRMED, "Reunião com Mariana", at(DAY_A, 10), at(DAY_A, 11), "confirmed", "gA", '["mariana@exemplo.com"]'),
            (CHAT_CONFIRMED, "Planejamento trimestral", at(DAY_B, 14), at(DAY_B, 15), "confirmed", "gB", "[]"),
            (CHAT_PENDING, "Alinhamento Atlas", at(DAY_B, 9), at(DAY_B, 10), "pending", None, "[]"),
        ]
        for event_id, title, start, end, status, provider, attendees in rows:
            db.execute(
                """INSERT INTO events(id,user_id,title,description,starts_at,ends_at,status,source,updated_at,provider_id,
                   calendar_account,attendees_json) VALUES (?,'demo',?,'',?,?,?,'manual','x',?,?,?)""",
                (event_id, title, start, end, status, provider, "a@ex.com" if provider else "", attendees),
            )
            if provider:
                db.execute("INSERT INTO event_calendar_links VALUES (?,?,?,'primary')", (event_id, "a@ex.com", provider))


def fake_busy(start, end):
    log["busy_calls"] += 1
    if log["busy_calls"] == 1:
        return [{"title": "Cliente (Google)", "starts_at": at(DAY_A, 15, 30), "ends_at": at(DAY_A, 16, 30),
                 "certainty": "confirmed", "reason": "", "account_email": "a@ex.com", "provider_id": "ext-1"}]
    return []


def fake_create(**kwargs):
    log["created"].append({k: v for k, v in kwargs.items() if k in {"title", "attendees"}})
    return f"gid-{len(log['created'])}"


def fake_delete(provider_id, calendar_id="primary", account_email=None):
    log["deleted"].append(provider_id)


def fake_sync(since, until, account_email=None, *, since_at=None):
    log["sync"].append({"since": since.isoformat(), "until": until.isoformat(), "since_at": since_at.isoformat() if since_at else None})
    result = {"emails": 4, "threads": 3, "email_threads_with_events": 0, "pending_items": 0,
              "skipped": {}, "accounts_scanned": 1, "account_errors": []}
    if len(log["sync"]) > 1:
        # Segunda varredura: uma das contas está com a autorização expirada e as demais seguem normalmente.
        result["account_errors"] = [{"account_email": "b@ex.com",
                                     "message": "A autorização desta conta expirou ou foi revogada. Reconecte a conta para incluí-la na varredura."}]
    return result


def fake_agenda(start_day=None):
    def event(key, title, local_id, hour, day):
        return {"id": key, "google_event_id": key, "local_id": local_id, "origin": "eunomia" if local_id else "google",
                "title": title, "description": "", "starts_at": at(day, hour), "ends_at": at(day, hour + 1),
                "all_day": False, "duration_minutes": 60, "location": "", "calendar_id": "primary",
                "calendar_name": "Principal", "time_zone": "America/Sao_Paulo", "url": "https://calendar.google.com/x",
                "account_email": "a@ex.com", "accounts": ["a@ex.com"]}
    return {"events": [event("a@ex.com:primary:gA", "Reunião com Mariana", CONFIRMED, 10, DAY_A),
                       event("a@ex.com:primary:x9", "Daily do time", None, 9, DAY_A)],
            "from_date": today.isoformat(), "next_from": (today + timedelta(days=90)).isoformat(), "warnings": []}


def parsed(intent, **fields):
    base = {"intent": intent, "title": "", "description": "", "date": "", "time": "", "duration_minutes": 0,
            "participants": [], "participants_changed": False, "responsible": "", "deadline_reference": "",
            "range_start": "", "range_end": "", "event_refs": [], "selector": "", "status_filter": "",
            "record_type": "", "date_hint": "", "time_window": ""}
    return {**base, **fields}


def fake_interpret(message, context):
    text = message.casefold()
    if "o que tenho" in text:
        return parsed("query_agenda", range_start=DAY_B.isoformat(), range_end=DAY_B.isoformat())
    if "começa primeiro" in text:
        return parsed("inspect_events", selector="earliest")
    if "mude para" in text:
        return parsed("reschedule_event", selector="active", time="16:00")
    if "aguardando" in text:
        return parsed("query_agenda", status_filter="pending", record_type="meeting")
    return parsed("smalltalk")


SCRIPT = r"""
const store={};
window.chrome={storage:{session:{
  get:async(k)=>({[k]:store[k]}),
  remove:async(k)=>{delete store[k]},
  set:async(v)=>{Object.assign(store,v);listeners.forEach(l=>l(Object.fromEntries(Object.entries(v).map(([k,x])=>[k,{newValue:x}]))))},
  onChanged:{addListener:(l)=>listeners.push(l),removeListener:()=>{}},
}}};
const listeners=[];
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
 const tab=t=>[...document.querySelectorAll('[role="tab"]')].find(b=>b.textContent.includes(t));
 const stats=()=>fetch('/stats').then(r=>r.json());
 const setValue=(el,v)=>{const proto=el.tagName==='TEXTAREA'?HTMLTextAreaElement.prototype:HTMLInputElement.prototype;Object.getOwnPropertyDescriptor(proto,'value').set.call(el,v);el.dispatchEvent(new Event('input',{bubbles:true}))};
 const shot=async(name)=>{await pause(450);window.__shot=name;await wait(()=>window.__shot===null,'screenshot timeout '+name)};
 const visible=el=>{const r=el.getBoundingClientRect();return r.top>=0&&r.bottom<=innerHeight&&r.height>0};
 const steps=[];
 const done=(text)=>{const r=document.createElement('pre');r.id='ui-check';r.textContent=text;document.body.append(r)};
 const say=async(text,expect)=>{
   const box=document.querySelector('textarea'); setValue(box,text); await pause(50);
   document.querySelector('[aria-label="Enviar mensagem"]').click();
   await wait(()=>has(expect),'Resposta não chegou: '+expect);
 };
 try{
  await wait(()=>has('a@ex.com'),'Painel não carregou');

  // MEL-05: abre e reabre com 24 horas; o pedido enviado usa a janela de 24 horas.
  document.querySelector('[aria-label="Varrer e-mails"]').click();
  const preset=t=>[...document.querySelectorAll('button[aria-pressed]')].find(b=>b.textContent.trim()===t);
  await wait(()=>preset('24 horas'),'MEL-05 atalho de 24 horas ausente');
  check(preset('24 horas').getAttribute('aria-pressed')==='true','MEL-05 padrão não é 24 horas');
  check(['24 horas','7 dias','15 dias','30 dias'].every(t=>preset(t)),'MEL-05 atalhos incompletos');
  const tops=new Set(['24 horas','7 dias','15 dias','30 dias'].map(t=>Math.round(preset(t).getBoundingClientRect().top)));
  check(tops.size===1,'MEL-05 atalhos quebraram em mais de uma linha');
  await shot('mel05-varredura-24h');
  preset('30 dias').click(); await pause(80);
  button('Cancelar',document.querySelector('[aria-labelledby="scan-title"]')).click();
  await wait(()=>!document.querySelector('[aria-labelledby="scan-title"]'));
  document.querySelector('[aria-label="Varrer e-mails"]').click();
  await wait(()=>preset('24 horas')?.getAttribute('aria-pressed')==='true','MEL-05 reabrir não voltou para 24 horas');
  button('Iniciar varredura').click();
  await wait(()=>has('nenhum compromisso novo'),'MEL-05 resultado sem novidades não informado');
  const sync=(await stats()).sync.at(-1);
  check(sync&&sync.since_at,'MEL-05 backend não recebeu janela de 24 horas: '+JSON.stringify(sync));
  steps.push('MEL-05 24h padrão, reabertura e intervalo enviado');

  // Várias contas: varredura parcial informa qual conta não foi lida, sem esconder o resultado das demais.
  document.querySelector('[aria-label="Varrer e-mails"]').click();
  await wait(()=>preset('24 horas'),'Varredura não reabriu');
  button('Iniciar varredura').click();
  await wait(()=>has('A conta b@ex.com não foi lida'),'Conta com falha não informada após a varredura');
  check(has('4 e-mails analisados'),'Resultado das contas lidas não exibido junto do aviso');
  await shot('contas-varredura-parcial');
  steps.push('Varredura parcial com conta expirada informada no painel');

  // BUG-01: conflito surgido no Google depois da sugestão bloqueia a criação até decisão explícita.
  tab('Aprovações').click();
  await wait(()=>button('Revisão de requisitos'),'Pendência não apareceu');
  button('Revisão de requisitos').click();
  await wait(()=>document.querySelector('#detail-title'));
  const sheet=document.querySelector('#detail-title').closest('section');
  button('Adicionar ao Calendar',sheet).click();
  const dialog=()=>document.querySelector('[aria-labelledby="confirm-meeting-title"]');
  await wait(dialog,'Modal de confirmação não abriu');
  button('Confirmar sem convidados',dialog()).click();
  await wait(()=>dialog()?.textContent.includes('Cliente (Google)'),'BUG-01 conflito do Google não exibido');
  check((await stats()).created.length===0,'BUG-01 evento criado apesar do conflito');
  check(button('Criar mesmo assim',dialog()),'BUG-01 sem opção explícita para manter');
  await shot('bug01-conflito-na-confirmacao');
  button('Criar mesmo assim',dialog()).click();
  await wait(()=>!dialog(),'BUG-01 criação após decisão explícita não concluiu');
  check((await stats()).created.length===1,'BUG-01 criação não chegou ao Google');
  steps.push('BUG-01 revalidação na confirmação + decisão explícita');

  // MEL-04: cancelamento pelos detalhes, a partir da Agenda.
  tab('Agenda').click();
  await wait(()=>has('Daily do time'),'Agenda não carregou');
  const row=[...document.querySelectorAll('summary')].find(s=>s.textContent.includes('Reunião com Mariana'));
  row.click(); await pause(100);
  button('Detalhes e cancelamento').click();
  await wait(()=>document.querySelector('#detail-title')?.textContent.includes('Reunião com Mariana'),'MEL-04 detalhes não abriram');
  const detail=document.querySelector('#detail-title').closest('section');
  check(button('Cancelar reunião',detail),'MEL-04 detalhes sem ação de cancelar');
  await shot('mel04-detalhe-com-cancelar');
  button('Cancelar reunião',detail).click();
  await wait(()=>document.querySelector('[aria-labelledby="cancel-title"]'),'MEL-04 sem confirmação');
  check(has('convidado recebe o aviso de cancelamento'),'MEL-04 não informa efeito para convidados');
  check((await stats()).deleted.length===0,'MEL-04 cancelou antes de confirmar');
  await shot('mel04-confirmacao-cancelamento');
  button('Confirmar cancelamento',document.querySelector('[aria-labelledby="cancel-title"]')).click();
  await wait(()=>has('Reunião cancelada no Google Calendar'),'MEL-04 resultado real não exibido');
  check((await stats()).deleted.includes('gA'),'MEL-04 exclusão não chegou ao Google');
  steps.push('MEL-04 cancelar pelos detalhes com confirmação e retorno real');

  // BUG-02 + MEL-03: referências, card navegável e card atualizado.
  tab('Conversa').click();
  await say('o que tenho nesse dia?','Alinhamento Atlas');
  await say('qual delas começa primeiro?','A que começa primeiro é “Alinhamento Atlas”');
  const card=[...document.querySelectorAll('button[aria-label^="Abrir Alinhamento Atlas"]')].at(-1);
  check(card,'MEL-03 item do chat não é navegável');
  card.click();
  await wait(()=>document.querySelector('#detail-title')?.textContent.includes('Alinhamento Atlas'),'MEL-03 card não abriu o registro');
  await shot('mel03-card-abre-registro');
  button('Voltar',document.querySelector('#detail-title').closest('section')).click();
  await wait(()=>!document.querySelector('#detail-title')&&has('qual delas começa primeiro?'),'MEL-03 conversa não foi preservada');
  await say('mude para as 16h','Remarquei a pendência');
  await wait(()=>has('Atualizado')&&has('Abrir registro'),'BUG-02 card atualizado não reapresentado');
  await shot('bug02-card-atualizado');
  await say('quais reuniões estão aguardando aprovação?','aguardando aprovação:');
  const listed=[...document.querySelectorAll('ol')].at(-1).textContent;
  check(!listed.includes('Planejamento trimestral'),'BUG-03 confirmado apareceu entre pendentes');
  steps.push('BUG-02 referência + card atualizado','MEL-03 card abre registro e preserva conversa','BUG-03 filtro na tela');

  // MEL-02: com conversa longa, Nova conversa e campo de digitação continuam visíveis.
  for(let i=0;i<8;i++) await say('mensagem de teste '+i,'Certo '+i);
  document.querySelector('#panel-view').scrollTo({top:0});
  await pause(200);
  // O botão pode ser só um ícone (barra de ferramentas da conversa); procura pelo texto ou pelo rótulo acessível.
  const newChat=()=>button('Nova conversa')||document.querySelector('button[aria-label="Nova conversa"]');
  const fresh=newChat();
  check(fresh&&visible(fresh),'MEL-02 botão Nova conversa fora da área visível');
  check(visible(document.querySelector('textarea')),'MEL-02 campo de digitação fora da área visível');
  await shot('mel02-nova-conversa-fixa');
  document.querySelector('#panel-view').scrollTo({top:999999});
  await pause(200);
  check(visible(newChat()),'MEL-02 botão some ao rolar até o fim');
  newChat().click();
  await wait(()=>has('Peça em linguagem natural'),'MEL-02 nova conversa não iniciou');
  steps.push('MEL-02 nova conversa sempre visível');

  // MEL-12: trecho enviado pelo menu de contexto chega ao campo para revisão, sem envio automático.
  await chrome.storage.session.set({'eunomia.capture':{text:'Precisamos revisar o contrato e enviar os indicadores até quarta.',page:'docs.google.com',at:Date.now()}});
  await wait(()=>document.querySelector('textarea').value.includes('revisar o contrato'),'MEL-12 trecho não chegou ao campo');
  check(document.querySelector('textarea').value.startsWith('Trecho de docs.google.com'),'MEL-12 origem não indicada');
  check(!has('Precisamos revisar o contrato e enviar os indicadores até quarta.Certo'),'MEL-12 enviado sem revisão');
  await shot('mel12-captura-no-campo');
  steps.push('MEL-12 captura para revisão no campo');

  done('PASS: '+steps.join(' | '));
 }catch(e){done('FAIL: '+e.message+' | passos ok: '+steps.join(' | '))}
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
            pass

    def do_GET(self):
        if self.path == "/stats":
            return self.send_json(log)
        if self.path.startswith("/proxy/"):
            return self.proxy()
        if self.path == "/":
            html = (DIST / "src/panel/index.html").read_text(encoding="utf-8")
            payload = html.replace("<head>", "<head><script>" + SCRIPT + "</script>").encode()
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


NODE = r'''
const port=process.argv[2], dir=process.argv[3];
import {writeFileSync} from 'node:fs';
const list=async()=>fetch('http://127.0.0.1:'+port+'/json/list').then(r=>r.json());
let ws, seq=0; const pending=new Map();
for(let n=0;n<100&&!ws;n++){
 try{const target=(await list()).find(t=>t.type==='page');ws=new WebSocket(target.webSocketDebuggerUrl);
  await new Promise((res,rej)=>{ws.onopen=res;ws.onerror=rej});}catch{ws=null;await new Promise(r=>setTimeout(r,100))}
}
ws.onmessage=e=>{const d=JSON.parse(e.data);if(pending.has(d.id)){pending.get(d.id)(d);pending.delete(d.id)}};
const command=(method,params={})=>new Promise(resolve=>{const id=++seq;pending.set(id,resolve);ws.send(JSON.stringify({id,method,params}))});
const value=async(expr)=>(await command('Runtime.evaluate',{expression:expr,returnByValue:true})).result?.result?.value;
let text='';
for(let n=0;n<2400&&!text;n++){
 const name=await value('window.__shot||""');
 if(name){const shot=await command('Page.captureScreenshot',{format:'png'});writeFileSync(dir+'/'+name+'.png',Buffer.from(shot.result.data,'base64'));await value('window.__shot=null');}
 text=await value('document.querySelector("#ui-check")?.textContent || ""')||'';
 if(!text) await new Promise(r=>setTimeout(r,100));
}
console.log(text||'FAIL: UI timeout');
ws.send(JSON.stringify({id:++seq,method:'Browser.close'}));
await new Promise(r=>setTimeout(r,200));
process.exit(text.startsWith('PASS')?0:1);
'''


def run_browser(port):
    with tempfile.TemporaryDirectory(prefix="eunomia-ui-") as profile:
        browser = subprocess.Popen([
            chrome_executable(), "--headless=new", "--no-first-run", "--disable-extensions",
            "--disable-background-networking", f"--window-size={WINDOW}", "--remote-debugging-port=0",
            "--hide-scrollbars", "--force-device-scale-factor=2", "--user-data-dir=" + profile,
            f"http://127.0.0.1:{port}/",
        ], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        try:
            port_file = Path(profile) / "DevToolsActivePort"
            for _ in range(100):
                if port_file.exists():
                    break
                time.sleep(.1)
            devtools = port_file.read_text().splitlines()[0]
            result = subprocess.run(["node", "--input-type=module", "-", devtools, str(SHOTS)], input=NODE,
                                    capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=300)
            print(result.stdout.strip() or result.stderr[-1500:])
            return result.returncode
        finally:
            if browser.poll() is None:
                browser.terminate()
            browser.wait(timeout=10)


def main():
    manifest = json.loads((DIST / "manifest.json").read_text(encoding="utf-8"))
    if "content_scripts" in manifest or "web_accessible_resources" in manifest:
        print("FAIL: BUG-04 a extensão ainda injeta interface nas páginas")
        raise SystemExit(1)
    if "contextMenus" not in manifest.get("permissions", []) or "tabs" in manifest.get("permissions", []):
        print("FAIL: MEL-12 permissões inesperadas: " + json.dumps(manifest.get("permissions")))
        raise SystemExit(1)
    seed()
    counter = iter(range(1000))
    patches = [
        patch("app.main.create_calendar_event", side_effect=fake_create),
        patch("app.main.delete_calendar_event", side_effect=fake_delete),
        patch("app.main.busy_in_google", side_effect=fake_busy),
        patch("app.main.sync_google", side_effect=fake_sync),
        patch("app.main.list_agenda", side_effect=fake_agenda),
        patch("app.calendar_agenda.list_agenda", side_effect=fake_agenda),
        patch("app.main.reconcile_calendar", return_value={"checked": 0, "updated": 0, "cancelled": 0, "errors": 0}),
        patch("app.features.chat_engine.interpret", side_effect=fake_interpret),
        patch("app.features.chat_engine.busy_in_google", return_value=[]),
        patch("app.features.chat_engine.generate_natural_response", side_effect=lambda prompt: "Resumo da conversa." if prompt.startswith("Resuma")
              else f"Certo {next(counter)}."),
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
        print(f"Capturas: {SHOTS}")
    finally:
        static.shutdown()
        server.should_exit = True
        thread.join(timeout=10)
        for item in patches:
            item.stop()
    raise SystemExit(code)


if __name__ == "__main__":
    main()
