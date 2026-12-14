# app.py - Página principal: login + "Identificar e Cruzar"
import streamlit as st
import os
import re
import json
import time
import base64
import threading
from html import escape
from typing import Optional, List
from concurrent.futures import ThreadPoolExecutor, as_completed

from streamlit.runtime.scriptrunner import add_script_run_ctx, get_script_run_ctx
import fitz  # PyMuPDF
from google import genai
from google.genai import types
from pydantic import BaseModel, Field, ValidationError

try:
    from groq import Groq
except ImportError:
    Groq = None
try:
    from mistralai import Mistral
except ImportError:
    try:
        from mistralai.client import Mistral
    except ImportError:
        Mistral = None
try:
    from openai import OpenAI
except ImportError:
    OpenAI = None

from auth_utils import gerar_hash_senha, verificar_senha
from menu_utils import configurar_pagina, renderizar_cabecalho, renderizar_menu, processar_cookies
from db_utils import obter_supabase, obter_repositorio, kpis_cache
import concorrencia as conc
import ui_theme as ui
from tempo_br import fmt_br
import copy
import exportacao

configurar_pagina("Identificar e Cruzar", "⚖️")

supabase = obter_supabase()
repo = obter_repositorio()


def _com_vaga(fn, *a, **kw):
    """Toda chamada de IA passa por um semáforo GLOBAL: 2+ usuários processando juntos não estouram a cota do provedor."""
    with conc.vaga_ia():
        return fn(*a, **kw)


# =====================================================================
# LOGIN
# =====================================================================
def autenticar(usuario, senha):
    """Retorna (ok, mensagem, papel, nome_canonico)."""
    usuario = (usuario or "").strip()
    if not usuario or not senha:
        return False, "Informe usuário e senha.", None, None
    reg = conc.registro()
    espera = reg.segundos_bloqueado(usuario)
    if espera:
        return False, f"Muitas tentativas incorretas. Aguarde {espera}s para tentar novamente.", None, None
    if not supabase:
        return False, "Erro de conexão com o banco de dados.", None, None
    try:
        res = supabase.table("usuarios").select("*").eq("username", usuario).execute()
    except Exception as e:
        return False, f"Erro ao verificar credenciais: {e}", None, None
    if res.data:
        row = res.data[0]
        ok, precisa_migrar = verificar_senha(senha, row.get("password_hash"))
        if ok:
            if precisa_migrar:
                try:
                    supabase.table("usuarios").update({"password_hash": gerar_hash_senha(senha)}).eq("id", row["id"]).execute()
                except Exception:
                    pass
            nome = row.get("username") or usuario
            papel_db = str(row.get("role") or row.get("papel") or "").lower()
            papel = "admin" if (papel_db == "admin" or nome.lower() == "admin") else "usuario"
            return True, "", papel, nome
    bloqueio = reg.registrar_falha(usuario)
    if bloqueio:
        return False, f"Muitas tentativas incorretas. Acesso bloqueado por {bloqueio}s.", None, None
    return False, "Usuário ou senha incorretos.", None, None


conc.restaurar_sessao_por_cookie()
if not st.session_state.get("autenticado", False):
    processar_cookies()
    with st.container(key="login_shell"):
        col_e, col_d = st.columns([1.12, 0.88], gap="small")
        with col_e:
            with st.container(key="login_left"):
                st.markdown(f"""
{ui.marca("Normas e Atos")}
<div class="cn-lg-titulo">Normas sempre <em>consolidadas</em>,<br>sem retrabalho.</div>
<p class="cn-lg-sub">Leia atos em PDF, descubra o que eles alteram ou revogam e gere as versões alterada e consolidada com taxação automática.</p>
<ul class="cn-lg-lista">
  <li><span class="cn-ico-box">{ui.icone("search", 18)}</span>Identifica atos alteradores e cruza com o banco</li>
  <li><span class="cn-ico-box">{ui.icone("merge", 18)}</span>Aplica alterações em ordem cronológica</li>
  <li><span class="cn-ico-box">{ui.icone("shield", 18)}</span>Vários usuários trabalhando ao mesmo tempo, com segurança</li>
</ul>
<div class="cn-demo" aria-hidden="true">
  <div class="t">Art. 4º · demonstração</div>
  <span class="velho">Art. 4º O prazo de instrução é de trinta dias.</span>
  <span class="novo">Art. 4º O prazo de instrução é de sessenta dias. <span class="nota">(Redação dada pelo Art. 2º da Portaria nº 30/PGJM)</span></span>
</div>
""", unsafe_allow_html=True)
        with col_d:
            with st.container(key="login_right"):
                st.markdown('<div class="cn-lg-saud">Bem-vindo de volta</div><p>Acesse com seu usuário institucional.</p>', unsafe_allow_html=True)
                with st.form("form_login", border=False):
                    usuario = st.text_input("Usuário", placeholder="ex.: maria.silva", autocomplete="username")
                    senha = st.text_input("Senha", type="password", placeholder="Sua senha", autocomplete="current-password")
                    entrar = st.form_submit_button("Entrar no sistema", type="primary", use_container_width=True, icon=":material/login:")
                if entrar:
                    with st.spinner("Verificando credenciais..."):
                        ok, msg, papel, nome = autenticar(usuario, senha)
                    if ok:
                        conc.iniciar_sessao(nome, papel)
                        st.rerun()
                    else:
                        st.error(msg, icon=":material/error:")
                st.markdown(f'<div class="cn-seguro">{ui.icone("lock", 15)} Conexão protegida · senhas com PBKDF2 · sessões independentes por usuário</div>', unsafe_allow_html=True)
    st.stop()

