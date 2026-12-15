"""Revogação integral por lista ('Ficam revogadas: I – a Portaria nº X ...'): detecção determinística, regrupamento e cascata (IA simulada)."""
import json, os, sys
RAIZ = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path[:0] = [RAIZ, os.path.join(RAIZ, "tests")]
import demo_patch.sitecustomize  # noqa: F401
import pytest

PAG = os.path.join(RAIZ, "pages/3_Consolidar_Norma.py")


@pytest.fixture(scope="module")
def ns():
    src = open(PAG, encoding="utf-8").read()
    corte = src.index("# FRONT-END")
    g = {"__name__": "pagina_teste", "__file__": PAG}
    exec(compile(src[:corte], PAG, "exec"), g)
    return g

T289 = """CONTEÚDO DO ARQUIVO 289.pdf:
Portaria nº 289/PGJM, de (data de assinatura do documento).
Revoga as Portarias nº 155/PGJM, de 3 de agosto de 2026, e nº 169/PGJM, de 7 de agosto de 2026, e altera o art. 7º da Portaria nº 335/PGJM, de 16 de dezembro de 2024.
RESOLVE:
Art. 1º Ficam revogadas:
I – a Portaria nº 155/PGJM, de 3 de agosto de 2026; e
II – a Portaria nº 169/PGJM, de 7 de agosto de 2026.
Art. 2º O art. 7º da Portaria nº 335/PGJM, de 16 de dezembro de 2024, passa a vigorar com a seguinte redação:
“Art. 7º A compensação deve respeitar o disposto na Portaria PGR/MPU nº 78, de 21 de agosto de 2019.” (NR).
Art. 3º Esta Portaria entra em vigor na data de sua publicação.
Documento assinado eletronicamente por FULANO, Procurador-Geral, em 11/12/2026, às 15:40, conforme art. 1º, III.
"""

def test_lista_revoga_155_e_169_mas_nao_335_nem_78(ns):
    f = ns["_artigo_que_revoga_ato"]
    assert f(T289, {}, "PORTARIA Nº 155/PGJM, de 3 de agosto de 2026") == "1"
    assert f(T289, {}, "PORTARIA Nº 169/PGJM, de 7 de agosto de 2026") == "1"
    assert f(T289, {}, "PORTARIA Nº 335/PGJM, de 16 de dezembro de 2024") is None
    assert f(T289, {}, "PORTARIA Nº 78/PGR/MPU, de 21 de agosto de 2019") is None
    assert f(T289, {"tipo_documento": "PORTARIA", "numero_documento": "155/PGJM", "data_assinatura": "2026-08-03"}) == "1"


@pytest.mark.parametrize("txt,esperado", [
    ("Art. 5º Fica revogada a Portaria nº 10/PGJM, de 1º de março de 2020.", [10]),
    ("Art. 4º Revogam-se as Portarias nºs 10 e 11/PGJM, de 2020.", [10, 11]),
    ("Art. 9º Revogam-se as disposições em contrário, em especial a Portaria nº 10/PGJM, de 2020.", [10]),
    ("Art. 5º Fica revogado o inciso II do art. 3º da Portaria nº 10/PGJM, de 1 de março de 2020.", []),
    ("Art. 5º Fica revogada a Portaria nº 10/PGJM, exceto o art. 4º.", []),
    ("Art. 2º O art. 1º da Portaria nº 10/PGJM passa a vigorar: \"Art. 1º Fica revogada a Portaria 5.\"", []),
    ("Art. 5º Fica revogada a Portaria nº 10/PGJM, alterada pela Portaria nº 20/PGJM, de 2021.", [10]),
])
def test_variantes_e_revogacao_parcial(ns, txt, esperado):
    assert [r["numero"] for r, _ in ns["_refs_revogadas"](txt)] == esperado


