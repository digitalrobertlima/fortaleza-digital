#!/usr/bin/env python3
"""
Portão de API da Fortaleza Digital: os modelos da VPS como uma API "estilo OpenAI",
alcançável só pela VPN (WireGuard).

- Escuta SOMENTE no endereço da VPN (padrão 10.8.0.1) ou em loopback/rede privada.
  Recusa 0.0.0.0, "::" e qualquer endereço público: não existe opção para isso.
- Cada app tem o seu token (revogável). Só o hash SHA-256 fica no .env.
- Rotas fixas: GET /health, GET /v1/models, POST /v1/chat/completions. Nada do
  Ollama é exposto além disso (nada de pull, delete, create, tools, keep_alive).
- Só modelos da lista FORTALEZA_MODELS; corpo e tamanho da resposta limitados.
- Uma pergunta por vez (a VPS tem 4 núcleos fracos); as outras esperam na fila
  por um tempo limitado e depois recebem 503.
- A auditoria registra app, modelo, tempo e tamanho. Nunca o texto nem o token.

Uso:
    python gateway.py                  inicia o portão
    python gateway.py gen-token NOME   cria um token para um app (aparece UMA vez)
    python gateway.py revoke-token NOME
    python gateway.py list-tokens
    python gateway.py check            confere a configuração sem iniciar
"""
from __future__ import annotations

import asyncio
import hashlib
import hmac
import ipaddress
import json
import logging
import re
import secrets
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional, Tuple
from urllib.parse import urlparse

import httpx
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, StreamingResponse

import server  # reaproveita leitura do .env, auditoria e validações do portal

BASE_DIR = server.BASE_DIR
DEFAULT_ENV_FILE = server.DEFAULT_ENV_FILE
NAME_RE = re.compile(r"^[a-z0-9_-]{1,32}$")
TOKEN_ENTRY_RE = re.compile(r"^([a-z0-9_-]{1,32}):([0-9a-f]{64})$")
ALLOWED_FIELDS = {
    "model", "messages", "temperature", "top_p", "max_tokens", "stream",
    "response_format", "seed", "stop", "frequency_penalty", "presence_penalty",
}
ROLES = {"system", "user", "assistant"}
log = logging.getLogger("fortaleza.gateway")


@dataclass
class GatewayConfig:
    tokens: Dict[str, str]  # nome -> sha256 hex
    bind: str = "10.8.0.1"
    port: int = 11435
    ollama_url: str = "http://127.0.0.1:11434"
    models: Tuple[str, ...] = server.DEFAULT_MODELS
    max_tokens: int = 16384
    timeout: float = 2400.0
    max_body: int = 512 * 1024
    queue_wait: float = 900.0
    queue_max: int = 4
    audit_log: Path = BASE_DIR / "logs" / "audit.log"
    warnings: List[str] = field(default_factory=list)


def hash_token(token: str) -> str:
    # O token tem 256 bits aleatórios: SHA-256 simples basta (não é senha humana).
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def parse_tokens(raw: str) -> Dict[str, str]:
    tokens: Dict[str, str] = {}
    for item in raw.split(","):
        item = item.strip()
        if not item:
            continue
        match = TOKEN_ENTRY_RE.match(item)
        if not match:
            raise server.ConfigError("FORTALEZA_GATEWAY_TOKENS em formato inválido. Use: python gateway.py gen-token NOME")
        tokens[match.group(1)] = match.group(2)
    return tokens


def check_bind(host: str) -> str:
    try:
        address = ipaddress.ip_address(host)
    except ValueError as exc:
        raise server.ConfigError(f"FORTALEZA_GATEWAY_BIND precisa ser um IP (recebi {host!r}).") from exc
    if address.is_unspecified or address.is_multicast or not (address.is_loopback or address.is_private):
        raise server.ConfigError(
            "FORTALEZA_GATEWAY_BIND precisa ser o IP da VPN (ex.: 10.8.0.1). "
            "Endereços públicos e 0.0.0.0 são recusados de propósito."
        )
    return str(address)


