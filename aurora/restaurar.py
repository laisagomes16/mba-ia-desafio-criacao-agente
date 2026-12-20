"""Restaura reservas e visitantes: uv run python -m aurora.restaurar"""

from . import banco

if __name__ == "__main__":
    banco.restaurar()
    print("Dados restaurados a partir de dados/. As sessões foram mantidas.")