def test_placeholder_de_data(ns):
    assert ns["_corrigir_placeholder_data"]("PORTARIA Nº 289/PGJM, de (data de assinatura do documento)", T289) == "PORTARIA Nº 289/PGJM, de 11 de dezembro de 2026"
    assert ns["_corrigir_placeholder_data"]("PORTARIA Nº 5/PGJM, de 1 de junho de 2026", T289) == "PORTARIA Nº 5/PGJM, de 1 de junho de 2026"


def test_reagrupamento_por_revogacao(ns):
    tri = [{"nome_arquivo_upload": "155.pdf", "tipo": "Alteradora", "grupo_id": 1, "nome_padronizado_identificado": "PORTARIA Nº 155/PGJM, de 3 de agosto de 2026", "data_oficial_iso": "2026-08-03"},
           {"nome_arquivo_upload": "169.pdf", "tipo": "Alteradora", "grupo_id": 2, "nome_padronizado_identificado": "PORTARIA Nº 169/PGJM, de 7 de agosto de 2026", "data_oficial_iso": "2026-08-07"},
           {"nome_arquivo_upload": "289.pdf", "tipo": "Alteradora", "grupo_id": 3, "nome_padronizado_identificado": "PORTARIA Nº 289/PGJM, de 11 de dezembro de 2026", "data_oficial_iso": "2026-12-11"}]
    ns["_reagrupar_por_revogacao"](tri, {"289.pdf": [T289]})
    assert len({a["grupo_id"] for a in tri[:3]}) == 1
    assert [a["tipo"] for a in tri[:3]] == ["Base", "Alteradora", "Alteradora"]
    # 169 (revogada, mas não base) ganha consolidação própria: nova Base 169 + Alteradora 289 em grupo novo
    extra = tri[3:]
    assert [(e["nome_arquivo_upload"], e["tipo"]) for e in extra] == [("169.pdf", "Base"), ("289.pdf", "Alteradora")]
    assert extra[0]["grupo_id"] == extra[1]["grupo_id"] not in {a["grupo_id"] for a in tri[:3]}


def test_triagem_sem_revogacao_nao_e_alterada(ns):
    tri = [{"nome_arquivo_upload": "a.pdf", "tipo": "Base", "grupo_id": 1, "nome_padronizado_identificado": "PORTARIA Nº 1/PGJM, de 1 de janeiro de 2020", "data_oficial_iso": "2020-01-01"},
           {"nome_arquivo_upload": "b.pdf", "tipo": "Alteradora", "grupo_id": 1, "nome_padronizado_identificado": "PORTARIA Nº 2/PGJM, de 1 de janeiro de 2021", "data_oficial_iso": "2021-01-01"}]
    antes = json.dumps(tri)
    assert ns["_reagrupar_por_revogacao"](tri, {"b.pdf": ["CONTEÚDO DO ARQUIVO b:\nArt. 1º O art. 2º da Portaria nº 1/PGJM passa a vigorar com nova redação."]}) == []
    assert json.dumps(tri) == antes


