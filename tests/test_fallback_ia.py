"""Valida o fallback de IA: 403 tier_not_allowed na Mistral deve cair para o próximo modelo/provedor, sem abortar."""
import json, os, sys, threading, time, types as _t
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from pydantic import BaseModel, ValidationError

st = _t.SimpleNamespace(toast=lambda *a, **k: None)
ERRO_TIER = Exception('API error occurred: Status 403. Body: {"object":"error","message":"This model is not available in your subscription tier","type":"tier_not_allowed","code":"1910","raw_status_code":403}')

src = open(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "pages", "3_Consolidar_Norma.py"), encoding="utf-8").read()
ini = src.index("from ia_erros import"); fim = src.index("def _itens_para_parts_gemini")
blk = src[ini:fim] + src[src.index("def _chamar_por_motor"):src.index("@st.cache_data(show_spinner=False, max_entries=30)\ndef _extrair_cache")]
ns = dict(st=st, time=time, json=json, threading=threading, ValidationError=ValidationError,
          _espera=lambda t: 0, _itens_para_texto_e_imagens=lambda itens: ("", []),
          PROVEDORES_IA={"A": {"motor": "mistral", "modelos": ["m-large", "m-small"], "visao": True},
                         "B": {"motor": "groq", "modelos": ["g1"], "visao": True}},
          obter_chave_provedor=lambda n: "k", _chamar_gemini=None)
exec(blk, ns)

class R(BaseModel): x: int
chamadas = []
def fake(motor, chave, itens, schema, thinking, modelos):
    for m in modelos:
        chamadas.append(m)
        if m == "m-large": continue
    return R(x=1)

# 1) laço de modelos: large dá 403, small responde
def chamar(modelo):
    chamadas.append(modelo)
    if modelo == "m-large": raise ERRO_TIER
    return R(x=7)
assert ns["_laco_modelos"]("Mistral AI", ["m-large", "m-small"], chamar, "fila").x == 7
assert chamadas == ["m-large", "m-small"]
# 2) modelo bloqueado não é reenviado
chamadas.clear()
assert ns["_laco_modelos"]("Mistral AI", ["m-large", "m-small"], chamar, "fila").x == 7
assert chamadas == ["m-small"], chamadas
# 3) todos falham -> mensagem com os motivos; e fallback para outro provedor
ns["_chamar_por_motor"] = lambda motor, *a: (_ for _ in ()).throw(ERRO_TIER) if motor == "mistral" else R(x=3)
r = ns["executar_com_fallback"]("k", ["t"], R, "A")
assert json.loads(r.text) == {"x": 3}
ns["_chamar_por_motor"] = lambda *a: (_ for _ in ()).throw(ERRO_TIER)
try:
    ns["executar_com_fallback"]("k", ["t"], R, "A"); raise SystemExit("deveria falhar")
except Exception as e:
    assert "tier" in str(e).lower() and "A:" in str(e) and "B:" in str(e), str(e)
print("OK")