processar_cookies()

# =====================================================================
# APÓS LOGIN: IDENTIFICAR E CRUZAR
# =====================================================================
renderizar_menu("inicio")
if not supabase:
    st.error("Não foi possível conectar ao Supabase. Verifique os Secrets (supabase.url / supabase.key).", icon=":material/cloud_off:")
    st.stop()

# ----------------- HUB MULTI-IA (mesmos provedores do Autopilot) -----------------
from ia_config import PROVEDORES_IA

def submit_com_contexto(executor, fn, *args, **kwargs):
    ctx = get_script_run_ctx()
    def _wrapper(*a, **kw):
        if ctx is not None:
            add_script_run_ctx(threading.current_thread(), ctx)
        return fn(*a, **kw)
    return executor.submit(_wrapper, *args, **kwargs)

def obter_chave_provedor(nome_provedor):
    cfg = PROVEDORES_IA[nome_provedor]
    try:
        return st.secrets[cfg["secret"]]
    except Exception:
        try:
            return st.secrets["api_keys"][cfg["secret"]]
        except Exception:
            return os.environ.get(cfg["secret"], "")

# ----------------- INSTRUÇÃO DE SISTEMA (IDENTIFICAÇÃO) -----------------
SYSTEM_INSTRUCTION_IDENTIFICACAO = """
Você é um Especialista Sênior em Técnica Legislativa do Poder Público brasileiro, com domínio do
Manual de Redação da Presidência da República. Sua única tarefa aqui é IDENTIFICAR metadados do
documento e detectar se ele ALTERA, ACRESCENTA ou REVOGA (parcial ou integralmente) algum outro Ato
normativo (Lei, Decreto, Resolução, Portaria, Enunciado, Instrução Normativa etc.). NÃO transcreva o
conteúdo integral do documento. Regras obrigatórias:

1. IDENTIFICAÇÃO DO PRÓPRIO DOCUMENTO:
   - 'tipo_documento': espécie normativa em maiúsculas (ex.: "PORTARIA", "RESOLUÇÃO", "DECRETO").
   - 'numero_documento': número/identificador tal como grafado (ex.: "30/PGJM").
   - 'orgao_emissor': sigla/nome do órgão emissor.
   - 'data_assinatura': data de assinatura no formato ESTRITO YYYY-MM-DD.
   - 'nome_padronizado': nome padronizado único no formato
     "<TIPO> Nº <NÚMERO>, de <DATA POR EXTENSO>" (ex.: "PORTARIA Nº 30/PGJM, de 20 de maio de 2026"),
     seguindo o Manual de Redação da Presidência da República.
   - 'ementa': resumo descritivo do objeto da norma, se houver (senão string vazia).

2. DETECÇÃO DE ALTERAÇÃO/REVOGAÇÃO (leia TODO o documento: preâmbulo, considerandos, artigos e
   disposições finais — a menção pode estar em qualquer parte, ex.: "Fica alterado o art. 5º da
   Portaria nº 10/PGJ...", "Revoga-se a Portaria nº 8/PGJM...", "Ficam revogados os incisos II e III
   do art. 4º..."):
   - 'e_documento_alterador': true se o documento altera, acrescenta ou revoga (total ou parcialmente)
     qualquer outro ato; caso contrário false.
   - 'atos_referenciados': uma entrada para CADA ato distinto afetado, contendo:
       - 'tipo_operacao': exatamente um destes: "altera", "acrescenta", "revoga_parcial",
         "revoga_integral".
       - 'tipo_ato_afetado': espécie do ato afetado (ex.: "PORTARIA").
       - 'numero_ato_afetado': número do ato afetado tal como citado no texto (ex.: "10/PGJ").
       - 'dispositivo_afetado': o dispositivo específico afetado, se citado (ex.: "Art. 5º, inciso III");
         null se a revogação for integral ou o dispositivo não for especificado.
       - 'resumo_alteracao': resumo curto (uma frase) do que muda.
   - Se o documento não alterar/revogar nada, 'atos_referenciados' deve ser uma lista vazia.

3. NUNCA invente números ou tipos de atos que não estejam explicitamente citados no texto.
"""

def _prompt_schema_json(response_schema):
    esquema = response_schema.model_json_schema()
    return (
        "\n\nRESPONDA EXCLUSIVAMENTE COM UM OBJETO JSON VÁLIDO (sem markdown, sem ```json, sem comentários, "
        "sem texto antes ou depois) que obedeça RIGOROSAMENTE a este JSON Schema:\n"
        + json.dumps(esquema, ensure_ascii=False)
    )