def test_cascata_289_revoga_155_e_pula_169(ns):
    base_txt = ("CONTEÚDO DO ARQUIVO 155.pdf:\nPortaria nº 155/PGJM, de 3 de agosto de 2026.\nRESOLVE:\n"
                "Art. 1º O art. 7º da Portaria nº 335/PGJM passa a vigorar com a seguinte redação.\nArt. 2º Esta Portaria entrará em vigor na data de sua publicação.\n"
                "FULANO\nProcurador-Geral\n")
    t169 = "CONTEÚDO DO ARQUIVO 169.pdf:\nPortaria nº 169/PGJM.\nArt. 1º Suspender, por 90 dias, os efeitos da Portaria nº 155/PGJM.\nArt. 2º Esta Portaria entrará em vigor na data de sua publicação.\n"
    chamadas = []

    def falso(key, conteudo, schema, provedor, thinking):
        n = schema.__name__
        chamadas.append(n)
        if n == "CabecalhoNorma":
            return type("R", (), {"text": json.dumps({"norma_base": {"tipo_documento": "PORTARIA", "numero_documento": "155/PGJM", "orgao_emissor": "PGJM", "data_assinatura": "2026-08-03", "nome_padronizado": "PORTARIA Nº 155/PGJM, de 3 de agosto de 2026"},
                    "cabecalho_complemento": "", "orgaos_emissores": "MPM", "titulo_portaria": "Portaria", "ementa": "", "preambulo": "", "assinatura_nome": "FULANO", "assinatura_cargo": "Procurador-Geral"})})
        if n == "PlanoAlteracao":
            num = "289" if "289" in str(conteudo)[-4000:] and "Ficam revogadas" in str(conteudo) else "169"
            nome = "PORTARIA Nº 289/PGJM, de (data de assinatura do documento)" if num == "289" else "PORTARIA Nº 169/PGJM, de 7 de agosto de 2026"
            return type("R", (), {"text": json.dumps({"metadados": {"tipo_documento": "PORTARIA", "numero_documento": f"{num}/PGJM", "orgao_emissor": "PGJM", "data_assinatura": "", "nome_padronizado": nome},
                                                       "revogacao_integral": False, "citacao_revogacao": ""})})   # a IA NÃO reconhece a revogação (o bug original)
        raise AssertionError(f"chamada de IA inesperada: {n}")

    ns["executar_com_fallback"] = falso
    alts = [{"nome_arquivo_upload": "169.pdf", "tipo": "Alteradora", "nome_padronizado_identificado": "PORTARIA Nº 169/PGJM, de 7 de agosto de 2026", "data_oficial_iso": "2026-08-07"},
            {"nome_arquivo_upload": "289.pdf", "tipo": "Alteradora", "nome_padronizado_identificado": "PORTARIA Nº 289/PGJM, de 11 de dezembro de 2026", "data_oficial_iso": "2026-12-11"}]
    textos = {"155.pdf": [base_txt], "169.pdf": [t169], "289.pdf": [T289]}
    msgs = []
    cons = ns["_processar_cascata_lotes"]("k", "p", {"nome_arquivo_upload": "155.pdf", "nome_padronizado_identificado": "PORTARIA Nº 155/PGJM, de 3 de agosto de 2026"},
                                          alts, textos, "", "low", None, msgs, base_txt)
    assert "AlteracaoLote" not in chamadas and "ResultadoLote" not in chamadas and "IdxAfetados" not in chamadas
    assert cons["dispositivos"]
    for d in cons["dispositivos"]:
        assert "Revogado pelo Art. 1 da PORTARIA Nº 289/PGJM, de 11 de dezembro de 2026" in d["texto_principal_consolidada"], d
        assert "<strike>" in d["texto_principal_alterada"]
    assert cons["arquivos_alteradores_identificados"] == ["169.pdf", "289.pdf"]
    assert any("revoga integralmente" in m[1] for m in msgs)


