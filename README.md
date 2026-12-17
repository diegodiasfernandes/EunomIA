# EunomIA

Protótipo de assistente pessoal com FastAPI, SQLite e Gemini, incluindo chat, agenda local e integração opcional com Gmail.

## Requisitos

- Python 3.10 ou superior
- Node.js 20.19 ou superior (ou 22.12+) e npm
- Para a extensão: Google Chrome ou outro navegador baseado em Chromium (Edge, Brave)
- Para importar e-mails: credenciais OAuth do Google
- Opcional: chave da Gemini API

## Iniciar localmente

Abra dois terminais na raiz do projeto.

### API

```powershell
cd backend
py -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements-dev.txt
uvicorn app.main:app --reload --port 8000
```

A API e a documentação interativa ficam em <http://localhost:8000> e <http://localhost:8000/docs>. O banco SQLite `backend/eunomia.db` e alguns registros demonstrativos são criados no primeiro início.

### Interface

```powershell
cd frontend
npm install
npm run dev
```

Abra <http://localhost:5173>.

### Extensão para o navegador

A extensão abre a EunomIA no painel lateral do Chrome, em qualquer site. O painel reúne o que aguarda aprovação, a agenda (com conflitos e histórico), a varredura de e-mails e o chat. Ela não funciona sozinha: todos os dados vêm da API, que precisa estar em execução (veja [API](#api)).

#### 1. Configurar a URL da API (opcional)

Por padrão a extensão acessa `http://localhost:8000`. Para usar outro endereço, crie `extension/.env` a partir do exemplo e altere `VITE_API_URL`:

```powershell
cd extension
Copy-Item .env.example .env
```

A extensão só recebe permissão de acesso a essa origem. Como o valor é embutido no build, qualquer alteração exige gerar a extensão de novo e recarregá-la no navegador.

#### 2. Instalar e gerar a extensão

```powershell
cd extension
npm install
npm run build
```

O build verifica os tipos (`tsc`) e grava a extensão pronta em `extension/dist`.

#### 3. Carregar no Chrome

1. Abra `chrome://extensions` (no Edge, `edge://extensions`).
2. Ative o **Modo do desenvolvedor**.
3. Clique em **Carregar sem compactação** e selecione a pasta `extension/dist`.
4. A extensão **EunomIA** aparece na lista. Fixe-a na barra para abrir o painel lateral do Chrome em qualquer site (atalho **Alt+Shift+E**).

#### 4. Usar

1. Inicie a API (`uvicorn app.main:app --reload --port 8000` em `backend`).
2. Clique no ícone da EunomIA (ou **Alt+Shift+E**) para abrir o painel lateral do Chrome em qualquer aba. O número de pendências aparece no ícone da extensão.
   Para enviar um trecho de qualquer página (e-mail, documento, WhatsApp Web), selecione o texto, clique com o botão direito e escolha **Enviar para EunomIA**: o trecho aparece no campo da conversa para revisão e só é enviado quando você confirmar. A extensão lê apenas o texto selecionado.
3. Para importar e-mails e criar reuniões e tarefas no Google, clique em **Conectar Google**. O consentimento OAuth abre em uma janela própria, que fecha sozinha quando a API confirma as permissões do Calendar e do Tasks. Esse passo exige as credenciais descritas em [Google OAuth](#google-oauth).

#### Desenvolvimento com recarga automática

```powershell
cd extension
npm run dev
```

O servidor de desenvolvimento usa a porta 5174 e também grava em `extension/dist`; carregue essa pasta como no passo 3. Mantenha o `npm run dev` rodando enquanto usar essa versão, pois ela busca o código no servidor local. Alterações no painel são aplicadas automaticamente; alterações no `manifest.config.ts` ou no `.env` exigem reiniciar o comando e recarregar a extensão. Para checar os tipos sem gerar o build, use `npm run typecheck`. Ao terminar, rode `npm run build` para voltar a uma versão que funciona sem o servidor.

#### Atualizar após mudanças

Depois de um novo `npm run build`, clique em **Recarregar** (↻) no cartão da extensão em `chrome://extensions`. Versões anteriores injetavam um botão flutuante no Google Calendar; depois de atualizar, recarregue as abas do Calendar que estavam abertas para que ele desapareça.

#### Problemas comuns

- **"Não foi possível acessar a API em …"**: a API não está em execução ou `VITE_API_URL` aponta para outro endereço.
- **Aparecem duas interfaces no Google Calendar**: há uma instalação antiga ativa ou a aba não foi recarregada depois da atualização. Remova instalações duplicadas em `chrome://extensions` e recarregue a aba.
- **`npm run dev` falha com porta em uso**: libere a porta 5174, que é fixa na configuração.
- **Conectar Google não conclui**: confira `GOOGLE_CLIENT_ID`, `GOOGLE_CLIENT_SECRET` e o URI de redirecionamento no Google Cloud Console.

## Testes

Com as dependências de desenvolvimento instaladas:

```powershell
cd backend
python -m unittest discover -s tests -v
```

Para testar o pop-up de contas no Windows, com Google Chrome instalado, gere primeiro o build da extensão e execute na raiz:

```powershell
backend\.venv\Scripts\python.exe extension\tests\accounts_browser.py
```

O teste usa Chrome headless com perfil temporário e API simulada local: verifica abertura, identidade, fechamento por Esc e clique fora, confirmação, cancelamento, falha, nova tentativa e estado desconectado. Não acessa nem desconecta contas Google reais.

O teste ponta a ponta do backlog de evolução usa a API real com SQLite temporário e simula apenas Gemini e Google:

```powershell
backend\.venv\Scripts\python.exe extension\tests\backlog_e2e.py
```

Cobre convidados e escolha de conta antes de criar o evento, falha sem falso sucesso, origem da sugestão (linha do tempo, anexos, Drive e link do Gmail), filtro de contas na agenda, sincronização vinda do Google, diálogo guiado do chat com correção, consulta e cancelamento com confirmação, e restauração da conversa após recarregar.

O teste das correções de confiabilidade e usabilidade segue o mesmo modelo (API real, Gemini e Google simulados) e grava capturas de tela da interface em `EUNOMIA_SHOTS`:

```powershell
backend\.venv\Scripts\python.exe extension\tests\quality_e2e.py
```

Cobre varredura com 24 horas por padrão, revalidação de conflitos na confirmação, cancelamento pelos detalhes, cards do chat que abrem o registro, card atualizado após remarcação, filtro de situação, botão Nova conversa fixo e captura pelo menu de contexto. Em Linux e macOS, use `backend/.venv/bin/python`; o caminho do Chrome pode ser informado em `CHROME_PATH`. `EUNOMIA_WINDOW` (padrão `420,900`) define o tamanho do painel.

No mesmo modelo, `extension\tests\productivity_e2e.py` cobre as funcionalidades de produtividade e `extension\tests\discoverability_e2e.py` cobre como elas se apresentam antes do primeiro uso: cartões de lembretes e de pedidos a terceiros com instruções, exemplos de comandos na conversa vazia, duração da tarefa no planejamento e o atalho da resposta de planejamento do chat para **Planejar tarefas**.

Com o painel fechado, o service worker atualiza o selo do ícone a cada minuto (aprovações pendentes registradas pelo painel + lembretes vencidos + pedidos a terceiros atrasados) e soma as pendências novas da varredura automática.

## Contas Google

Clique no avatar ou no e-mail do cabeçalho para abrir **Contas conectadas**. **Desconectar** pede confirmação antes de chamar `POST /api/integrations/google/disconnect` com `expected_email` e `confirmed: true`. O backend revoga a autorização no Google, remove os tokens locais e invalida tentativas OAuth pendentes. Se a revogação falhar, retorna erro e preserva a conexão local para nova tentativa. Eventos, e-mails e tarefas no Google não são apagados; as credenciais OAuth da aplicação permanecem intactas.

É possível conectar várias contas Google pelo botão **Adicionar outra conta Google**. A varredura aplica o mesmo intervalo selecionado a todas as caixas de entrada; mensagens e sugestões são identificadas pela conta de origem. Cada reunião confirmada é criada em uma única agenda: a conta escolhida na confirmação (por padrão, a caixa de entrada de onde veio a sugestão). A aba Agenda consolida as contas, mostra a conta de cada evento, junta eventos que aparecem em mais de uma agenda e pode ser filtrada por conta. Desconectar uma conta não remove as outras nem apaga eventos, mensagens ou tarefas no Google.

O status retornado por `/api/integrations/google/status` e `/api/dashboard` inclui a lista de contas e identificadores de conexão, sem tokens. O nome real é obtido do Google durante a autorização com a permissão `userinfo.profile`; conexões anteriores podem precisar de nova autorização para fornecê-lo. Sem nome disponível, o painel usa “Conta Google” e o e-mail real. O OAuth permite escolher a conta com `consent select_account`.

Os registros locais pertencem ao workspace compartilhado das contas conectadas; a caixa de entrada de origem é preservada nas sugestões e aprovações. Solicitações feitas com uma lista de conexões desatualizada são rejeitadas. No backend local, mantenha uma única instância/worker do Uvicorn: operações de conta e requisições são serializadas para evitar alterações durante uma sincronização em andamento.

## Google OAuth

1. No Google Cloud Console, habilite Gmail API, Google Calendar API e Google Tasks API e configure a tela de consentimento OAuth.
2. Crie um OAuth Client ID do tipo **Web application**.
3. Cadastre `http://localhost:8000/api/integrations/google/callback` como URI de redirecionamento autorizada.
4. Informe `GOOGLE_CLIENT_ID` e `GOOGLE_CLIENT_SECRET` no `backend/.env`.
5. Reinicie a API e autorize as contas pelo endpoint `/api/integrations/google/auth` ou pelo painel. A varredura acessa cada Gmail conectado e exige `GEMINI_API_KEY` para identificar compromissos nas mensagens. Ao confirmar uma reunião, a EunomIA cria o evento no calendário principal da conta escolhida e envia os convites aos convidados revisados; ao confirmar um prazo, cria uma tarefa na lista padrão do Google Tasks. Contas já conectadas devem ser reconectadas para conceder permissões novas.

O callback HTTP é permitido apenas para endereços locais (`localhost`, `127.0.0.1` ou `::1`) durante o desenvolvimento; ambientes de produção devem usar HTTPS.

O consentimento solicita leitura do Gmail e permissões para criar eventos no Google Calendar e tarefas no Google Tasks. O token OAuth é armazenado no SQLite local; mantenha o arquivo do banco fora do controle de versão.

## Agenda da extensão

A aba Agenda consulta `GET /api/agenda` no backend, que usa `calendarList.list` e `events.list` do Google Calendar. A consulta é somente leitura: não cria, altera ou importa eventos para as pendências locais. Aprovações e seu histórico continuam usando os endpoints locais existentes.

Além da permissão de eventos já utilizada, a conexão solicita `https://www.googleapis.com/auth/calendar.calendarlist.readonly` para listar os calendários acessíveis. Após atualizar e reiniciar o backend, reconecte o Google na extensão para conceder essa permissão. Não é necessário trocar as credenciais OAuth.

A listagem começa à meia-noite de hoje no fuso `America/Sao_Paulo` e consulta períodos de 90 dias. O botão **Ver próximos 90 dias** carrega o período seguinte (`GET /api/agenda?from_date=AAAA-MM-DD`). Todas as páginas de calendários e eventos são percorridas em cada período; instâncias recorrentes são expandidas pelo Google. O botão **Atualizar agenda** consulta novamente os períodos carregados.

Calendários especiais de feriados e aniversários dos contatos são omitidos por seus identificadores do Google. Eventos do tipo `birthday` também são omitidos, inclusive no calendário principal. Os calendários pessoais e compartilhados, eventos normais e eventos da EunomIA são preservados; tarefas e aprovações mantêm seu funcionamento. O filtro afeta somente a exibição na EunomIA, sem excluir calendários ou eventos no Google.

Somente eventos reais, não cancelados ou recusados, são exibidos. O ID do Google vincula os eventos do calendário principal aos registros locais já aprovados, inclusive instâncias recorrentes; esses recebem **Confirmado**. Eventos externos recebem **Google**. Alterações feitas no Google são refletidas pela leitura seguinte, sem sobrescrever propostas pendentes. Eventos de dia inteiro preservam suas datas; o término retornado pelo Google é exclusivo e a interface mostra o último dia incluído. Sem conexão, a extensão pede autorização e não apresenta dados demonstrativos.

## Convidados, origem e sincronização

- **Convidados (EV-02/03):** a varredura sugere participantes por papel (quem escreveu ou estava em Para vem marcado; quem estava em cópia ou só foi mencionado fica desmarcado; contas próprias e endereços automáticos são ignorados). **Adicionar ao Calendar** abre a revisão: conta de destino, convidados, adicionar e-mail. **Voltar** não cria nada; uma falha do Google é mostrada sem marcar o item como concluído. O evento é criado com `sendUpdates=all`.
- **Origem (EV-05/06/07):** o detalhe de reuniões e prazos tem **Origem da sugestão**, com a linha do tempo da negociação, anexos, links do Drive e **Abrir conversa original no Gmail** (`GET /api/events/{id}/origin`, `GET /api/tasks/{id}/origin`).
- **Anexos (EV-06):** PDFs e imagens (PNG, JPEG, WebP, HEIC) são enviados ao Gemini com o tipo conferido pelo conteúdo; TXT, CSV (UTF-8 ou Windows-1252), ICS, DOCX, XLSX e PPTX têm o texto extraído. Planilhas são lidas linha a linha, com o nome de cada aba e datas convertidas (sistemas de 1900 e 1904). Ordem de leitura quando a conversa passa do limite: documentos, imagens anexadas, imagens do corpo com conteúdo (capturas, cronogramas, fotos) e imagens incertas. Logos, ícones e assinaturas embutidos no corpo não contam no limite e aparecem como "Imagem decorativa"; esses e os anexos acima do limite podem ser analisados a pedido em "Origem da sugestão". Anexos com o mesmo nome na mesma mensagem recebem sufixo, como `documento (2).pdf`. Se o corpo e um anexo divergirem sobre data ou prazo, a divergência aparece na observação do item.
  - Status mostrado: "Conteúdo enviado para análise" (o arquivo foi enviado ao modelo; não garante a interpretação), "Enviado em parte" (texto acima de 20 mil caracteres), "Formato não suportado", "Grande demais", "Não foi possível ler" (vazio, corrompido ou sem texto), "Não analisado (limite)" e "Imagem decorativa".
  - Formatos não suportados: DOC, XLS e PPT (Office antigo), ODT, ODS e ODP, RTF, GIF, ZIP e outros compactados, EML/MSG (mensagem anexada). Aparecem na origem como "Formato não suportado".
  - Variáveis: `EUNOMIA_ATTACHMENT_ANALYSIS` (`1`/`0`, padrão ligado), `EUNOMIA_ATTACHMENT_MAX_BYTES` (padrão 4 MB) e `EUNOMIA_ATTACHMENT_MAX_PER_THREAD` (padrão 3).
- **Várias contas Google:** uma conta com autorização expirada ou limitada não interrompe a varredura das demais; o painel informa qual conta ficou de fora.
  - Um prazo vindo de e-mail é criado no Google Tasks da conta que recebeu a mensagem. Se essa conta não tiver permissão do Tasks, nada é criado: o painel oferece reconectar a conta de origem ou escolher outra conta, com confirmação explícita, mostrando origem e destino.
  - Tarefas sem e-mail de origem usam a conta escolhida, a preferência salva (`GET/PUT /api/settings`, campo `tasks_default_account`) ou a única conta autorizada; com mais de uma possível, o painel pede a conta.
  - A reconciliação lê cada tarefa somente na conta em que foi criada. Tarefas anteriores ao registro da conta são procuradas pelo ID em todas as contas conectadas; sem um vínculo único, ficam como "não verificadas" e nada é alterado a partir do Google.
- **Sincronização vinda do Google (EV-04):** `POST /api/calendar/reconcile`, chamado pelo painel a cada 2 minutos, atualiza reuniões confirmadas alteradas no Google e marca como canceladas as excluídas lá. Itens com ação pendente não são tocados.

## Chat

O chat (`POST /api/chat` com `session_id`) conduz o pedido uma pergunta por vez (assunto, dia, horário e duração, e-mail dos convidados), guarda o rascunho na sessão e mostra um resumo com conflitos antes de enviar para Aprovações. Correções atualizam o mesmo rascunho, sem duplicar. Também consulta a agenda (“o que tenho amanhã?”) e cancela ou remarca eventos; o cancelamento só acontece pelo botão de confirmação do cartão. A conversa fica salva no backend (`GET /api/chat/{session_id}`) e é restaurada ao reabrir o painel; **Nova conversa** começa outra sessão.

## Gemini

Preencha `GEMINI_API_KEY` em `backend/.env` para extrair compromissos das threads importadas do Gmail e habilitar respostas do assistente. `app.assistant` oferece duas funções: `generate_natural_response(prompt)` e `generate_structured_response(prompt, response_structure)`.

## Relevância e duplicidades na varredura

A busca percorre todas as páginas do Gmail e carrega a conversa completa de cada thread encontrada no período. Mensagens anteriores ou posteriores ao intervalo são usadas como contexto para identificar a decisão mais recente de cada reunião e tarefa. Corpos HTML e convites `text/calendar` também são lidos. A extração retorna vários registros independentes por conversa e reutiliza os identificadores dos itens conhecidos em reagendamentos e cancelamentos.

O fuso da varredura é `America/Sao_Paulo`; pode ser configurado com `USER_TIMEZONE` (nome IANA) no ambiente do backend. A pesquisa no Gmail usa timestamps para respeitar esse fuso. Reuniões sem data ou horário explícitos não geram sugestões. Reuniões encerradas não entram em aprovação; novas reuniões com horário já iniciado também são ignoradas. Eventos de dia inteiro permanecem elegíveis até sua data de encerramento exclusiva e são enviados ao Google usando campos de data, após aprovação.

Antes de criar uma sugestão, a aplicação compara título normalizado, instante de início e encerramento com os registros locais, decisões preservadas e calendários Google autorizados. Convites com UID verificável permitem reconhecer um evento renomeado no Calendar. Quando a duração não foi informada, a comparação não trata a duração estimada como uma mudança real. Se a consulta ao Calendar falhar, a varredura retorna erro e não confirma novas pendências sem essa verificação. Pode ser necessário reconectar contas antigas para conceder a leitura da lista de calendários.

Tarefas vencidas continuam relevantes enquanto pendentes. Uma conclusão explícita por e-mail encerra somente tarefas locais ainda não aprovadas, sem alterar o Google Tasks. Cancelamentos e reagendamentos de itens aprovados continuam sujeitos à confirmação do usuário. Mensagens repetidas reutilizam a extração em cache e não reabrem decisões por alterações cosméticas no texto ou remetente.

Sugestões antigas de reuniões já encerradas são preservadas no histórico como **Encerrado**, e sugestões que já constam no Google como **Já registrado**. Nada é apagado no Google. O cache e as identificações de itens processados acompanham o isolamento por conta. A resposta de `POST /api/integrations/google/sync` inclui contadores `skipped` para reuniões passadas, em andamento, duplicidades e dados de agenda insuficientes.

A comparação com o Calendar distingue correspondência exata, atualização comprovada e possível duplicidade. Considera horários e duração, participantes disponíveis, ID do evento/calendário e UID do convite. Títulos semelhantes ou participantes incompatíveis não causam descarte automático: a pendência recebe um alerta de revisão. IDs de séries recorrentes não são tratados como se identificassem qualquer ocorrência.

Reagendamentos e cancelamentos comprovados de eventos externos preservam o ID e o calendário de origem e exigem confirmação; não criam um segundo evento no calendário principal. Eventos externos vinculados continuam identificados como **Google**. Cancelamentos ambíguos ficam disponíveis para conferência, com criação automática bloqueada. Propostas antigas já encerradas restauram a decisão anterior quando possível, sem excluir o evento nem perder o histórico da proposta.

Horários extraídos em `HH:MM` e `HH:MM:SS` são aceitos tanto para reuniões quanto para tarefas. Respostas incompletas do Gemini (`MAX_TOKENS` ou bloqueio) são reportadas como erro, sem gravar uma extração parcial no cache.

### Diagnóstico da varredura

A resposta de sincronização inclui `threads` e `diagnostics`: um `scan_id` aleatório e contadores de páginas, mensagens selecionadas, mensagens de contexto, threads, reuniões/tarefas identificadas, cache, requisições/repetições/limites do Gemini, comparação com o Calendar e novas pendências. O resumo da extensão distingue itens identificados de pendências novas: repetir uma varredura pode identificar os mesmos itens e criar zero pendências.

O backend registra linhas `scan_diagnostic` com etapas `gmail`, `extraction`, `gemini`, `matching`, `decision`, `persistence` e `scan`. Registra apenas códigos de motivo, posições sequenciais no processamento e contagens. Não inclui assunto, corpo, endereços, identificadores do Gmail/Calendar, prompts, tokens, credenciais ou URLs de requisição. Exemplo:

```json
{"scan_id":"identificador-aleatorio", "stage":"decision", "reason":"missing_or_invalid_schedule", "item":2}
```

Após alterar o código, reinicie a instância correta da API e recarregue `extension/dist` no Chrome. Outra cópia da EunomIA ocupando a porta 8000 ou um backend iniciado sem `--reload` continuará atendendo com a versão anterior.

## Organização da lógica

- `app.main` registra os endpoints de chat, agenda local, tarefas, OAuth e sincronização do Gmail.
- `app.google_integration` aplica as decisões da extração por item; `app.mail_scan` carrega o contexto completo do Gmail e verifica o Google Calendar. Reuniões precisam de data e horário explícitos (exceto o horário em eventos de dia inteiro). Prazos são tarefas sem duração. Novas varreduras preservam decisões e somente propõem alterações relevantes; cancelamentos de registros existentes aguardam confirmação, sem exclusão automática no Google.
- Em Pendências, reuniões e prazos podem ser abertos para ver detalhes, editados, confirmados ou cancelados. A confirmação de uma reunião cria um evento no Google Calendar e a confirmação de um prazo cria uma tarefa no Google Tasks, quando a conta estiver autorizada. Os remetentes dos e-mails aparecem nos detalhes e na descrição dos registros.
- `app.features.conflict_management.identify_conflicts` recebe e retorna a mesma lista de `MeetingRecord`, preenchendo `conflict` e `conflicts_with`. Para reuniões sem duração, considera uma estimativa de 60 minutos e classifica a sobreposição como possível.
- `app.models` contém estruturas distintas para reuniões e prazos de tarefas.
- `app.assistant` contém somente os dois adaptadores diretos para respostas do Gemini.
- `POST /api/chat` classifica mensagens com `app.features.intent_detection.detect_intent`. Conversas comuns recebem uma resposta natural do Gemini; reuniões retornam uma prévia como `MeetingRecord` e são salvas em `events` após confirmação em `POST /api/events`. Tarefas com prazo retornam uma prévia como `TaskDeadlineRecord` e são salvas em `tasks` após confirmação em `POST /api/tasks`. Solicitações incompletas pedem os dados necessários.
- `GET /api/events` e `GET /api/dashboard` alimentam a agenda e o painel da interface.
- Em Pendências, clicar em uma reunião ou prazo abre seus detalhes: título e descrição; reuniões também mostram início e duração, e tarefas mostram prazo e responsável quando informados.

## Limites desta versão

Reuniões criadas pelo chat aparecem em Aprovações e recebem duração padrão de uma hora quando ela não é informada. Tarefas confirmadas aparecem como prazos em Pendências, com responsável e referência de prazo quando informados. A varredura do Gmail também adiciona reuniões e prazos diretamente a Pendências. As confirmações criam os respectivos itens no Google Calendar ou Google Tasks quando a conta estiver conectada e autorizada. O protótipo ainda não inclui login próprio, isolamento multiusuário, atualização incremental da varredura em segundo plano, notificações ou voz.
