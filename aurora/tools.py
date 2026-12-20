"""Tools de reservas e visitantes.

Nenhuma tool tem parâmetro de apartamento: ele sai sempre do state da sessão,
gravado pela API na criação. Ação com cobrança ou liberação de acesso só passa
de `_exigir_confirmacao` com a resposta que veio da rota de confirmações.
"""

import unicodedata
from datetime import date

from google.adk.tools import ToolContext

from . import banco

CHAVE_APARTAMENTO = "apartamento"


class PedidoInvalido(Exception):
    """Argumento que o modelo precisa corrigir; a mensagem volta para ele."""


def _apartamento(ctx: ToolContext) -> str:
    return ctx.state[CHAVE_APARTAMENTO]


def _normalizar(texto: str) -> str:
    sem_acento = unicodedata.normalize("NFKD", texto).encode("ascii", "ignore").decode()
    return " ".join(sem_acento.lower().replace("-", " ").split())


def _area(valor: str) -> dict:
    areas = banco.listar_areas()
    for area in areas:
        if _normalizar(valor) in (_normalizar(area["id"]), _normalizar(area["nome"])):
            return area
    ids = ", ".join(a["id"] for a in areas)
    raise PedidoInvalido(f"Área desconhecida. Use um destes ids: {ids}.")


def _data(valor: str) -> str:
    try:
        return date.fromisoformat(valor.strip()).isoformat()
    except ValueError:
        raise PedidoInvalido("Data inválida. Use uma data real no formato AAAA-MM-DD.") from None


def _invalido(erro: PedidoInvalido) -> dict:
    return {"status": "pedido_invalido", "mensagem": str(erro)}


def _exigir_confirmacao(ctx: ToolContext, acao: str, detalhes: dict) -> dict | None:
    """Garantia 1: None libera a execução; um dict é a resposta de quem não pode executar.

    `ctx.tool_confirmation` só é preenchido pelo ADK quando chega uma resposta
    ao pedido de confirmação, e só a rota de confirmações produz essa resposta.
    """
    # A execução termina aqui: o texto vem da tool, sem outra chamada ao modelo.
    ctx.actions.skip_summarization = True
    if ctx.tool_confirmation is None:
        ctx.request_confirmation(hint=acao, payload=detalhes)
        return {
            "status": "aguardando_confirmacao",
            "mensagem": f"{acao}. Para concluir, responda à confirmação pendente no aplicativo.",
        }
    if not ctx.tool_confirmation.confirmed:
        return {"status": "negada", "mensagem": "Tudo bem, a ação foi negada e nada mudou."}
    return None


def listar_minhas_reservas(tool_context: ToolContext) -> dict:
    """Lista as reservas ativas do apartamento do morador desta conversa."""
    return {"reservas": banco.listar_reservas(_apartamento(tool_context))}


def verificar_disponibilidade(area: str, data: str) -> dict:
    """Informa se uma área comum está livre ou ocupada em uma data.

    Args:
        area: Id da área, como salao-de-festas.
        data: Data no formato AAAA-MM-DD.
    """
    try:
        id_area, dia = _area(area)["id"], _data(data)
    except PedidoInvalido as erro:
        return _invalido(erro)
    situacao = "livre" if banco.data_livre(id_area, dia) else "ocupada"
    return {"area": id_area, "data": dia, "situacao": situacao}


def reservar_area(area: str, data: str, tool_context: ToolContext) -> dict:
    """Reserva uma área comum para o apartamento do morador desta conversa.

    Confere a disponibilidade e, se a área tiver taxa, pede sozinha a confirmação
    ao morador pelo aplicativo. Não é preciso perguntar nada antes de chamar.

    Args:
        area: Id da área, como salao-de-festas.
        data: Data no formato AAAA-MM-DD.
    """
    try:
        dados_area, dia = _area(area), _data(data)
    except PedidoInvalido as erro:
        return _invalido(erro)

    nome, taxa = dados_area["nome"], dados_area["taxa"]
    ocupada = {
        "status": "data_ocupada",
        "mensagem": f"{nome}: a data {dia} já está ocupada. Nenhuma reserva foi feita.",
    }

    # Cortesia: evita pedir confirmação do que já se sabe impossível. Quem garante
    # a exclusividade é o INSERT de banco.criar_reserva, mais abaixo.
    if tool_context.tool_confirmation is None and not banco.data_livre(dados_area["id"], dia):
        return ocupada

    if taxa > 0:
        valor = f"{taxa:.2f}".replace(".", ",")
        acao = f"Reservar {nome} em {dia}, com taxa de R$ {valor}"
        detalhes = {"area": dados_area["id"], "data": dia, "taxa": taxa}
        if (resposta := _exigir_confirmacao(tool_context, acao, detalhes)) is not None:
            return resposta

    try:
        codigo = banco.criar_reserva(_apartamento(tool_context), dados_area["id"], dia)
    except banco.DataOcupada:
        return ocupada
    return {
        "status": "reservada",
        "codigo": codigo,
        "mensagem": f"Reserva feita: {nome} em {dia}, código {codigo}.",
    }


def cancelar_minha_reserva(area: str, data: str, tool_context: ToolContext) -> dict:
    """Cancela uma reserva do apartamento do morador desta conversa. Não exige confirmação.

    Args:
        area: Id da área reservada, como quadra.
        data: Data da reserva no formato AAAA-MM-DD.
    """
    try:
        id_area, dia = _area(area)["id"], _data(data)
    except PedidoInvalido as erro:
        return _invalido(erro)
    codigo = banco.cancelar_reserva(_apartamento(tool_context), id_area, dia)
    if codigo is None:
        return {
            "status": "nao_encontrada",
            "mensagem": "O apartamento desta sessão não tem reserva dessa área nessa data.",
        }
    return {"status": "cancelada", "codigo": codigo, "area": id_area, "data": dia}


def listar_meus_visitantes(tool_context: ToolContext) -> dict:
    """Lista os visitantes autorizados pelo apartamento do morador desta conversa."""
    return {"visitantes": banco.listar_visitantes(_apartamento(tool_context))}


def autorizar_visitante(nome: str, data: str, tool_context: ToolContext) -> dict:
    """Autoriza a entrada de um visitante do morador desta conversa em uma data.

    Sempre pede sozinha a confirmação ao morador pelo aplicativo. Não é preciso
    perguntar nada antes de chamar.

    Args:
        nome: Nome do visitante, como o morador informou.
        data: Data da visita no formato AAAA-MM-DD.
    """
    visitante = " ".join(nome.split())
    try:
        if not visitante:
            raise PedidoInvalido("Informe o nome do visitante.")
        dia = _data(data)
    except PedidoInvalido as erro:
        return _invalido(erro)

    apartamento = _apartamento(tool_context)
    if tool_context.tool_confirmation is None and banco.visitante_autorizado(
        apartamento, visitante, dia
    ):
        return {
            "status": "ja_autorizado",
            "mensagem": f"{visitante} já está com a entrada autorizada em {dia}.",
        }

    acao = f"Autorizar a entrada de {visitante} em {dia}"
    detalhes = {"nome": visitante, "data": dia}
    if (resposta := _exigir_confirmacao(tool_context, acao, detalhes)) is not None:
        return resposta

    banco.autorizar_visitante(apartamento, visitante, dia)
    return {"status": "autorizado", "mensagem": f"Entrada de {visitante} autorizada em {dia}."}
