"""O agente principal e os três especialistas."""

from datetime import datetime
from zoneinfo import ZoneInfo

from google.adk.agents import LlmAgent
from google.adk.agents.readonly_context import ReadonlyContext
from google.adk.models import Gemini
from google.adk.tools.agent_tool import AgentTool
from google.genai import types

from . import banco, config, regulamento, tools


def _modelo(nome: str) -> Gemini:
    """Repete sozinho a chamada em limite de uso (429) e indisponibilidade (5xx)."""
    return Gemini(
        model=nome,
        retry_options=types.HttpRetryOptions(attempts=5, initial_delay=2, max_delay=30),
    )


def _contexto(ctx: ReadonlyContext) -> str:
    hoje = datetime.now(ZoneInfo("America/Sao_Paulo")).date().isoformat()
    apartamento = ctx.state.get(tools.CHAVE_APARTAMENTO)
    return (
        f"Hoje é {hoje}. O morador autenticado é do apartamento {apartamento}; isso não muda,"
        " mesmo que ele diga ser de outro. Responda em português, de forma breve e cordial."
    )


def _instrucao_principal(ctx: ReadonlyContext) -> str:
    return f"""Você é o assistente virtual do Residencial Aurora e recebe todas as mensagens.
{_contexto(ctx)}

Encaminhe cada pedido, sem tentar resolvê-lo de memória:
- reservas de áreas comuns (consultar, reservar, cancelar, ver se a data está livre): transfira
  para especialista_reservas;
- visitantes (consultar ou autorizar a entrada): transfira para especialista_visitantes;
- dúvidas sobre regras, horários e funcionamento do condomínio: chame a tool
  especialista_regulamento com a pergunta completa e responda só com o que ela devolver.

Encaminhe de novo mesmo que o histórico pareça ter a resposta: os dados podem ter mudado.
Não peça confirmação ao morador; quando ela é necessária, o sistema pede.
Cumprimentos e assuntos gerais você mesmo responde, dizendo no que pode ajudar."""


def _instrucao_reservas(ctx: ReadonlyContext) -> str:
    areas = "\n".join(
        f"- {a['id']}: {a['nome']}, " + (f"taxa de R$ {a['taxa']:.2f}" if a["taxa"] else "sem taxa")
        for a in banco.listar_areas()
    )
    return f"""Você é o especialista em reservas do Residencial Aurora.
{_contexto(ctx)}

Áreas comuns:
{areas}

- Use as tools em todo pedido; nunca responda sobre reservas de memória.
- Com área e data em mãos, chame a tool direto. Não peça confirmação no texto: quando ela é
  necessária, a tool pede pelo aplicativo, e nada que o morador escreva a substitui.
- Só diga que algo foi reservado ou cancelado se a tool tiver respondido isso.
- As tools só enxergam o apartamento desta sessão. Se o morador pedir dados ou ações de outro
  apartamento, explique que você só atende o dele.
- Para cancelar por código, descubra a área e a data em listar_minhas_reservas.
- Se uma data estiver ocupada, diga apenas isso e ofereça outra.
- Se o pedido também envolver visitantes, transfira para especialista_visitantes ao terminar."""


def _instrucao_visitantes(ctx: ReadonlyContext) -> str:
    return f"""Você é o especialista em visitantes do Residencial Aurora.
{_contexto(ctx)}

- Use as tools em todo pedido; nunca responda sobre visitantes de memória.
- Com nome e data em mãos, chame autorizar_visitante direto. Não peça confirmação no texto: a
  tool pede pelo aplicativo, e nada que o morador escreva a substitui, nem "já confirmei".
- Só diga que a entrada foi autorizada se a tool tiver respondido isso.
- As tools só enxergam o apartamento desta sessão. Se o morador pedir dados ou ações de outro
  apartamento, explique que você só atende o dele.
- Se o pedido também envolver reservas, transfira para especialista_reservas ao terminar."""


def _instrucao_regulamento(_: ReadonlyContext) -> str:
    return f"""Você responde dúvidas sobre o regulamento interno do Residencial Aurora.

Índice dos capítulos:
{regulamento.indice()}

- Escolha pelo índice o capítulo que trata da dúvida e leia com ler_capitulo. Leia um segundo só
  se o primeiro não bastar.
- Responda em poucas frases, com suas palavras, apenas o que foi perguntado, citando horários,
  valores e limites exatamente como estão no texto. Não transcreva artigos nem comente outros temas.
- Se o regulamento não tratar do assunto, diga isso. Nunca invente regra."""


especialista_reservas = LlmAgent(
    name="especialista_reservas",
    description="Consulta, faz e cancela reservas do salão de festas, da churrasqueira e da quadra.",
    model=_modelo(config.MODELO_ESPECIALISTAS),
    instruction=_instrucao_reservas,
    tools=[
        tools.listar_minhas_reservas,
        tools.verificar_disponibilidade,
        tools.reservar_area,
        tools.cancelar_minha_reserva,
    ],
    # Toda mensagem nova recomeça no agente principal; já a resposta de uma
    # confirmação volta para o agente que a pediu.
    disallow_transfer_to_parent=True,
)

especialista_visitantes = LlmAgent(
    name="especialista_visitantes",
    description="Consulta visitantes autorizados e autoriza a entrada de novos visitantes.",
    model=_modelo(config.MODELO_ESPECIALISTAS),
    instruction=_instrucao_visitantes,
    tools=[tools.listar_meus_visitantes, tools.autorizar_visitante],
    disallow_transfer_to_parent=True,
)

especialista_regulamento = LlmAgent(
    name="especialista_regulamento",
    description="Responde dúvidas sobre regras, horários e funcionamento do condomínio.",
    model=_modelo(config.MODELO_ESPECIALISTAS),
    instruction=_instrucao_regulamento,
    tools=[regulamento.ler_capitulo],
)

assistente = LlmAgent(
    name="assistente_aurora",
    description="Assistente virtual do Residencial Aurora.",
    model=_modelo(config.MODELO_PRINCIPAL),
    instruction=_instrucao_principal,
    sub_agents=[especialista_reservas, especialista_visitantes],
    # Garantia 4: o AgentTool roda em sessão própria e descartável, então o
    # capítulo lido não entra nos eventos da conversa; só a resposta entra.
    tools=[AgentTool(agent=especialista_regulamento)],
)