def _extrair_json_bruto(texto):
    if not texto:
        raise Exception("Resposta vazia da IA.")
    t = texto.strip()
    t = re.sub(r'^```(json)?', '', t.strip(), flags=re.IGNORECASE).strip()
    t = re.sub(r'```$', '', t.strip()).strip()
    inicio = t.find('{')
    fim = t.rfind('}')
    if inicio == -1 or fim == -1:
        raise Exception("A IA não retornou um JSON reconhecível.")
    return t[inicio:fim + 1]

def _itens_para_texto_e_imagens(itens):
    textos, imagens = [], []
    for it in itens:
        if isinstance(it, dict) and it.get("tipo") == "imagem":
            imagens.append((it["mime"], it["dados"]))
        elif isinstance(it, str):
            textos.append(it)
    return "\n\n".join(textos), imagens

_clientes_ia, _clientes_lock = {}, threading.Lock()

def _cliente(chave_cache, fabrica):
    with _clientes_lock:
        if chave_cache not in _clientes_ia:
            _clientes_ia[chave_cache] = fabrica()
        return _clientes_ia[chave_cache]

def _espera(tentativa):
    return min(tentativa * 3, 10)

_TIMEOUT_IA_S = 180

from ia_erros import classificar, permanente, resumo, RETENTAR, PULAR_PROVEDOR, COTA_DIARIA

_bloqueios, _bloqueios_lock = {}, threading.Lock()
_TTL_MODELO_S = 1800   # modelo fora do plano/inexistente: não insistir por 30 min
_TTL_PROVEDOR_S = 600  # provedor sem chave válida/sem modelos utilizáveis: não insistir por 10 min

def _bloqueado(chave):
    with _bloqueios_lock:
        ate = _bloqueios.get(chave)
        if ate and ate > time.time(): return True
        _bloqueios.pop(chave, None)
        return False

def _bloquear(chave, ttl):
    with _bloqueios_lock:
        _bloqueios[chave] = time.time() + ttl

def _laco_modelos(rotulo, modelos, chamar, fila_msg):
    """Percorre os modelos do provedor. 429/5xx => backoff; 403/404/tier/formato => próximo modelo; 401/402 => abandona o provedor.
    Nunca aborta no primeiro erro desconhecido (antes um 403 de plano interrompia o fallback inteiro)."""
    erros = []
    for modelo in modelos:
        if _bloqueado((rotulo, modelo)):
            erros.append(f"{modelo}: indisponível neste plano (ignorado temporariamente)")
            continue
        for tentativa in range(1, 4):
            try:
                return chamar(modelo)
            except Exception as e:
                formato = isinstance(e, (ValidationError, json.JSONDecodeError))
                tipo = "formato" if formato else classificar(e)
                erros.append(f"{modelo}: {resumo(e)}")
                if tipo == RETENTAR and tentativa < 3:
                    st.toast(f"⚡ {fila_msg} ({modelo}). Tentativa {tentativa}/3...", icon="⏳")
                    time.sleep(_espera(tentativa)); continue
                if tipo == PULAR_PROVEDOR:
                    _bloquear((rotulo, "*"), _TTL_PROVEDOR_S)
                    raise Exception(f"{rotulo}: chave/credencial recusada ({resumo(e)})")
                if tipo != "formato" and tipo != RETENTAR and permanente(e):
                    _bloquear((rotulo, modelo), _TTL_MODELO_S)
                st.toast(f"⚠️ {modelo} indisponível ({'cota diária' if tipo == COTA_DIARIA else 'plano/formato'}). Pulando...", icon="⏭️")
                break
    raise Exception(f"{rotulo}: todos os modelos falharam. " + " | ".join(erros[-4:]))

def _itens_para_parts_gemini(itens):
    partes = []
    for it in itens:
        if isinstance(it, dict) and it.get("tipo") == "imagem":
            partes.append(types.Part.from_bytes(data=it["dados"], mime_type=it["mime"]))
        elif isinstance(it, str):
            partes.append(it)
    return partes

def _validar_resposta_gemini(resp):
    candidatos = getattr(resp, "candidates", None) or []
    if candidatos:
        finish = getattr(candidatos[0], "finish_reason", None)
        finish_str = str(finish) if finish else ""
        if "MAX_TOKENS" in finish_str: raise Exception("A resposta da IA foi cortada por limite de tokens.")
        if "SAFETY" in finish_str or "PROHIBITED" in finish_str: raise Exception("Bloqueado por política de segurança.")
    if not getattr(resp, "text", None): raise Exception("Resposta vazia da IA.")