def test_lote_completo_gera_uma_consolidacao_por_ato_revogado(ns):
    """3 PDFs reais (155, 169, 289), IA simulada que NÃO reconhece a revogação: saem 2 consolidações (155 e 169), ambas revogadas pela 289."""
    from pdf_extrator import extrair_conteudo
    up = "/mnt/user-data/uploads/"
    nomes = ["SEI_PGJM-1872768-Portaria-PGJM.pdf", "SEI_PGJM-1879567-Portaria-PGJM.pdf", "SEI_1930933___Portaria_PGJM_289.pdf"]
    if not all(os.path.exists(up + n) for n in nomes):
        pytest.skip("PDFs de exemplo indisponíveis")
    ident = {nomes[0]: ("155", "PORTARIA Nº 155/PGJM, de 3 de agosto de 2026", "2026-08-03"),
             nomes[1]: ("169", "PORTARIA Nº 169/PGJM, de 7 de agosto de 2026", "2026-08-07"),
             nomes[2]: ("289", "PORTARIA Nº 289/PGJM, de (data de assinatura do documento)", "")}
    class Arq:
        def __init__(self, n): self.name, self._b = n, open(up + n, "rb").read()
        def getvalue(self): return self._b
    def falso(key, conteudo, schema, provedor, thinking_level=None):
        n = schema.__name__
        R = lambda o: type("R", (), {"text": json.dumps(o)})
        if n == "TriagemDocumentos":
            return R({"arquivos": [{"nome_arquivo_upload": f, "tipo": "Alteradora", "grupo_id": k + 1, "nome_padronizado_identificado": v[1], "data_oficial_iso": v[2]}
                                   for k, (f, v) in enumerate(ident.items())]})
        txt = " ".join(str(c) for c in conteudo)
        meta = lambda num, nome: {"tipo_documento": "PORTARIA", "numero_documento": f"{num}/PGJM", "orgao_emissor": "PGJM", "data_assinatura": "", "nome_padronizado": nome}
        if n == "CabecalhoNorma":
            num = "155" if "Portaria nº 155/PGJM, de (data" in txt else "169"
            nome = ident[nomes[0] if num == "155" else nomes[1]][1]
            return R({"norma_base": meta(num, nome), "cabecalho_complemento": "", "orgaos_emissores": "MPM", "titulo_portaria": nome, "ementa": "", "preambulo": "",
                      "assinatura_nome": "CLAURO ROBERTO DE BORTOLLI", "assinatura_cargo": "Procurador-Geral de Justiça Militar"})
        if n == "PlanoAlteracao":
            if "Ficam revogadas" in txt: return R({"metadados": meta("289", ident[nomes[2]][1]), "revogacao_integral": False, "citacao_revogacao": ""})
            return R({"metadados": meta("169", ident[nomes[1]][1]), "revogacao_integral": False, "citacao_revogacao": ""})
        raise AssertionError(f"chamada de IA inesperada: {n}")
    ns["executar_com_fallback"] = falso
    ns["resgatar_memoria"] = lambda: ""
    res = ns["analisar_lote_arquivos"]([Arq(n) for n in nomes], "k", "p", thinking_level="low")
    assert not res["erros"], res["erros"]
    cons = res["consolidacoes_geradas"]
    assert sorted(c["norma_base"]["numero_documento"] for c in cons) == ["155/PGJM", "169/PGJM"]
    for c in cons:
        assert any(a["numero_documento"] == "289/PGJM" for a in c["normas_alteradoras"])
        assert c["dispositivos"]
        for d in c["dispositivos"]:
            assert "Revogado pelo Art. 1 da PORTARIA Nº 289/PGJM, de 11 de dezembro de 2026" in d["texto_principal_consolidada"], d


def test_abas_quando_ha_varias_consolidacoes():
    from streamlit.testing.v1 import AppTest
    import copy
    sys.path.insert(0, os.path.join(RAIZ, "tests"))
    from test_consolidar_multiusuario import cons as mk
    def abrir(lista):
        at = AppTest.from_file(PAG, default_timeout=90)
        at.secrets["supabase"] = {"url": "http://fake", "key": "fake"}
        at.session_state["autenticado"] = True; at.session_state["usuario"] = "maria.silva"; at.session_state["papel"] = "usuario"
        pacote = {"consolidacoes_geradas": lista, "arquivos_nao_alterados": [], "referencias_pendentes": [], "arquivos_nao_classificados": [], "mensagens": [], "erros": []}
        at.session_state["dados_processados"] = pacote; at.session_state["dados_originais_ia"] = copy.deepcopy(pacote)
        return at.run()
    c1, c2 = mk(["11/PGJM"], "A"), mk(["12/PGJM"], "B")
    c2["norma_base"]["nome_padronizado"] = "PORTARIA Nº 98/PGJM, de 17 de janeiro de 2025"
    c2["dispositivos"][0]["texto_principal_consolidada"] = "Art. 1º (Revogado pelo Art. 1 da PORTARIA Nº 5/PGJM, de 1 de janeiro de 2026)."
    at = abrir([c1, c2])
    assert not at.exception
    assert [t.label for t in at.tabs] == ["PORTARIA Nº 99/PGJM", "PORTARIA Nº 98/PGJM (revogada)"]
    um = abrir([c1])
    assert not um.exception and len(um.tabs) == 0 and len(um.expander) >= 1
