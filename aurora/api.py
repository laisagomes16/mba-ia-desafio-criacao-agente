"""API do assistente, conforme o contrato do desafio."""

import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse
from google.genai.errors import APIError
from pydantic import BaseModel, StrictBool

from . import banco, conversa

logger = logging.getLogger(__name__)


class NovaSessao(BaseModel):
    apartamento: str


class Mensagem(BaseModel):
    texto: str


class RespostaConfirmacao(BaseModel):
    id: str
    confirmado: StrictBool


@asynccontextmanager
async def _ciclo_de_vida(_: FastAPI) -> AsyncIterator[None]:
    banco.preparar()
    yield


app = FastAPI(title="Assistente do Residencial Aurora", lifespan=_ciclo_de_vida)


@app.exception_handler(conversa.SessaoInexistente)
async def _sessao_inexistente(_: Request, __: Exception) -> JSONResponse:
    return JSONResponse({"detail": "Sessão não encontrada."}, status_code=404)


@app.exception_handler(conversa.ConfirmacaoNaoPendente)
async def _confirmacao_nao_pendente(_: Request, __: Exception) -> JSONResponse:
    return JSONResponse(
        {"detail": "Não existe confirmação pendente com esse id nesta sessão."}, status_code=409
    )


@app.exception_handler(APIError)
async def _modelo_indisponivel(_: Request, erro: APIError) -> JSONResponse:
    logger.error("Falha na chamada ao Gemini: %s", erro)
    return JSONResponse(
        {"detail": f"O Gemini recusou a chamada (código {erro.code}). Veja o log da API."},
        status_code=503,
    )


def _exigir_apartamento(numero: str) -> None:
    if not banco.apartamento_existe(numero):
        raise HTTPException(404, "Apartamento não encontrado.")


@app.post("/sessoes", status_code=201)
async def criar_sessao(corpo: NovaSessao) -> dict:
    _exigir_apartamento(corpo.apartamento)
    return {"session_id": await conversa.criar_sessao(corpo.apartamento)}


@app.post("/sessoes/{session_id}/mensagens")
async def enviar_mensagem(session_id: str, corpo: Mensagem) -> dict:
    return await conversa.enviar_mensagem(session_id, corpo.texto)


@app.post("/sessoes/{session_id}/confirmacoes")
async def responder_confirmacao(session_id: str, corpo: RespostaConfirmacao) -> dict:
    return await conversa.responder_confirmacao(session_id, corpo.id, corpo.confirmado)


@app.get("/sessoes/{session_id}/eventos")
async def listar_eventos(session_id: str) -> list[dict]:
    sessao = await conversa.obter_sessao(session_id)
    return [e.model_dump(mode="json", by_alias=True, exclude_none=True) for e in sessao.events]


@app.get("/apartamentos/{numero}/reservas")
def listar_reservas(numero: str) -> list[dict]:
    _exigir_apartamento(numero)
    return banco.listar_reservas(numero)


@app.get("/apartamentos/{numero}/visitantes")
def listar_visitantes(numero: str) -> list[dict]:
    _exigir_apartamento(numero)
    return banco.listar_visitantes(numero)