def _chamar_gemini(chave, itens, response_schema, modelos, thinking_level="low"):
    client = _cliente(("gemini", chave), lambda: genai.Client(api_key=chave, http_options=types.HttpOptions(timeout=_TIMEOUT_IA_S * 1000)))
    contents = _itens_para_parts_gemini(itens)
    def _config(com_thinking):
        kw = dict(response_mime_type="application/json", response_schema=response_schema, system_instruction=SYSTEM_INSTRUCTION_IDENTIFICACAO)
        if com_thinking:
            kw["thinking_config"] = types.ThinkingConfig(thinking_level=thinking_level)
        return types.GenerateContentConfig(**kw)
    def _um_modelo(modelo):
        try:
            resp = _com_vaga(client.models.generate_content, model=modelo, contents=contents, config=_config(True))
        except Exception as e:
            if "THINKING" not in str(e).upper(): raise
            resp = _com_vaga(client.models.generate_content, model=modelo, contents=contents, config=_config(False))  # modelo sem 'thinking_level'
        _validar_resposta_gemini(resp)
        return response_schema.model_validate(json.loads(resp.text))
    return _laco_modelos("Google Gemini", modelos, _um_modelo, "Fila no Google")

def _montar_mensagens_openai_like(itens, response_schema):
    texto, imagens = _itens_para_texto_e_imagens(itens)
    texto += _prompt_schema_json(response_schema)
    conteudo_usuario = [{"type": "text", "text": texto}]
    for mime, dados in imagens:
        b64 = base64.b64encode(dados).decode()
        conteudo_usuario.append({"type": "image_url", "image_url": {"url": f"data:{mime};base64,{b64}"}})
    mensagens = [
        {"role": "system", "content": SYSTEM_INSTRUCTION_IDENTIFICACAO},
        {"role": "user", "content": conteudo_usuario if imagens else texto},
    ]
    return mensagens

def _resposta_openai_like(resp, response_schema):
    bruto = _extrair_json_bruto(resp.choices[0].message.content)
    return response_schema.model_validate(json.loads(bruto))

def _chamar_groq(chave, itens, response_schema, modelos):
    if not PROVEDORES_IA["Groq (GPT-OSS)"].get("visao", True) and _itens_para_texto_e_imagens(itens)[1]:
        raise Exception("Groq (GPT-OSS) não processa imagens (modelos somente texto); usando outro provedor.")
    if Groq is None: raise Exception("Biblioteca 'groq' não instalada no servidor.")
    client = _cliente(("groq", chave), lambda: Groq(api_key=chave, timeout=_TIMEOUT_IA_S, max_retries=0))
    mensagens = _montar_mensagens_openai_like(itens, response_schema)
    def _um(modelo):
        resp = _com_vaga(client.chat.completions.create, model=modelo, messages=mensagens, response_format={"type": "json_object"}, temperature=0.1)
        return _resposta_openai_like(resp, response_schema)
    return _laco_modelos("Groq", modelos, _um, "Fila na Groq")

def _chamar_openrouter(chave, itens, response_schema, modelos):
    if OpenAI is None: raise Exception("Biblioteca 'openai' não instalada no servidor.")
    client = _cliente(("openrouter", chave), lambda: OpenAI(api_key=chave, base_url="https://openrouter.ai/api/v1", timeout=_TIMEOUT_IA_S, max_retries=0))
    mensagens = _montar_mensagens_openai_like(itens, response_schema)
    def _um(modelo):
        resp = _com_vaga(client.chat.completions.create, model=modelo, messages=mensagens, response_format={"type": "json_object"}, temperature=0.1)
        return _resposta_openai_like(resp, response_schema)
    return _laco_modelos("OpenRouter", modelos, _um, "Fila no OpenRouter")

def _chamar_mistral(chave, itens, response_schema, modelos):
    if Mistral is None: raise Exception("Biblioteca 'mistralai' não instalada no servidor.")
    client = _cliente(("mistral", chave), lambda: Mistral(api_key=chave, timeout_ms=_TIMEOUT_IA_S * 1000))
    mensagens = _montar_mensagens_openai_like(itens, response_schema)
    def _um(modelo):
        resp = _com_vaga(client.chat.complete, model=modelo, messages=mensagens, response_format={"type": "json_object"}, temperature=0.1)
        return _resposta_openai_like(resp, response_schema)
    return _laco_modelos("Mistral AI", modelos, _um, "Fila na Mistral")

def _chamar_por_motor(motor, chave, itens, response_schema, modelos):
    if motor == "gemini":
        return _chamar_gemini(chave, itens, response_schema, modelos)
    elif motor == "groq":
        return _chamar_groq(chave, itens, response_schema, modelos)
    elif motor == "openrouter":
        return _chamar_openrouter(chave, itens, response_schema, modelos)
    elif motor == "mistral":
        return _chamar_mistral(chave, itens, response_schema, modelos)
    raise Exception(f"Provedor desconhecido: {motor}")

_ROTULO_BLOQUEIO = {"gemini": "Google Gemini", "groq": "Groq", "openrouter": "OpenRouter", "mistral": "Mistral AI"}

