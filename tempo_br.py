# tempo_br.py - Data e hora SEMPRE no horário de Brasília (America/Sao_Paulo), independente do fuso do servidor/banco (UTC).
from datetime import datetime, timezone, timedelta

try:
    from zoneinfo import ZoneInfo
    FUSO_BR = ZoneInfo("America/Sao_Paulo")
    datetime.now(FUSO_BR)
except Exception:
    FUSO_BR = timezone(timedelta(hours=-3))  # Brasil sem horário de verão desde 2019


def agora_br():
    return datetime.now(FUSO_BR)


def _para_dt(valor):
    if valor is None or valor == "":
        return None
    if isinstance(valor, datetime):
        dt = valor
    elif isinstance(valor, (int, float)):
        return datetime.fromtimestamp(valor, FUSO_BR)
    else:
        s = str(valor).strip().replace("Z", "+00:00")
        try:
            dt = datetime.fromisoformat(s.replace(" ", "T", 1) if "T" not in s and " " in s else s)
        except Exception:
            return None
    if dt.tzinfo is None:       # timestamps do Supabase sem fuso são UTC
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(FUSO_BR)


def fmt_br(valor, formato="%d/%m/%Y %H:%M:%S", vazio="—"):
    """Aceita epoch (time.time()), datetime ou string ISO do banco e devolve no horário de Brasília."""
    dt = _para_dt(valor)
    return dt.strftime(formato) if dt else vazio