def load_gateway_config(env_file: Path) -> GatewayConfig:
    import os

    values = server.read_env_file(env_file)
    values.update({k: v for k, v in os.environ.items() if k.startswith("FORTALEZA_")})
    tokens = parse_tokens(values.get("FORTALEZA_GATEWAY_TOKENS", ""))
    if not tokens:
        raise server.ConfigError("Nenhum token cadastrado. Rode: python gateway.py gen-token NOME")

    ollama_url = values.get("FORTALEZA_OLLAMA_URL", "http://127.0.0.1:11434").strip().rstrip("/")
    parsed = urlparse(ollama_url)
    if parsed.scheme != "http" or (parsed.hostname or "") not in server.LOOPBACK_NAMES:
        raise server.ConfigError("FORTALEZA_OLLAMA_URL precisa apontar para o Ollama local (http://127.0.0.1:11434).")

    models_raw = values.get("FORTALEZA_MODELS", "").strip()
    models = tuple(m.strip() for m in models_raw.split(",") if m.strip()) if models_raw else server.DEFAULT_MODELS
    for model in models:
        if not server.MODEL_RE.match(model):
            raise server.ConfigError(f"Nome de modelo inválido em FORTALEZA_MODELS: {model!r}")

    audit_raw = values.get("FORTALEZA_AUDIT_LOG", "").strip()
    return GatewayConfig(
        tokens=tokens,
        bind=check_bind(values.get("FORTALEZA_GATEWAY_BIND", "10.8.0.1").strip()),
        port=int(server._number(values, "FORTALEZA_GATEWAY_PORT", 11435, 1024, 65535)),
        ollama_url=ollama_url,
        models=models,
        max_tokens=int(server._number(values, "FORTALEZA_GATEWAY_MAX_TOKENS", 16384, 64, 65536)),
        timeout=server._number(values, "FORTALEZA_GATEWAY_TIMEOUT", 2400, 30, 7200),
        max_body=int(server._number(values, "FORTALEZA_GATEWAY_MAX_BODY", 512 * 1024, 4096, 4 * 1024 * 1024)),
        queue_wait=server._number(values, "FORTALEZA_GATEWAY_QUEUE_WAIT", 900, 1, 7200),
        queue_max=int(server._number(values, "FORTALEZA_GATEWAY_QUEUE_MAX", 4, 0, 50)),
        audit_log=Path(audit_raw) if audit_raw else BASE_DIR / "logs" / "audit.log",
    )


def error(status: int, message: str, **headers: str) -> JSONResponse:
    body = {"error": {"message": message, "type": "fortaleza_error"}}
    return JSONResponse(body, status_code=status, headers={"Cache-Control": "no-store", **headers})