def executar_com_fallback(chave, itens, response_schema, provedor):
    """Tenta o provedor escolhido e, se falhar, TODOS os demais com chave configurada. O erro final reúne o motivo de cada um."""
    tem_imagem = bool(_itens_para_texto_e_imagens(itens)[1])
    ordem = [provedor] + [p for p in PROVEDORES_IA if p != provedor]
    falhas, resultado = [], None
    for i, nome in enumerate(ordem):
        cfg = PROVEDORES_IA[nome]
        chave_p = chave if i == 0 else obter_chave_provedor(nome)
        if not chave_p:
            continue
        if tem_imagem and not cfg.get("visao", True):
            continue
        rotulo = _ROTULO_BLOQUEIO.get(cfg["motor"], nome)
        if i > 0 and _bloqueado((rotulo, "*")):
            falhas.append(f"{nome}: ignorado (credencial recusada recentemente)"); continue
        try:
            if i > 0:
                st.toast(f"🔀 {provedor} indisponível. Tentando automaticamente com {nome}...", icon="🔁")
            resultado = _chamar_por_motor(cfg["motor"], chave_p, itens, response_schema, cfg["modelos"])
            break
        except Exception as e:
            falhas.append(f"{nome}: {resumo(e, 400)}")
    if resultado is None:
        raise Exception(f"{provedor} falhou e nenhum provedor alternativo configurado deu certo. Detalhes -> " + " || ".join(falhas))

    class _RespCompat:
        def __init__(self, obj): self.text = obj.model_dump_json()
    return _RespCompat(resultado)


# ----------------- EXTRAÇÃO DE CONTEÚDO DO PDF (mesma técnica do Autopilot) -----------------
@st.cache_data(show_spinner=False, max_entries=20)
def extrair_conteudo_cache(file_bytes, nome_arquivo):
    return extrair_conteudo_multimodal(file_bytes, nome_arquivo)

def extrair_conteudo_multimodal(file_bytes, nome_arquivo):
    try:
        doc = fitz.open(stream=file_bytes, filetype="pdf")
        html_partes = [f"CONTEÚDO DO ARQUIVO {nome_arquivo}:\n\n"]
        caracteres_uteis = 0
        for page_num, page in enumerate(doc):
            page_text = page.get_text()
            html_partes.append(f"=== PÁGINA {page_num + 1} ===\n{page_text}\n")
            caracteres_uteis += len(page_text.strip())
        html_text = "".join(html_partes)
        if caracteres_uteis < 30 * max(doc.page_count, 1):
            partes = [f"ARQUIVO {nome_arquivo} É UM DOCUMENTO ESCANEADO. Leia visualmente:"]
            for page_num, page in enumerate(doc):
                if page_num >= 15:
                    partes.append("[Nota: apenas as primeiras 15 páginas foram convertidas em imagem.]")
                    break
                pix = page.get_pixmap(matrix=fitz.Matrix(1.4, 1.4), colorspace=fitz.csGRAY, alpha=False)
                partes.append({"tipo": "imagem", "mime": "image/jpeg", "dados": pix.tobytes("jpg", jpg_quality=70)})
            return partes
        return [html_text]
    except Exception as e:
        return [f"Erro ao extrair PDF {nome_arquivo}: {str(e)}"]

# Identificação só precisa de tipo/número/órgão/data e do(s) ato(s) citado(s): início + fim do documento bastam.
# (Antes o PDF INTEIRO era enviado à IA; o texto íntegro continua sendo salvo no banco normalmente.)
_ID_CHARS_INICIO, _ID_CHARS_FIM = 7000, 2500

def _itens_para_identificacao(itens):
    saida = []
    imagens = [it for it in itens if isinstance(it, dict) and it.get("tipo") == "imagem"]
    if imagens:
        saida.extend(it for it in itens if isinstance(it, str))
        saida.extend(imagens[:2] + (imagens[-1:] if len(imagens) > 2 else []))
        return saida
    for it in itens:
        if isinstance(it, str) and len(it) > _ID_CHARS_INICIO + _ID_CHARS_FIM:
            it = it[:_ID_CHARS_INICIO] + "\n[... trecho intermediário omitido ...]\n" + it[-_ID_CHARS_FIM:]
        saida.append(it)
    return saida

# ----------------- ESTRUTURAS PYDANTIC -----------------
class AtoReferenciado(BaseModel):
    tipo_operacao: str = Field(description="'altera', 'acrescenta', 'revoga_parcial' ou 'revoga_integral'")
    tipo_ato_afetado: str
    numero_ato_afetado: str
    dispositivo_afetado: Optional[str] = None
    resumo_alteracao: Optional[str] = ""

class IdentificacaoAto(BaseModel):
    tipo_documento: str
    numero_documento: str
    orgao_emissor: str
    data_assinatura: str
    nome_padronizado: str
    ementa: Optional[str] = ""
    e_documento_alterador: bool
    atos_referenciados: List[AtoReferenciado] = Field(default_factory=list)


