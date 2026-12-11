# ia_config.py - Fonte única dos provedores/modelos de IA (conferido em 11/12/2026 contra a documentação oficial de cada provedor).
# Para trocar um modelo basta editar aqui; app.py, pages/3_Consolidar_Norma.py e
# pages/diagnostico.py leem deste módulo. A ordem da lista é a ordem de fallback.

PROVEDORES_IA = {
    "Google Gemini": {
        "motor": "gemini",
        # Gemini 4 Hydrogen (12/11/2026) é o único Gemini 4 com camada gratuita (Neon/Carbon/Argon são só pagos). gemini-2.5-* foram aposentados em 01/12/2026
        # (redirecionados a 3.8 Flash / 3.5 Flash-Lite). 3.8 Flash e 3.5 Flash-Lite ficam como reserva.
        # Modelos sem acesso no plano (403/404) são ignorados automaticamente por 30 min (ver ia_erros.py).
        "modelos": ["gemini-4-hydrogen", "gemini-3.8-flash", "gemini-3.5-flash-lite"],
        "secret": "GEMINI_API_KEY",
        "visao": True,
    },
    "Groq (GPT-OSS)": {
        "motor": "groq",
        # Llama 3.x e Qwen3-32B foram desativados na Groq (jul/ago-2026); GPT-OSS 120B/20B são os modelos de produção em texto.
        "modelos": ["openai/gpt-oss-120b", "openai/gpt-oss-20b"],
        "secret": "GROQ_API_KEY",
        "visao": False,  # GPT-OSS é somente texto
    },
    "OpenRouter (DeepSeek / Qwen)": {
        "motor": "openrouter",
        "modelos": ["deepseek/deepseek-v4.1-flash-1017", "qwen/qwen3.8-flash", "qwen/qwen3.8-27b"],
        "secret": "OPENROUTER_API_KEY",
        "visao": True,
    },
    "Mistral AI (Large / Small)": {
        "motor": "mistral",
        # Large 4 (GA) exige plano pago (403 tier_not_allowed na camada gratuita), por isso Small 4 vem primeiro. Small 4 fixado na versão datada (mistral-small-2603) em vez do alias -latest.
        # Medium 3.5 e Large 3 estão deprecados desde 31/10/2026 (aposentadoria em 30/04/2027); Small 3.2/Medium 3.1 já foram aposentados.
        "modelos": ["mistral-small-2603", "mistral-large-4"],
        "secret": "MISTRAL_API_KEY",
        "visao": True,
    },
}

# Formato usado pela página de diagnóstico: nome -> (motor, secret, modelos)
DIAGNOSTICO = {
    nome.split(" (")[0]: (c["motor"], c["secret"], c["modelos"])
    for nome, c in PROVEDORES_IA.items()
}