def sanitize_payload(payload: object, cfg: GatewayConfig) -> Tuple[Optional[dict], Optional[str]]:
    """Devolve (corpo limpo para o Ollama, None) ou (None, motivo da recusa)."""
    if not isinstance(payload, dict):
        return None, "O corpo precisa ser um objeto JSON."
    unknown = sorted(set(payload) - ALLOWED_FIELDS)
    if unknown:
        return None, f"Campos não permitidos: {', '.join(unknown[:5])}."
    model = payload.get("model")
    if not isinstance(model, str) or model not in cfg.models:
        return None, "Modelo não permitido. Veja GET /v1/models."
    messages = payload.get("messages")
    if not isinstance(messages, list) or not (1 <= len(messages) <= 64):
        return None, "messages precisa ser uma lista de 1 a 64 mensagens."
    clean_messages = []
    for item in messages:
        if not isinstance(item, dict) or set(item) - {"role", "content"}:
            return None, "Cada mensagem aceita só role e content."
        if item.get("role") not in ROLES or not isinstance(item.get("content"), str):
            return None, "role precisa ser system, user ou assistant, e content precisa ser texto."
        clean_messages.append({"role": item["role"], "content": item["content"]})

    clean: dict = {"model": model, "messages": clean_messages}
    for key in ("temperature", "top_p", "frequency_penalty", "presence_penalty"):
        if key in payload:
            value = payload[key]
            if isinstance(value, bool) or not isinstance(value, (int, float)) or not (-2 <= value <= 2):
                return None, f"{key} precisa ser um número entre -2 e 2."
            clean[key] = value
    if "seed" in payload:
        if isinstance(payload["seed"], bool) or not isinstance(payload["seed"], int):
            return None, "seed precisa ser inteiro."
        clean["seed"] = payload["seed"]
    if "stop" in payload:
        stop = payload["stop"]
        if isinstance(stop, str):
            stop = [stop]
        if not isinstance(stop, list) or len(stop) > 4 or not all(isinstance(s, str) and len(s) <= 64 for s in stop):
            return None, "stop aceita até 4 textos curtos."
        clean["stop"] = stop
    if "response_format" in payload:
        fmt = payload["response_format"]
        if not isinstance(fmt, dict) or fmt.get("type") not in {"text", "json_object"} or set(fmt) - {"type"}:
            return None, "response_format aceita só text ou json_object."
        clean["response_format"] = {"type": fmt["type"]}
    if "stream" in payload:
        if not isinstance(payload["stream"], bool):
            return None, "stream precisa ser true ou false."
        clean["stream"] = payload["stream"]
    asked = payload.get("max_tokens")
    if asked is not None and (isinstance(asked, bool) or not isinstance(asked, int) or asked < 1):
        return None, "max_tokens precisa ser um inteiro positivo."
    clean["max_tokens"] = min(asked, cfg.max_tokens) if asked else cfg.max_tokens
    return clean, None


class Fila:
    """Uma pergunta por vez; quem espera mais que queue_wait recebe 503."""

    def __init__(self, cfg: GatewayConfig):
        self.cfg = cfg
        self.lock = asyncio.Lock()
        self.waiting = 0

    async def acquire(self) -> bool:
        if self.lock.locked() and self.waiting >= self.cfg.queue_max:
            return False
        self.waiting += 1
        try:
            await asyncio.wait_for(self.lock.acquire(), timeout=self.cfg.queue_wait)
            return True
        except asyncio.TimeoutError:
            return False
        finally:
            self.waiting -= 1

    def release(self) -> None:
        if self.lock.locked():
            self.lock.release()