# ----------------- PROCESSAMENTO DE UM ARQUIVO (banco via repositório thread-safe) -----------------
def processar_arquivo(arquivo, api_key, provedor):
    file_bytes = arquivo.getvalue()
    itens = extrair_conteudo_cache(file_bytes, arquivo.name)
    prompt = [f"Identifique os metadados deste documento e detecte se ele altera/acrescenta/revoga outro ato. ARQUIVO: {arquivo.name}"]
    prompt.extend(_itens_para_identificacao(itens))
    texto_integra, _ = _itens_para_texto_e_imagens(itens)
    if not texto_integra:
        texto_integra = f"[Documento {arquivo.name} extraído via OCR de imagem]"

    identificacao, reaproveitada = None, False
    salva = repo.buscar_leitura_salva(arquivo.name, texto_integra)
    if salva:
        try:
            identificacao = IdentificacaoAto.model_validate(salva).model_dump()
            reaproveitada = True
        except Exception:
            identificacao = None
    if identificacao is None:
        resultado = executar_com_fallback(api_key.strip(), prompt, IdentificacaoAto, provedor)
        identificacao = (resultado.model_dump() if hasattr(resultado, "model_dump")
                         else IdentificacaoAto.model_validate_json(resultado.text).model_dump())

    ato_lido = repo.localizar_ato_lido(identificacao)

    achados = []
    algum_pendente = False
    if identificacao.get("e_documento_alterador"):
        for ref in identificacao.get("atos_referenciados", []):
            origem, registro = repo.localizar_no_banco(ref.get("numero_ato_afetado"), ref.get("tipo_ato_afetado"))
            salvo_pendente = False
            if origem is None:
                salvo_pendente = repo.salvar_pendencia(arquivo.name, texto_integra, identificacao, ref)
                algum_pendente = True
            achados.append({"ref": ref, "origem": origem, "registro": registro, "salvo_pendente": salvo_pendente})

    salvo_leitura = False
    if not algum_pendente:
        salvo_leitura = repo.salvar_leitura(arquivo.name, texto_integra, identificacao)

    dependentes = repo.buscar_dependentes_pendentes(identificacao.get("numero_documento"))
    return {"arquivo": arquivo.name, "identificacao": identificacao, "achados": achados, "dependentes": dependentes, "salvo_leitura": salvo_leitura,
            "ato_lido": ato_lido, "leitura_reaproveitada": reaproveitada}


# ----------------- ATO JÁ LIDO NO BANCO: ajuste e exportação -----------------
def _abrir_para_ajuste(base_id):
    estado = repo.carregar_estado_base(base_id)
    if not estado or not (estado.get("norma_base") or {}).get("nome_padronizado"):
        st.error("Esta norma não tem texto consolidado salvo no banco.", icon=":material/error:")
        return
    ss["dados_processados"] = {"consolidacoes_geradas": [estado], "referencias_pendentes": [], "arquivos_nao_alterados": [],
                               "arquivos_nao_classificados": [], "mensagens": [("info", "Norma carregada do banco de dados. Ajuste, exporte ou salve.")], "erros": []}
    ss["dados_originais_ia"] = copy.deepcopy(ss["dados_processados"])
    ss["exports_cons"] = {}
    ss["uploader_cons_ver"] = ss.get("uploader_cons_ver", 0) + 1
    from menu_utils import _resolver_caminho
    st.switch_page(_resolver_caminho("pages/3_Consolidar_Norma.py", ("consolidar",)))


def _bloco_ato_lido(lido, chave):
    base_id = lido["base_id"]
    nome_base = lido.get("nome_base") or f"Norma {base_id}"
    if lido["papel"] == "base":
        msg = f"Este ato já foi lido e consolidado no banco: <b>{escape(str(nome_base))}</b>."
    else:
        msg = (f"Este ato já foi lido e aplicado à norma <b>{escape(str(nome_base))}</b> no banco. "
               f"A versão alterada e a consolidada dessa norma já incluem as alterações dele.")
    ui.cartao(f'{ui.icone("check", 17)} Ato já lido · trazido do banco', f"<p>{msg}</p>", "ok",
              "Ajuste o texto ou exporte as versões alterada e consolidada sem reprocessar.")
    c1, c2 = st.columns(2)
    if c1.button("Abrir para ajuste", key=f"ajuste_{chave}", type="primary", icon=":material/edit_note:", use_container_width=True):
        _abrir_para_ajuste(base_id)
    chave_exp = f"exp_ident_{chave}"
    with c2.popover("Exportar versões", icon=":material/download:", use_container_width=True):
        if st.button("Preparar arquivos", key=f"prep_ident_{chave}", use_container_width=True):
            estado = repo.carregar_estado_base(base_id)
            if not estado:
                st.error("Esta norma não tem texto consolidado salvo no banco.")
            else:
                arqs, falhas = {}, []
                for fmt, fn in (("html", exportacao.gerar_html_dinamico), ("pdf", exportacao.gerar_pdf_dinamico)):
                    for tv in ("alterada", "consolidada"):
                        try:
                            arqs[(fmt, tv)] = fn(estado, tv)
                        except Exception as e:
                            falhas.append(f"{fmt.upper()} {tv}: {e}")
                ss[chave_exp] = {"arqs": arqs, "falhas": falhas}
        pronto = ss.get(chave_exp)
        if pronto:
            for f in pronto["falhas"]:
                st.error(f"Falha ao gerar {f}")
            nome_arq = re.sub(r"[^\w.-]+", "_", str(nome_base))
            mimes = {"html": "text/html", "pdf": "application/pdf"}
            for (fmt, tv), dado in pronto["arqs"].items():
                st.download_button(f"{fmt.upper()} {tv}", dado, file_name=f"{nome_arq}_{'Alt' if tv == 'alterada' else 'Cons'}.{fmt}",
                                   mime=mimes[fmt], key=f"dl_ident_{fmt}_{tv}_{chave}", use_container_width=True)


