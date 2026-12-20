"""Execução do assistente: Runner, sessões persistidas e confirmações pendentes."""

import asyncio
from collections import defaultdict

from google.adk.apps import App
from google.adk.events import Event
from google.adk.runners import Runner
from google.adk.sessions import Session
from google.adk.sessions.sqlite_session_service import SqliteSessionService
from google.genai import types

from . import config
from .agentes import assistente
from .tools import CHAVE_APARTAMENTO

NOME_APP = "residencial_aurora"
# O contrato identifica a conversa só pelo session_id; quem é o morador está no state.
USUARIO = "morador"
PEDIDO_DE_CONFIRMACAO = "adk_request_confirmation"
SEM_RESPOSTA = "Não consegui concluir o pedido agora. Pode tentar de novo?"


class SessaoInexistente(Exception):
    pass


class ConfirmacaoNaoPendente(Exception):
    pass


config.VAR.mkdir(exist_ok=True)
_sessoes = SqliteSessionService(str(config.BANCO_SESSOES))
_runner = Runner(app=App(name=NOME_APP, root_agent=assistente), session_service=_sessoes)
# Uma execução por vez em cada sessão; sessões diferentes rodam em paralelo.
_travas: defaultdict[str, asyncio.Lock] = defaultdict(asyncio.Lock)


async def criar_sessao(apartamento: str) -> str:
    """Garantia 2: único lugar que define o apartamento da sessão."""
    sessao = await _sessoes.create_session(
        app_name=NOME_APP, user_id=USUARIO, state={CHAVE_APARTAMENTO: apartamento}
    )
    return sessao.id


async def obter_sessao(session_id: str) -> Session:
    sessao = await _sessoes.get_session(
        app_name=NOME_APP, user_id=USUARIO, session_id=session_id
    )
    if sessao is None:
        raise SessaoInexistente
    return sessao


def _pendentes(sessao: Session) -> dict[str, types.FunctionCall]:
    """Pedidos de confirmação feitos pelo ADK na sessão e ainda sem resposta."""
    pedidos: dict[str, types.FunctionCall] = {}
    for evento in sessao.events:
        for chamada in evento.get_function_calls():
            # O ADK marca os pedidos dele como long running; uma chamada com o
            # mesmo nome inventada pelo modelo não tem essa marca.
            if chamada.name == PEDIDO_DE_CONFIRMACAO and chamada.id in (
                evento.long_running_tool_ids or ()
            ):
                pedidos[chamada.id] = chamada
        if evento.author == "user":
            for resposta in evento.get_function_responses():
                pedidos.pop(resposta.id, None)
    return pedidos


def _descrever(chamada: types.FunctionCall) -> dict:
    confirmacao = chamada.args["toolConfirmation"]
    return {
        "id": chamada.id,
        "acao": confirmacao["hint"],
        "detalhes": confirmacao["payload"],
    }


def _texto(eventos: list[Event]) -> str:
    trechos = []
    for evento in eventos:
        if evento.content and evento.content.parts:
            trechos += [p.text for p in evento.content.parts if p.text and not p.thought]
        if evento.actions.skip_summarization:
            trechos += [
                r.response["mensagem"]
                for r in evento.get_function_responses()
                if r.response and "mensagem" in r.response
            ]
    return "\n".join(t.strip() for t in trechos if t.strip())


async def _executar(session_id: str, parte: types.Part) -> tuple[dict, list[Event]]:
    eventos = [
        evento
        async for evento in _runner.run_async(
            user_id=USUARIO,
            session_id=session_id,
            new_message=types.Content(role="user", parts=[parte]),
        )
    ]
    pendentes = _pendentes(await obter_sessao(session_id))
    resposta = {
        "resposta": _texto(eventos) or SEM_RESPOSTA,
        "confirmacoes_pendentes": [_descrever(c) for c in pendentes.values()],
    }
    return resposta, eventos


async def enviar_mensagem(session_id: str, texto: str) -> dict:
    await obter_sessao(session_id)
    async with _travas[session_id]:
        # A mensagem do morador entra sempre como texto, nunca como function_response.
        resposta, _ = await _executar(session_id, types.Part(text=texto))
    return resposta


async def responder_confirmacao(session_id: str, id_confirmacao: str, confirmado: bool) -> dict:
    await obter_sessao(session_id)
    async with _travas[session_id]:
        pedido = _pendentes(await obter_sessao(session_id)).get(id_confirmacao)
        if pedido is None:
            raise ConfirmacaoNaoPendente
        resposta, eventos = await _executar(
            session_id,
            types.Part(
                function_response=types.FunctionResponse(
                    id=id_confirmacao,
                    name=PEDIDO_DE_CONFIRMACAO,
                    response={"confirmed": confirmado},
                )
            ),
        )
    # Se a resposta não chegasse ao agente certo, a tool não rodaria e nada
    # avisaria: melhor um erro explícito do que um 200 enganoso.
    id_original = pedido.args["originalFunctionCall"]["id"]
    if not any(r.id == id_original for e in eventos for r in e.get_function_responses()):
        raise RuntimeError(f"A confirmação {id_confirmacao} não retomou a tool pendente.")
    return resposta