def create_app(cfg: GatewayConfig, *, http_client: Optional[httpx.AsyncClient] = None) -> FastAPI:
    client = http_client or httpx.AsyncClient(
        timeout=httpx.Timeout(cfg.timeout, connect=5.0), limits=httpx.Limits(max_connections=4)
    )
    app = FastAPI(title="Fortaleza gateway", docs_url=None, redoc_url=None, openapi_url=None)
    audit = server.Audit(cfg.audit_log)
    fila = Fila(cfg)

    def identify(request: Request) -> Optional[str]:
        header = request.headers.get("authorization", "")
        scheme, _, token = header.partition(" ")
        if scheme.lower() != "bearer" or not token.strip():
            return None
        digest = hash_token(token.strip())
        found: Optional[str] = None
        for name, expected in cfg.tokens.items():  # percorre todos: tempo não revela qual falhou
            if hmac.compare_digest(digest, expected):
                found = name
        return found

    @app.middleware("http")
    async def guard(request: Request, call_next):
        if "origin" in request.headers:  # navegadores sempre mandam Origin; apps não
            return error(403, "Requisições de navegador não são aceitas aqui.")
        if request.method == "POST":
            try:
                length = int(request.headers.get("content-length", ""))
            except ValueError:
                return error(411, "Envie Content-Length.")
            if length > cfg.max_body:
                return error(413, "Corpo grande demais.")
        response = await call_next(request)
        response.headers["Cache-Control"] = "no-store"
        response.headers["X-Content-Type-Options"] = "nosniff"
        return response

    @app.get("/health")
    async def health() -> dict:
        return {"ok": True}

    @app.get("/v1/models")
    async def models(request: Request):
        app_name = identify(request)
        if app_name is None:
            audit.write("gateway_negado", motivo="token", rota="/v1/models")
            return error(401, "Token ausente ou inválido.")
        data = [{"id": m, "object": "model", "owned_by": "fortaleza"} for m in cfg.models]
        return {"object": "list", "data": data}

    @app.post("/v1/chat/completions")
    async def chat(request: Request):
        app_name = identify(request)
        if app_name is None:
            audit.write("gateway_negado", motivo="token", rota="/v1/chat/completions")
            return error(401, "Token ausente ou inválido.")
        raw = await request.body()
        if len(raw) > cfg.max_body:
            return error(413, "Corpo grande demais.")
        try:
            payload = json.loads(raw)
        except (ValueError, UnicodeDecodeError):
            return error(400, "JSON inválido.")
        body, reason = sanitize_payload(payload, cfg)
        if body is None:
            audit.write("gateway_negado", app=app_name, motivo="corpo")
            return error(422, reason or "Pedido inválido.")

        chars = sum(len(m["content"]) for m in body["messages"])
        digest = hashlib.sha256(raw).hexdigest()[:16]
        if not await fila.acquire():
            audit.write("gateway_ocupado", app=app_name, modelo=body["model"])
            return error(503, "A VPS está ocupada. Tente de novo mais tarde.", **{"Retry-After": "120"})

        started = time.monotonic()
        streaming = bool(body.get("stream"))
        handed_off = False  # no streaming, quem libera a fila é o relay
        try:
            if streaming:
                req = client.build_request("POST", f"{cfg.ollama_url}/v1/chat/completions", json=body)
                try:
                    upstream = await client.send(req, stream=True)
                except httpx.HTTPError:
                    audit.write("gateway_erro", app=app_name, modelo=body["model"], motivo="ollama_fora")
                    return error(502, "Não consegui falar com o Ollama.")
                if upstream.status_code >= 400:
                    status = upstream.status_code
                    await upstream.aclose()
                    audit.write("gateway_erro", app=app_name, modelo=body["model"], status=status)
                    return error(502, "O modelo recusou ou falhou.")
                handed_off = True

                async def relay():
                    try:
                        async for chunk in upstream.aiter_raw():
                            if await request.is_disconnected():
                                break
                            yield chunk
                    finally:
                        await upstream.aclose()
                        fila.release()
                        audit.write(
                            "gateway_ok", app=app_name, modelo=body["model"], stream=True,
                            segundos=round(time.monotonic() - started, 1), chars_entrada=chars, req=digest,
                        )

                return StreamingResponse(relay(), media_type="text/event-stream")

            task = asyncio.ensure_future(client.post(f"{cfg.ollama_url}/v1/chat/completions", json=body))
            while not task.done():
                await asyncio.wait({task}, timeout=2.0)
                if not task.done() and await request.is_disconnected():
                    task.cancel()  # quem pediu desistiu: libera a VPS
                    audit.write("gateway_cancelado", app=app_name, modelo=body["model"])
                    return error(499, "Cliente desconectou.")
            try:
                upstream = task.result()
            except httpx.TimeoutException:
                audit.write("gateway_erro", app=app_name, modelo=body["model"], motivo="timeout")
                return error(504, "O modelo demorou demais.")
            except httpx.HTTPError:
                audit.write("gateway_erro", app=app_name, modelo=body["model"], motivo="ollama_fora")
                return error(502, "Não consegui falar com o Ollama.")
            if upstream.status_code >= 400:
                audit.write("gateway_erro", app=app_name, modelo=body["model"], status=upstream.status_code)
                return error(502, "O modelo recusou ou falhou.")
            audit.write(
                "gateway_ok", app=app_name, modelo=body["model"], stream=False,
                segundos=round(time.monotonic() - started, 1), chars_entrada=chars, req=digest,
            )
            return JSONResponse(upstream.json())
        finally:
            if not handed_off:
                fila.release()

    return app