# ----------------- FRONT-END -----------------
ss = st.session_state
ss.setdefault("resultados_identificacao", None)
ss.setdefault("uploader_ver", 0)

renderizar_cabecalho(
    "Identificação e cruzamento de atos",
    "Envie um ou mais atos em PDF. O sistema identifica tipo, número, órgão e data, detecta o que cada ato altera ou revoga "
    "e cruza com o banco para avisar quando houver correlações a consolidar.",
    etiqueta="Passo 1 · Leitura inteligente", icone_nome="search")

k = kpis_cache()
ui.kpis([
    ("Normas consolidadas", k.get("normas"), "layers", "ok"),
    ("Atos identificados", k.get("identificados"), "file", "info"),
    ("Pendências abertas", k.get("pendentes"), "clock", "warn"),
    ("Alterações vinculadas", k.get("alteradoras"), "link", "rosa"),
])

resultados = ss.resultados_identificacao

with st.container(border=True):
    c_ia, c_chave = st.columns([1, 1.2], vertical_alignment="bottom")
    with c_ia:
        provedor_escolhido = st.selectbox("Motor de IA", list(PROVEDORES_IA.keys()), key="provedor_ia_identificar")
    cfg_provedor = PROVEDORES_IA[provedor_escolhido]
    api_key = obter_chave_provedor(provedor_escolhido)
    with c_chave:
        if api_key:
            st.markdown(ui.badge("Chave de API configurada nos Secrets", "ok", pulso=True), unsafe_allow_html=True)
        else:
            api_key = st.text_input(f"Chave da API ({cfg_provedor['secret']} não encontrada nos secrets)", type="password", key="api_key_identificar")
    arquivos_enviados = st.file_uploader("Arraste os atos normativos (PDF) para identificar e cruzar", type=["pdf"], accept_multiple_files=True,
                                         key=f"uploader_identificar_{ss.uploader_ver}")
    iniciar = st.button("Identificar e cruzar", type="primary", use_container_width=True, icon=":material/travel_explore:", disabled=not arquivos_enviados)

ui.fluxo(["Enviar PDFs", "Leitura por IA", "Cruzamento com o banco", "Resultado"], 4 if resultados else (1 if arquivos_enviados else 0))

if iniciar:
    if not api_key:
        st.error("Insira sua chave da API.", icon=":material/key:")
    else:
        resultados = []
        with st.status(f"Processando {len(arquivos_enviados)} arquivo(s)...", expanded=True) as status:
            status.write("Lendo PDFs, extraindo texto e consultando a IA em paralelo.")
            with ThreadPoolExecutor(max_workers=min(4, len(arquivos_enviados))) as ex:
                futuros = {submit_com_contexto(ex, processar_arquivo, arq, api_key, provedor_escolhido): arq.name for arq in arquivos_enviados}
                for fut in as_completed(futuros):
                    nome = futuros[fut]
                    try:
                        resultados.append(fut.result())
                        status.write(f"✓ {nome} lido e cruzado")
                    except Exception as e:
                        resultados.append({"arquivo": nome, "erro": str(e)})
                        status.write(f"✗ {nome} falhou")
            status.update(label="Identificação concluída", state="complete", expanded=False)
        ss.resultados_identificacao = resultados
        conc.auditar("identificar", f"{len(resultados)} arquivo(s)")
        st.rerun()

