"""Teste ponta a ponta de como as funcionalidades de produtividade se apresentam no painel.

Usa a mesma estrutura de quality_e2e.py: API real com SQLite temporário, painel gerado em `extension/dist`
num Chrome headless, Google e Gemini simulados. Verifica que lembretes e pedidos a terceiros explicam como
usá-los mesmo antes do primeiro item, que os exemplos da conversa só preenchem o campo, que a duração da
tarefa ajusta o planejamento e que a resposta de planejamento do chat leva a "Planejar tarefas".

Uso (na raiz, depois de `npm run build` em extension):
    backend/.venv/bin/python extension/tests/discoverability_e2e.py
"""

import json
import sys
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
import quality_e2e as harness  # noqa: E402

from app.db import connect, initialize_database  # noqa: E402
from app.google_integration import SCOPES  # noqa: E402

TASK = "99999999-9999-4999-8999-999999999999"


def seed():
    initialize_database()
    with connect() as db:
        for table in ("email_events", "emails", "tasks", "events", "decision_history", "event_calendar_links",
                      "integrations", "reminders", "delegations"):
            db.execute(f"DELETE FROM {table}")
        credentials = json.dumps({"token": "t", "refresh_token": "r", "client_id": "c", "client_secret": "s", "scopes": SCOPES})
        db.execute("INSERT INTO integrations(name,credentials_json,account_email,account_name,connection_id) VALUES (?,?,?,?,?)",
                   ("google:a@ex.com", credentials, "a@ex.com", "Ana Teste", "conn-a"))
        db.execute("""INSERT INTO tasks(id,user_id,title,description,status,source,due_at)
                      VALUES (?,'demo','Revisar orçamento','','pending','manual',?)""", (TASK, harness.at(harness.DAY_A, 18)))


def fake_interpret(message, context):
    if "organize minhas tarefas" in message.casefold():
        return harness.parsed("plan_tasks")
    return harness.parsed("smalltalk")


SHIM = harness.SCRIPT[:harness.SCRIPT.index("window.addEventListener('load'")]
CHECKS = r"""
window.addEventListener('load',async()=>{
 const pause=(ms=100)=>new Promise(r=>setTimeout(r,ms));
 const check=(v,m)=>{if(!v)throw new Error(m)};
 const wait=async(f,m='UI wait timed out')=>{for(let i=0;i<150;i++){try{if(f())return f()}catch{} await pause()}throw new Error(m)};
 const has=t=>document.body.textContent.includes(t);
 const button=(t,root=document)=>{const all=[...root.querySelectorAll('button')];return all.find(b=>b.textContent.trim().startsWith(t))||all.find(b=>b.textContent.includes(t))};
 const tab=t=>[...document.querySelectorAll('[role="tab"]')].find(b=>b.textContent.includes(t));
 const shot=async(name)=>{await pause(450);window.__shot=name;await wait(()=>window.__shot===null,'screenshot timeout '+name)};
 const setSelect=(el,v)=>{Object.getOwnPropertyDescriptor(HTMLSelectElement.prototype,'value').set.call(el,v);el.dispatchEvent(new Event('change',{bubbles:true}))};
 const steps=[];
 const done=(text)=>{const r=document.createElement('pre');r.id='ui-check';r.textContent=text;document.body.append(r)};
 try{
  await wait(()=>has('a@ex.com'),'Painel não carregou');

  // Sem nenhum lembrete nem pedido a terceiros, os cartões explicam como usar cada recurso.
  await wait(()=>button('Criar lembrete na conversa'),'Cartão de lembretes vazio não apareceu');
  check(has('me lembre toda segunda às 9h de'),'Exemplo de lembrete ausente');
  await wait(()=>has('a varredura traz o pedido'),'Cartão de pedidos a terceiros vazio não apareceu');
  await shot('descoberta-visao-geral');
  steps.push('Lembretes e pedidos a terceiros visíveis antes do primeiro item');

  button('Criar lembrete na conversa').click();
  await wait(()=>document.querySelector('#composer')?.value==='Me lembre ','Atalho não preencheu o campo');
  check(tab('Conversa').getAttribute('aria-selected')==='true','Atalho não abriu a conversa');
  check(document.activeElement?.id==='composer','Campo da conversa sem foco');
  check(!document.querySelector('#panel-view .justify-end p'),'Mensagem enviada sem confirmação');
  // A troca de aba é animada: espera a conversa (vazia) montar antes de procurar os exemplos.
  for(const text of ['O que estou aguardando?','Me lembre toda segunda às 9h de enviar o relatório','Organize minhas tarefas pela agenda'])
    await wait(()=>button(text),'Exemplo ausente na conversa: '+text);
  await shot('descoberta-conversa');
  steps.push('Atalho e exemplos só preenchem o campo');

  // Duração da tarefa ajusta o plano (antes fixa em 1 hora).
  tab('Visão geral').click();
  await wait(()=>button('Ver sugestão de horários'),'Cartão de planejamento ausente');
  button('Ver sugestão de horários').click();
  const select=await wait(()=>document.querySelector('select[aria-label^="Duração estimada"]'),'Seletor de duração ausente');
  check(select.value==='60','Duração padrão inesperada: '+select.value);
  setSelect(select,'120');
  await wait(async()=>true);
  const plan=await (async()=>{for(let i=0;i<50;i++){const p=await fetch('/proxy/api/planning?days=5').then(r=>r.json());if(p.plan[0]?.estimate_minutes===120)return p;await pause()}return null})();
  check(plan,'Duração não foi gravada');
  await wait(()=>document.querySelector('select[aria-label^="Duração estimada"]')?.value==='120','Plano não foi refeito com a nova duração');
  const minutes=(new Date(plan.plan[0].slot_end)-new Date(plan.plan[0].slot_start))/60000;
  check(minutes===120,'Bloco sugerido não usa a nova duração: '+minutes);
  await shot('descoberta-planejamento-duracao');
  document.querySelector('[aria-labelledby="plan-title"]').closest('div').dispatchEvent(new KeyboardEvent('keydown',{key:'Escape',bubbles:true}));
  await wait(()=>!document.querySelector('[aria-labelledby="plan-title"]'),'Planejamento não fechou');
  steps.push('Duração ajusta o bloco sugerido');

  // Resposta de planejamento do chat leva direto a "Planejar tarefas".
  tab('Conversa').click();
  const box=document.querySelector('#composer');
  Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype,'value').set.call(box,'Organize minhas tarefas pela agenda');
  box.dispatchEvent(new Event('input',{bubbles:true}));
  await pause(60);
  document.querySelector('[aria-label="Enviar mensagem"]').click();
  await wait(()=>has('Sugestão de horários para as suas tarefas'),'Resposta de planejamento não chegou');
  await wait(()=>button('Ver e reservar horários'),'Botão para reservar ausente');
  button('Ver e reservar horários').click();
  await wait(()=>document.querySelector('[aria-labelledby="plan-title"]')&&has('Nada é reservado sem você'),'Planejar tarefas não abriu');
  await shot('descoberta-chat-planejamento');
  steps.push('Chat leva a Planejar tarefas');

  done('PASS: '+steps.join(' | '));
 }catch(error){done('FAIL: '+error.message+' | concluídos: '+steps.join(' | '))}
});
"""

harness.SCRIPT = SHIM + CHECKS
harness.seed = seed
harness.fake_interpret = fake_interpret

if __name__ == "__main__":
    with patch("app.productivity_api.busy_in_google", return_value=[]):
        harness.main()
