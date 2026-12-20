"""Consulta ao regulamento, um capítulo por vez."""

import re

from google.adk.tools import ToolContext

from . import config

MAX_CAPITULOS_POR_MENSAGEM = 2
# "temp:" vale só durante a mensagem atual; não é gravado na sessão.
CHAVE_LIDOS = "temp:capitulos_lidos"


def _separar_capitulos() -> dict[int, tuple[str, str]]:
    texto = (config.DADOS / "regulamento.md").read_text(encoding="utf-8")
    partes = re.split(r"^## (.+)$", texto, flags=re.MULTILINE)[1:]
    pares = zip(partes[::2], partes[1::2], strict=True)
    return {n: (titulo.strip(), corpo.strip()) for n, (titulo, corpo) in enumerate(pares, 1)}


_CAPITULOS = _separar_capitulos()


def indice() -> str:
    """Só os títulos, para o especialista escolher o que ler."""
    return "\n".join(f"{n}. {titulo}" for n, (titulo, _) in _CAPITULOS.items())


def ler_capitulo(numero: int, tool_context: ToolContext) -> dict:
    """Lê o texto de um capítulo do regulamento interno.

    Args:
        numero: Número do capítulo no índice.
    """
    if numero not in _CAPITULOS:
        return {"erro": "Capítulo inexistente. Escolha um número do índice."}
    lidos = list(tool_context.state.get(CHAVE_LIDOS, []))
    if numero not in lidos:
        if len(lidos) >= MAX_CAPITULOS_POR_MENSAGEM:
            return {"erro": "Limite de capítulos atingido. Responda com o que já foi lido."}
        tool_context.state[CHAVE_LIDOS] = [*lidos, numero]
    titulo, corpo = _CAPITULOS[numero]
    return {"titulo": titulo, "texto": corpo}