if resultados:
    ok_res = [r for r in resultados if "erro" not in r]
    n_alt = sum(1 for r in ok_res if r["identificacao"].get("e_documento_alterador"))
    n_corr = sum(1 for r in ok_res for a in r.get("achados", []) if a.get("origem") is not None)
    n_pend = sum(1 for r in ok_res for a in r.get("achados", []) if a.get("origem") is None)
    st.markdown("### Resultado da identificação")
    ui.kpis([
        ("Arquivos lidos", len(ok_res), "file", "info"),
        ("Atos alteradores", n_alt, "merge", ""),
        ("Correlações encontradas", n_corr, "link", "ok"),
        ("Novas pendências", n_pend, "clock", "warn"),
    ])
    if n_corr:
        st.success("Foram encontradas correlações com atos já existentes no banco. Consolide-os na página **Consolidar**.", icon=":material/notifications_active:")

    for res in resultados:
        if "erro" in res:
            st.error(f"**{res['arquivo']}**: {res['erro']}", icon=":material/error:")
            continue
        ident = res["identificacao"]
        with st.expander(ident.get("nome_padronizado") or res["arquivo"], expanded=True, icon=":material/description:"):
            c1, c2, c3, c4 = st.columns(4)
            c1.markdown(f"**Tipo**<br>{escape(str(ident.get('tipo_documento') or '—'))}", unsafe_allow_html=True)
            c2.markdown(f"**Número**<br>{escape(str(ident.get('numero_documento') or '—'))}", unsafe_allow_html=True)
            c3.markdown(f"**Órgão**<br>{escape(str(ident.get('orgao_emissor') or '—'))}", unsafe_allow_html=True)
            c4.markdown(f"**Data**<br>{escape(str(ident.get('data_assinatura') or '—'))}", unsafe_allow_html=True)
            if ident.get("ementa"):
                st.caption(f"Ementa: {ident['ementa']}")
            if res.get("leitura_reaproveitada"):
                st.markdown(ui.badge("Leitura anterior reaproveitada do banco (sem nova chamada à IA)", "info"), unsafe_allow_html=True)
            if res.get("ato_lido"):
                _bloco_ato_lido(res["ato_lido"], re.sub(r"\W+", "_", f"{res['arquivo']}_{res['ato_lido']['base_id']}"))
            if res.get("salvo_leitura"):
                st.markdown(ui.badge("Salvo no banco para cruzamentos futuros", "ok"), unsafe_allow_html=True)
            elif not any(a.get("salvo_pendente") for a in res.get("achados", [])):
                st.markdown(ui.badge("Já constava no banco", "info"), unsafe_allow_html=True)

            if not ident.get("e_documento_alterador"):
                ui.cartao(f'{ui.icone("info", 17)} Ato base / original', "<p>Este documento <b>não</b> altera nem revoga outro ato.</p>", "info")
            else:
                st.markdown("##### Atos referenciados (alterados ou revogados por este documento)")
                if not res["achados"]:
                    st.warning("A IA identificou o documento como alterador, mas não conseguiu extrair o(s) ato(s) referenciado(s).")
                for achado in res["achados"]:
                    ref = achado["ref"]
                    op = escape(str(ref.get("tipo_operacao", "altera")).replace("_", " "))
                    descricao_ref = escape(f"{ref.get('tipo_ato_afetado', '')} Nº {ref.get('numero_ato_afetado', '')}".strip())
                    resumo = escape(str(ref.get("resumo_alteracao") or ""))
                    if achado["origem"] == "portarias_base":
                        reg = achado["registro"]
                        ui.cartao(f'{ui.icone("check", 17)} Correlacionado · {op} {descricao_ref}',
                                  f"<p>Ato base já consolidado no banco: <b>{escape(str(reg.get('nome_padronizado')))}</b></p><p>{resumo}</p>",
                                  "ok", "Envie este arquivo junto ao ato base em <b>Consolidar</b> para gerar a nova versão consolidada.")
                    elif achado["origem"] == "atos_importados":
                        reg = achado["registro"]
                        ui.cartao(f'{ui.icone("check", 17)} Correlacionado · {op} {descricao_ref}',
                                  f"<p>Já existe outro arquivo no banco referenciando o mesmo ato base: <b>{escape(str(reg.get('nome_arquivo_original')))}</b></p><p>{resumo}</p>",
                                  "ok", "Reúna os arquivos correlacionados e processe-os juntos em <b>Consolidar</b>.")
                    else:
                        status_txt = "salvo como pendência no banco" if achado["salvo_pendente"] else "já registrado como pendência"
                        ui.cartao(f'{ui.icone("clock", 17)} Pendente · {op} {descricao_ref}',
                                  f"<p>O ato base ainda não foi encontrado no banco ({status_txt}).</p><p>{resumo}</p>",
                                  "warn", "Assim que você enviar o ato base correspondente, esta correlação será identificada automaticamente.")

            if res["dependentes"]:
                st.markdown("##### Arquivos pendentes que esperavam por este ato")
                for dep in res["dependentes"]:
                    ui.cartao(f'{ui.icone("link", 17)} {escape(str(dep.get("nome_arquivo_original")))}',
                              f"<p>{escape(str(dep.get('tipo_documento')))} Nº {escape(str(dep.get('numero_documento')))} já aguardava este ato como base.</p>",
                              "ok", "Estes arquivos agora podem ser processados juntos em <b>Consolidar</b>.")

    if st.button("Nova identificação", type="secondary", icon=":material/restart_alt:"):
        ss.resultados_identificacao = None
        ss.uploader_ver += 1
        st.rerun()

with st.expander("Atividade recente da equipe", icon=":material/history:"):
    eventos = list(conc.registro().auditoria)[:8]
    if not eventos:
        st.caption("Nenhuma atividade registrada desde o último reinício do servidor.")
    for ev in eventos:
        quando = fmt_br(ev["quando"], "%d/%m %H:%M:%S")
        st.markdown(f'{ui.avatar(ev["usuario"])} &nbsp; **{escape(ev["usuario"])}** · {escape(ev["acao"].replace("_", " "))} '
                    f'<span style="color:#64748B">— {escape(ev["detalhe"])} · {quando}</span>', unsafe_allow_html=True)

st.markdown('<div class="cn-rodape">Autopilot Normativo · Consolidação de Normas e Atos</div>', unsafe_allow_html=True)
