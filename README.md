# Assistente virtual do Residencial Aurora

API de um assistente, construído com Google ADK, que reserva áreas comuns, cancela reservas, autoriza visitantes e tira dúvidas sobre o regulamento. O modelo decide o caminho da conversa; o código decide o que é permitido.

## Arquitetura

```text
                 API (FastAPI)  aurora/api.py
                        │
        Runner + sessões em SQLite  aurora/conversa.py
                        │
                assistente_aurora  (principal)
         ┌──────────────┼─────────────────────┐
    transferência  transferência           AgentTool
         │              │                     │
 especialista_    especialista_       especialista_
   reservas        visitantes          regulamento
         │              │                     │
         └──────┬───────┘              ler_capitulo
         aurora/tools.py          aurora/regulamento.py
                │                             │
       SQLite  aurora/banco.py     dados/regulamento.md
```

Os agentes estão em [`aurora/agentes.py`](aurora/agentes.py):

| Agente | Responsabilidade | Como é acionado | Por quê |
| --- | --- | --- | --- |
| `assistente_aurora` | Recebe toda mensagem nova e encaminha. Não tem tool que leia ou grave reservas e visitantes. | Agente raiz do `Runner` | Um único ponto de entrada, com instruções curtas. |
| `especialista_reservas` | Lista, verifica disponibilidade, reserva e cancela. | Transferência (`sub_agents`) | A confirmação pausa a execução e depois precisa voltar ao agente que a pediu. Como subagente, ele grava o pedido na própria sessão da conversa, e o `Runner` encontra o autor. |
| `especialista_visitantes` | Lista e autoriza visitantes. | Transferência (`sub_agents`) | Mesmo motivo: toda autorização exige confirmação. |
| `especialista_regulamento` | Escolhe o capítulo pelo índice, lê e responde. | `AgentTool` | Roda em uma sessão própria e descartável. O capítulo lido não entra no histórico da conversa; só a resposta entra. Ele nunca pede confirmação, então não precisa ser retomado. |

Outras decisões:

- **Transferência.** Reservas e visitantes usam `disallow_transfer_to_parent=True`. Assim, toda mensagem nova recomeça no agente principal, e não no último especialista que falou. A resposta de uma confirmação é a exceção: o `Runner` a entrega ao agente que fez o pedido. Os dois ainda podem transferir um para o outro, para pedidos que misturam reserva e visitante.
- **Texto das confirmações.** Ao pedir, aprovar ou negar uma confirmação, a resposta vem da própria tool (`skip_summarization`), sem outra chamada ao modelo. Uma aprovação não falha por limite de uso do Gemini.
- **Armazenamento.** São dois arquivos SQLite em `var/`, fora do Git: `condominio.db`, com os dados do condomínio, e `sessoes.db`, com as sessões do ADK. Nenhum serviço externo é necessário.
- **Códigos de reserva.** São sorteados pelo sistema e são chave primária. Cancelar só marca a linha, então o código de uma reserva cancelada nunca volta a ser usado.

## Garantias

### 1. Cobrança ou acesso só com confirmação

- **Onde:** `_exigir_confirmacao`, chamada por `reservar_area` (quando a taxa é maior que zero) e por `autorizar_visitante`, em [`aurora/tools.py`](aurora/tools.py); `_pendentes` e `responder_confirmacao`, em [`aurora/conversa.py`](aurora/conversa.py).
- **Como:** sem `tool_context.tool_confirmation`, a tool registra o pedido com `request_confirmation` e retorna antes de gravar. A rota de confirmações procura o id entre os pedidos da sessão ainda sem resposta. Se não achar, responde `409` sem acionar o agente. Se achar, envia ao `Runner` um `FunctionResponse` de `adk_request_confirmation`, e o ADK executa de novo a mesma chamada, com os mesmos argumentos. Se a tool não for retomada, a rota falha com erro explícito, em vez de responder um `200` enganoso.
- **Por que não depende do modelo:** a decisão de pedir confirmação vem da taxa gravada no banco. A mensagem do morador entra sempre como texto (`enviar_mensagem`), e texto não preenche `tool_confirmation`.

### 2. Cada sessão pertence a um apartamento

