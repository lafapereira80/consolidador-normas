# ia_erros.py - Classificação única dos erros de provedores de IA.
# Evita que um 403 "modelo fora do plano" (tier_not_allowed) ou 401 interrompa o fallback.
import re

RETENTAR = "retentar"          # 429/5xx/timeouts: tentar de novo com backoff
PULAR_MODELO = "pular_modelo"  # modelo indisponível neste plano/chave/formato: tentar o próximo modelo
PULAR_PROVEDOR = "pular_provedor"  # chave inválida/sem crédito: nem adianta tentar os outros modelos
COTA_DIARIA = "cota_diaria"    # cota diária esgotada: próximo modelo

_TIER = ("TIER_NOT_ALLOWED", "NOT AVAILABLE IN YOUR SUBSCRIPTION", "SUBSCRIPTION TIER", "NOT_ALLOWED",
         "MODEL_NOT_FOUND", "NOT_FOUND", "NOT A VALID MODEL", "DOES NOT EXIST", "DEPRECATED", "DECOMMISSIONED",
         "NO LONGER SUPPORTED", "NOT SUPPORTED", "PERMISSION_DENIED", "PERMISSION DENIED", "NO ACCESS TO MODEL",
         "UNSUPPORTED", "INVALID_ARGUMENT")
_AUTH = ("INVALID API KEY", "INVALID_API_KEY", "UNAUTHORIZED", "API KEY NOT VALID", "API_KEY_INVALID",
         "INCORRECT API KEY", "AUTHENTICATION", "INSUFFICIENT_QUOTA", "INSUFFICIENT CREDITS", "PAYMENT REQUIRED",
         "BILLING")


def _status(e):
    for attr in ("status_code", "code", "status"):
        v = getattr(e, attr, None)
        if isinstance(v, int):
            return v
    m = re.search(r"\bStatus[: ]+(\d{3})\b|\b(?:HTTP|Error code:?)\s*(\d{3})\b|^(\d{3})\b", str(e))
    if m:
        return int(next(g for g in m.groups() if g))
    return None


def classificar(e):
    s = str(e).upper()
    st = _status(e)
    if "PERDAY" in s.replace(" ", "") or "FREE_TIER" in s or "DAILY" in s and "QUOTA" in s:
        return COTA_DIARIA
    if any(k in s for k in _TIER) and st in (None, 400, 403, 404, 422):
        return PULAR_MODELO
    if st in (401,) or any(k in s for k in _AUTH):
        return PULAR_PROVEDOR
    if st in (402,):
        return PULAR_PROVEDOR
    if st == 403:
        return PULAR_MODELO
    if st in (404, 400, 422):
        return PULAR_MODELO
    if st in (408, 409, 425, 429, 500, 502, 503, 504, 529) or any(
            k in s for k in ("429", "RESOURCE_EXHAUSTED", "RATE_LIMIT", "CAPACITY", "503", "UNAVAILABLE", "OVERLOADED",
                             "TIMEOUT", "TIMED OUT", "CONNECTION", "DEADLINE")):
        return RETENTAR
    return PULAR_MODELO  # qualquer erro desconhecido: tenta o próximo modelo/provedor em vez de abortar


def resumo(e, limite=220):
    t = re.sub(r"\s+", " ", str(e)).strip()
    return t if len(t) <= limite else t[:limite] + "…"


def permanente(e):
    """True quando o erro indica indisponibilidade estável (plano/modelo/chave), válida de ser lembrada por alguns minutos."""
    s = str(e).upper()
    st = _status(e)
    return st in (401, 402, 403, 404) or any(k in s for k in _TIER[:-1] + _AUTH)