def cmd_gen_token(env_file: Path, name: str) -> int:
    if not NAME_RE.match(name):
        print("Nome inválido (minúsculas, números, - e _; até 32).", file=sys.stderr)
        return 2
    values = server.read_env_file(env_file)
    tokens = parse_tokens(values.get("FORTALEZA_GATEWAY_TOKENS", ""))
    if name in tokens:
        print(f"Já existe um token '{name}'. Revogue antes: python gateway.py revoke-token {name}", file=sys.stderr)
        return 1
    token = "ftz_" + secrets.token_urlsafe(32)
    tokens[name] = hash_token(token)
    server.write_env_value(env_file, "FORTALEZA_GATEWAY_TOKENS", ",".join(f"{n}:{h}" for n, h in tokens.items()))
    print(f"Token do app '{name}' (aparece só desta vez; copie e guarde no cofre):\n\n{token}\n")
    print("Depois de copiar, limpe a tela com:  clear")
    print("Reinicie para valer:  sudo systemctl restart fortaleza-gateway")
    return 0


def cmd_revoke_token(env_file: Path, name: str) -> int:
    values = server.read_env_file(env_file)
    tokens = parse_tokens(values.get("FORTALEZA_GATEWAY_TOKENS", ""))
    if name not in tokens:
        print(f"Não existe token '{name}'.", file=sys.stderr)
        return 1
    del tokens[name]
    server.write_env_value(env_file, "FORTALEZA_GATEWAY_TOKENS", ",".join(f"{n}:{h}" for n, h in tokens.items()))
    print(f"Token '{name}' revogado. Reinicie: sudo systemctl restart fortaleza-gateway")
    return 0


def main(argv: Optional[List[str]] = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("httpcore").setLevel(logging.WARNING)
    import os

    env_file = Path(os.environ.get("FORTALEZA_ENV_FILE", str(DEFAULT_ENV_FILE)))
    command = argv[0] if argv else "serve"
    if command in {"-h", "--help", "help"}:
        print(__doc__)
        return 0
    if command == "gen-token" and len(argv) == 2:
        return cmd_gen_token(env_file, argv[1])
    if command == "revoke-token" and len(argv) == 2:
        return cmd_revoke_token(env_file, argv[1])
    if command == "list-tokens":
        names = sorted(parse_tokens(server.read_env_file(env_file).get("FORTALEZA_GATEWAY_TOKENS", "")))
        print("\n".join(names) if names else "(nenhum)")
        return 0
    if command in {"gen-token", "revoke-token"}:
        print(f"Uso: python gateway.py {command} NOME", file=sys.stderr)
        return 2
    try:
        cfg = load_gateway_config(env_file)
    except server.ConfigError as exc:
        log.error("%s", exc)
        return 2
    if command == "check":
        print("Configuração do portão (sem segredos):")
        print(f"  escuta em:   {cfg.bind}:{cfg.port}")
        print(f"  apps:        {', '.join(sorted(cfg.tokens))}")
        print(f"  modelos:     {', '.join(cfg.models)}")
        print(f"  limites:     {cfg.max_tokens} tokens de saída, {int(cfg.timeout)} s por pergunta, fila de {cfg.queue_max}")
        return 0
    if command != "serve":
        print(f"Comando desconhecido: {command}. Veja: python gateway.py --help", file=sys.stderr)
        return 2

    import uvicorn

    log.info("Portão escutando só em %s:%s", cfg.bind, cfg.port)
    uvicorn.run(
        create_app(cfg),
        host=cfg.bind,
        port=cfg.port,
        proxy_headers=False,
        server_header=False,
        date_header=False,
        access_log=False,
        log_level="warning",
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