- **Onde:** `criar_sessao`, em [`aurora/conversa.py`](aurora/conversa.py); `_apartamento`, em [`aurora/tools.py`](aurora/tools.py); `listar_reservas`, `cancelar_reserva` e `listar_visitantes`, em [`aurora/banco.py`](aurora/banco.py).
- **Como:** o apartamento é gravado no state na criação da sessão, e nenhuma tool o altera. As consultas e o cancelamento filtram por ele no próprio SQL.
- **Por que não depende do modelo:** nenhuma tool tem parâmetro de apartamento, então não há como o modelo escolher outro. `verificar_disponibilidade` devolve só `livre` ou `ocupada`, e a recusa por data ocupada não diz de quem é a reserva. O que nunca chega ao modelo não pode vazar para a conversa.

### 3. Nada se perde no reinício

- **Onde:** `_sessoes` (`SqliteSessionService`) e `_runner`, em [`aurora/conversa.py`](aurora/conversa.py); `_transacao` e `preparar`, em [`aurora/banco.py`](aurora/banco.py).
- **Como:** cada evento e cada mudança são gravados em disco na hora. Ao subir, a API só carrega os dados iniciais se o banco estiver vazio. As confirmações pendentes são calculadas a partir dos eventos gravados, então também sobrevivem ao reinício.
- **Por que não depende do modelo:** quem grava são o ADK e as tools, e as rotas de verificação leem direto do banco.

### 4. O regulamento é consultado, não carregado

- **Onde:** `ler_capitulo`, `indice` e `MAX_CAPITULOS_POR_MENSAGEM`, em [`aurora/regulamento.py`](aurora/regulamento.py); `AgentTool(agent=especialista_regulamento)`, em [`aurora/agentes.py`](aurora/agentes.py).
- **Como:** o especialista recebe nas instruções só os títulos dos capítulos e lê um capítulo por vez, no máximo dois por mensagem. Isso acontece na sessão descartável do `AgentTool`. O agente principal não tem o regulamento nas instruções nem acesso a `ler_capitulo`.
- **Por que não depende do modelo:** mesmo que o especialista escolha o capítulo errado, o texto lido fica fora dos eventos da conversa. O limite de capítulos é verificado pela tool. Ao modelo cabe apenas redigir a resposta.

### 5. Dois moradores, uma reserva

- **Onde:** o índice `uma_reserva_ativa_por_area_e_data`, em `ESQUEMA`, e `criar_reserva`, em [`aurora/banco.py`](aurora/banco.py).
- **Como:** um índice único parcial sobre `(area, data)`, válido para reservas não canceladas. `criar_reserva` não confere a agenda antes: tenta o `INSERT`, e o SQLite recusa o segundo. A recusa vira `DataOcupada`, e a tool responde que a data está ocupada, com `200`.
- **Por que não depende do modelo:** a regra é do banco e vale para qualquer gravação. A conferência que `reservar_area` faz antes de pedir confirmação é só cortesia. As datas são normalizadas para `AAAA-MM-DD`, e o banco rejeita outro formato, para que a mesma data nunca seja gravada de duas formas.

## Como rodar

**Pré-requisitos:** [uv](https://docs.astral.sh/uv/getting-started/installation/) e uma chave do [Google AI Studio](https://aistudio.google.com/apikey). O uv baixa o Python 3.12 se ele não estiver instalado.

**1. Instalar e configurar**

```bash
uv sync
cp .env.example .env
```

| Variável do `.env` | Obrigatória | Uso |
| --- | --- | --- |
| `GOOGLE_API_KEY` | Sim | Chave do Google AI Studio. |
| `MODELO_PRINCIPAL` | Não | Modelo do agente principal. Em branco: `gemini-3.5-flash-lite`. |
| `MODELO_ESPECIALISTAS` | Não | Modelo dos especialistas. Em branco: `gemini-3.5-flash-lite`. |

**2. Restaurar os dados iniciais**

```bash
uv run python -m aurora.restaurar
```

Volta reservas e visitantes ao estado dos arquivos de `dados/`. As sessões são mantidas.

**3. Subir a API**

```bash
uv run python -m aurora
```

A API responde em <http://localhost:8000>, com documentação interativa em <http://localhost:8000/docs>. Para parar, use `Ctrl+C`.

Se o Gemini recusar uma chamada mesmo depois das novas tentativas automáticas, por limite de uso ou chave inválida, a rota responde `503` e o motivo aparece no log.
