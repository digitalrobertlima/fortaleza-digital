#!/usr/bin/env python3
"""
Teste de fumaça de um modelo da VPS com o prompt REAL do roteirista do Reels Studio.

Mede o que importa antes de ligar o Actions: quanto tempo leva, quantos "pedaços de
palavra" por segundo, se cabe no contexto e se o modelo devolve JSON de roteiro.
Só usa a biblioteca padrão. Fala só com o Ollama local (127.0.0.1).

Uso (na VPS):
    python3 scripts/teste_fumaca_llm.py --modelo fortaleza-e2b:latest \
        --system ~/reels-studio/docs/prompt-shorts.md --tema "Por que o Bitcoin tem 21 milhões de moedas"

    --curto    não envia o prompt grande: só mede a velocidade de geração
    --saida    onde gravar a resposta crua (padrão: /tmp/fumaca_resposta.txt; fora do Git)
"""
from __future__ import annotations

import argparse
import json
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

OLLAMA = "http://127.0.0.1:11434"


def chamar(modelo: str, system: str, user: str, max_tokens: int, timeout: float) -> tuple[dict, float]:
    corpo = {
        "model": modelo,
        "temperature": 0.8,
        "max_tokens": max_tokens,
        "response_format": {"type": "json_object"},
        "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
    }
    req = urllib.request.Request(
        f"{OLLAMA}/v1/chat/completions",
        data=json.dumps(corpo).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    inicio = time.monotonic()
    with urllib.request.urlopen(req, timeout=timeout) as resposta:  # noqa: S310 (URL fixa e local)
        dados = json.loads(resposta.read())
    return dados, time.monotonic() - inicio


def extrair_json(texto: str):
    a, b = texto.find("{"), texto.rfind("}")
    if a < 0 or b < a:
        return None
    try:
        return json.loads(texto[a : b + 1])
    except ValueError:
        return None


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--modelo", default="fortaleza-e2b:latest")
    ap.add_argument("--system", help="arquivo com o prompt do roteirista (docs/prompt-shorts.md ou prompt-video-longo.md)")
    ap.add_argument("--tema", default="Por que o Bitcoin tem só 21 milhões de moedas")
    ap.add_argument("--curto", action="store_true")
    ap.add_argument("--max-tokens", type=int, default=6000)
    ap.add_argument("--timeout", type=float, default=2400)
    ap.add_argument("--saida", default="/tmp/fumaca_resposta.txt")
    args = ap.parse_args()

    if args.curto or not args.system:
        system = "Você responde SOMENTE com um objeto JSON."
        user = 'Devolva {"ok": true, "frase": "uma frase curta em português sobre Bitcoin"}'
    else:
        arq = Path(args.system).expanduser()
        if not arq.is_file():
            print(f"Não achei {arq}. Clone antes: git clone https://github.com/digitalrobertlima/reels-studio ~/reels-studio", file=sys.stderr)
            return 2
        system = arq.read_text(encoding="utf-8")
        user = (
            f'PEDIDO: escreva o roteiro sobre "{args.tema}".\n'
            "FORMATO: Short vertical de 30 a 60 segundos.\n"
            "Responda APENAS com o objeto JSON do roteiro (sem texto fora dele)."
        )

    print(f"Modelo: {args.modelo}")
    print(f"Prompt: {len(system)} caracteres de instrução (~{int(len(system) / 3.5)} tokens, estimativa)")
    print("Enviando... (modelo pequeno em CPU pode levar vários minutos; não feche o terminal)")
    try:
        dados, segundos = chamar(args.modelo, system, user, args.max_tokens, args.timeout)
    except urllib.error.HTTPError as exc:
        print(f"O Ollama respondeu erro {exc.code}. O modelo existe? Veja: ollama list", file=sys.stderr)
        return 1
    except (urllib.error.URLError, TimeoutError) as exc:
        print(f"Falhou ou demorou demais: {exc}", file=sys.stderr)
        return 1

    texto = dados["choices"][0]["message"]["content"]
    uso = dados.get("usage") or {}
    entrada, saida = uso.get("prompt_tokens"), uso.get("completion_tokens")
    Path(args.saida).write_text(texto, encoding="utf-8")
    roteiro = extrair_json(texto)

    print(f"\nTempo total:       {segundos:.0f} s")
    if entrada is not None:
        print(f"Tokens lidos:      {entrada}  (se for perto do contexto do modelo, ele corta o começo do prompt)")
    if saida:
        print(f"Tokens escritos:   {saida}  ({saida / segundos:.1f} por segundo, contando a leitura do prompt)")
    print(f"Resposta crua em:  {args.saida}")
    if args.curto or not args.system:
        print("JSON válido:       " + ("sim" if roteiro is not None else "NÃO"))
        return 0 if roteiro is not None else 1
    if roteiro is None:
        print("JSON válido:       NÃO (o roteirista automático do Reels Studio também falharia com isso)")
        return 1
    cenas = roteiro.get("scenes") if isinstance(roteiro, dict) else None
    palavras = sum(len(str(c.get("text", "")).split()) for c in cenas or [] if isinstance(c, dict))
    print("JSON válido:       sim")
    print(f"Cenas / palavras:  {len(cenas or [])} / {palavras}")
    print("Tem título:        " + ("sim" if roteiro.get("title") else "NÃO"))
    ok = bool(cenas) and palavras >= 60
    print("Veredito:          " + ("serve para um rascunho (confira o texto à mão)" if ok else "NÃO serve: roteiro vazio ou curto demais"))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
