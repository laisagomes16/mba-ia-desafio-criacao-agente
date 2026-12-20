"""Caminhos e variáveis de ambiente."""

import os
from pathlib import Path

from dotenv import load_dotenv

RAIZ = Path(__file__).resolve().parent.parent
load_dotenv(RAIZ / ".env")

# A chave é do Google AI Studio, não do Vertex AI.
os.environ.setdefault("GOOGLE_GENAI_USE_VERTEXAI", "FALSE")

DADOS = RAIZ / "dados"  # estado inicial, somente leitura
VAR = RAIZ / "var"  # tudo que a aplicação grava
BANCO_CONDOMINIO = VAR / "condominio.db"
BANCO_SESSOES = VAR / "sessoes.db"

MODELO_PRINCIPAL = os.getenv("MODELO_PRINCIPAL") or "gemini-3.5-flash-lite"
MODELO_ESPECIALISTAS = os.getenv("MODELO_ESPECIALISTAS") or "gemini-3.5-flash-lite"
