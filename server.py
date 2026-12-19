#!/usr/bin/env python3
"""
Portal web da Fortaleza Digital.

- Escuta SOMENTE em 127.0.0.1. O acesso de fora chega pelo Tor (.onion) ou por
  um túnel SSH dentro da VPN. Não existe opção para escutar em 0.0.0.0.
- Valida o PIN pelo hash scrypt guardado no .env, com bloqueio progressivo
  contra força bruta. O PIN em texto puro nunca é gravado nem registrado.
- Modo "chat": fala direto com o Ollama local.
- Modo "agent": chama o Hermes Agent (desligado por padrão, ver
  FORTALEZA_AGENT_ENABLED no .env).

Uso:
    python server.py              inicia o portal
    python server.py set-pin      grava ou troca o PIN (pergunta no terminal)
    python server.py check        confere a configuração sem iniciar
    python server.py add-host H   libera um nome de host (ex.: o endereço .onion)
"""
from __future__ import annotations

import asyncio
import base64
import getpass
import hashlib
import hmac
import json
import logging
import math
import os
import re
import secrets
import signal
import sys
import time
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import List, Literal, Optional, Tuple
from urllib.parse import urlparse

import httpx
from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse, JSONResponse
from pydantic import BaseModel, Field, ValidationError
from starlette.middleware.trustedhost import TrustedHostMiddleware

BASE_DIR = Path(__file__).resolve().parent
BIND_HOST = "127.0.0.1"  # fixo de propósito
DEFAULT_ENV_FILE = BASE_DIR / ".env"
MIN_PIN_LEN = 8
MAX_BODY_BYTES = 256 * 1024
AGENT_OUTPUT_CAP = 200 * 1024
DEFAULT_MODELS = ("fortaleza-e2b:latest", "fortaleza-agil:latest", "fortaleza-e4b:latest")
LOOPBACK_NAMES = {"127.0.0.1", "localhost", "::1"}

SCRYPT_N, SCRYPT_R, SCRYPT_P = 2**15, 8, 1
PIN_HASH_RE = re.compile(r"^scrypt:(\d+):(\d+):(\d+):([A-Za-z0-9_-]+):([A-Za-z0-9_-]+)$")
MODEL_RE = re.compile(r"^[A-Za-z0-9._:/-]{1,100}$")
HOST_RE = re.compile(r"^[A-Za-z0-9.-]{1,253}$")
ENV_LINE_RE = re.compile(r"^\s*([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(.*?)\s*$")
ANSI_RE = re.compile(r"\x1b\[[0-9;?]*[ -/]*[@-~]|\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)|\x1b[@-Z\\-_]")
CONTROL_RE = re.compile(r"[\x00-\x08\x0b-\x1f\x7f]")

log = logging.getLogger("fortaleza")


class ConfigError(Exception):
    """Configuração inválida: o portal se recusa a iniciar."""


class UpstreamError(Exception):
    """Falha ao falar com o Ollama ou com o Hermes."""

    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status


# --------------------------------------------------------------------------
# PIN: hash scrypt (só o hash vai para o .env)
# --------------------------------------------------------------------------

def _b64e(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def _b64d(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def _scrypt(pin: str, salt: bytes, n: int, r: int, p: int) -> bytes:
    return hashlib.scrypt(
        pin.encode("utf-8"), salt=salt, n=n, r=r, p=p, maxmem=256 * n * r * p, dklen=32
    )


def hash_pin(pin: str, *, n: int = SCRYPT_N, r: int = SCRYPT_R, p: int = SCRYPT_P) -> str:
    salt = secrets.token_bytes(16)
    return f"scrypt:{n}:{r}:{p}:{_b64e(salt)}:{_b64e(_scrypt(pin, salt, n, r, p))}"


def parse_pin_hash(encoded: str) -> Tuple[int, int, int, bytes, bytes]:
    match = PIN_HASH_RE.match(encoded or "")
    if not match:
        raise ConfigError("FORTALEZA_WEB_PIN_HASH em formato inválido. Rode: python server.py set-pin")
    n, r, p = int(match.group(1)), int(match.group(2)), int(match.group(3))
    if n < 2**10 or n > 2**20 or n & (n - 1) or not (1 <= r <= 32) or not (1 <= p <= 16):
        raise ConfigError("Parâmetros do hash do PIN fora do esperado. Rode: python server.py set-pin")
    return n, r, p, _b64d(match.group(4)), _b64d(match.group(5))


def verify_pin(pin: str, encoded: str) -> bool:
    n, r, p, salt, expected = parse_pin_hash(encoded)
    return hmac.compare_digest(_scrypt(pin, salt, n, r, p), expected)


# --------------------------------------------------------------------------
# Configuração (.env lido pelo próprio portal; nada de segredo em os.environ)
# --------------------------------------------------------------------------

def read_env_file(path: Path) -> dict:
    values: dict = {}
    if not path.is_file():
        return values
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        match = ENV_LINE_RE.match(line)
        if not match:
            continue
        key, val = match.group(1), match.group(2)
        if len(val) >= 2 and val[0] == val[-1] and val[0] in "\"'":
            val = val[1:-1]
        else:
            val = val.split(" #", 1)[0].rstrip()
        values[key] = val
    return values


def write_env_value(path: Path, key: str, value: str, *, clear: Tuple[str, ...] = ()) -> None:
    """Troca (ou acrescenta) KEY=value no .env, mantendo permissão 600."""
    lines = path.read_text(encoding="utf-8").splitlines() if path.is_file() else []
    out: List[str] = []
    replaced = False
    for line in lines:
        match = ENV_LINE_RE.match(line)
        name = match.group(1) if match else None
        if name == key:
            if not replaced:
                out.append(f"{key}={value}")
                replaced = True
            continue
        if name in clear:
            out.append(f"{name}=")
            continue
        out.append(line)
    if not replaced:
        out.append(f"{key}={value}")
    tmp = path.with_name(path.name + ".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as handle:
        handle.write("\n".join(out) + "\n")
    os.chmod(tmp, 0o600)
    os.replace(tmp, path)


def _bool(value: str) -> bool:
    return value.strip().lower() in {"1", "true", "sim", "yes", "on"}


def _number(values: dict, key: str, default: float, low: float, high: float) -> float:
    raw = values.get(key, "").strip()
    if not raw:
        return default
    try:
        number = float(raw)
    except ValueError as exc:
        raise ConfigError(f"{key} precisa ser um número (recebi {raw!r}).") from exc
    if not (low <= number <= high):
        raise ConfigError(f"{key} precisa ficar entre {low:g} e {high:g}.")
    return number


@dataclass
class Config:
    pin_hash: str
    ollama_url: str = "http://127.0.0.1:11434"
    models: Tuple[str, ...] = DEFAULT_MODELS
    port: int = 8080
    allowed_hosts: Tuple[str, ...] = ("127.0.0.1", "localhost")
    agent_enabled: bool = False
    hermes_bin: str = "/home/ubuntu/.local/bin/hermes"
    hermes_pass_model: bool = True
    hermes_toolsets: str = ""
    chat_timeout: float = 300.0
    agent_timeout: float = 900.0
    max_prompt_chars: int = 8000
    max_history: int = 8
    audit_log: Path = BASE_DIR / "logs" / "audit.log"
    lock_max_fails: int = 5
    lock_base_seconds: int = 60
    lock_max_seconds: int = 3600
    warnings: List[str] = field(default_factory=list)


def load_config(env_file: Path) -> Config:
    values = read_env_file(env_file)
    # Variáveis FORTALEZA_* do processo têm prioridade (útil em testes).
    values.update({k: v for k, v in os.environ.items() if k.startswith("FORTALEZA_")})
    warnings: List[str] = []

    pin_hash = values.get("FORTALEZA_WEB_PIN_HASH", "").strip()
    plain = values.get("FORTALEZA_WEB_PIN", "")
    if pin_hash:
        parse_pin_hash(pin_hash)
    elif plain:
        if len(plain) < MIN_PIN_LEN:
            raise ConfigError(f"O PIN precisa ter pelo menos {MIN_PIN_LEN} caracteres.")
        pin_hash = hash_pin(plain)
        warnings.append(
            "PIN em texto puro no .env. Rode 'python server.py set-pin' para guardar só o hash."
        )
    else:
        raise ConfigError("PIN não configurado. Rode: python server.py set-pin")

    ollama_url = values.get("FORTALEZA_OLLAMA_URL", "http://127.0.0.1:11434").strip().rstrip("/")
    parsed = urlparse(ollama_url)
    if parsed.scheme != "http" or (parsed.hostname or "") not in LOOPBACK_NAMES:
        raise ConfigError("FORTALEZA_OLLAMA_URL precisa apontar para o Ollama local (http://127.0.0.1:11434).")

    models_raw = values.get("FORTALEZA_MODELS", "").strip()
    models = tuple(m.strip() for m in models_raw.split(",") if m.strip()) if models_raw else DEFAULT_MODELS
    for model in models:
        if not MODEL_RE.match(model):
            raise ConfigError(f"Nome de modelo inválido em FORTALEZA_MODELS: {model!r}")

    hosts = ["127.0.0.1", "localhost"]
    for host in values.get("FORTALEZA_ALLOWED_HOSTS", "").split(","):
        host = host.strip().lower()
        if not host:
            continue
        if not HOST_RE.match(host):
            raise ConfigError(f"Host inválido em FORTALEZA_ALLOWED_HOSTS: {host!r}")
        if host not in hosts:
            hosts.append(host)

    hermes_bin = values.get("FORTALEZA_HERMES_BIN", "").strip() or "/home/ubuntu/.local/bin/hermes"
    agent_enabled = _bool(values.get("FORTALEZA_AGENT_ENABLED", "0"))
    if agent_enabled and not os.access(hermes_bin, os.X_OK):
        warnings.append(f"Modo Agente ligado, mas {hermes_bin} não é executável. Ajuste FORTALEZA_HERMES_BIN.")

    audit_raw = values.get("FORTALEZA_AUDIT_LOG", "").strip()
    return Config(
        pin_hash=pin_hash,
        ollama_url=ollama_url,
        models=models,
        port=int(_number(values, "FORTALEZA_PORT", 8080, 1024, 65535)),
        allowed_hosts=tuple(hosts),
        agent_enabled=agent_enabled,
        hermes_bin=hermes_bin,
        hermes_pass_model=_bool(values.get("FORTALEZA_HERMES_PASS_MODEL", "1")),
        hermes_toolsets=values.get("FORTALEZA_HERMES_TOOLSETS", "").strip(),
        chat_timeout=_number(values, "FORTALEZA_CHAT_TIMEOUT", 300, 10, 3600),
        agent_timeout=_number(values, "FORTALEZA_AGENT_TIMEOUT", 900, 10, 7200),
        max_prompt_chars=int(_number(values, "FORTALEZA_MAX_PROMPT_CHARS", 8000, 100, 20000)),
        audit_log=Path(audit_raw) if audit_raw else BASE_DIR / "logs" / "audit.log",
        warnings=warnings,
    )


# --------------------------------------------------------------------------
# Portão: PIN com bloqueio progressivo (global; atrás do Tor todos vêm de 127.0.0.1)
# --------------------------------------------------------------------------

class Gate:
    def __init__(self, cfg: Config):
        self.cfg = cfg
        self._fails = 0
        self._level = 0
        self._locked_until = 0.0
        self._fast_digest: Optional[bytes] = None
        self._lock = asyncio.Lock()

    def retry_after(self) -> int:
        return max(0, math.ceil(self._locked_until - time.monotonic()))

    async def check(self, pin: Optional[str]) -> Tuple[bool, int]:
        async with self._lock:
            wait = self.retry_after()
            if wait > 0:
                return False, wait
            ok = False
            if pin and len(pin) <= 256:
                digest = hashlib.sha256(pin.encode("utf-8")).digest()
                if self._fast_digest is not None:
                    ok = hmac.compare_digest(digest, self._fast_digest)
                else:
                    ok = await asyncio.to_thread(verify_pin, pin, self.cfg.pin_hash)
                    if ok:
                        self._fast_digest = digest
            if ok:
                self._fails = 0
                self._level = 0
                return True, 0
            self._fails += 1
            if self._fails >= self.cfg.lock_max_fails:
                seconds = min(self.cfg.lock_base_seconds * 2**self._level, self.cfg.lock_max_seconds)
                self._locked_until = time.monotonic() + seconds
                self._level += 1
                self._fails = 0
                return False, int(seconds)
            return False, 0


# --------------------------------------------------------------------------
# Auditoria: registra o que aconteceu, nunca o PIN nem o texto da pergunta
# --------------------------------------------------------------------------

class Audit:
    def __init__(self, path: Path, max_bytes: int = 5 * 1024 * 1024):
        self.path = path
        self.max_bytes = max_bytes

    def write(self, event: str, **fields) -> None:
        record = {"ts": datetime.now(timezone.utc).isoformat(timespec="seconds"), "event": event, **fields}
        try:
            self.path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            if self.path.exists() and self.path.stat().st_size > self.max_bytes:
                self.path.replace(self.path.with_name(self.path.name + ".1"))
            fd = os.open(self.path, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
            with os.fdopen(fd, "a", encoding="utf-8") as handle:
                handle.write(json.dumps(record, ensure_ascii=False) + "\n")
        except OSError as exc:
            log.warning("Não consegui gravar a auditoria: %s", exc)


# --------------------------------------------------------------------------
# Ollama e Hermes
# --------------------------------------------------------------------------

class HistoryItem(BaseModel):
    role: Literal["user", "assistant"]
    content: str = Field(max_length=20000)


class AskRequest(BaseModel):
    mode: Literal["chat", "agent"]
    model: str = Field(min_length=1, max_length=100)
    prompt: str = Field(min_length=1, max_length=20000)
    history: List[HistoryItem] = Field(default_factory=list, max_length=20)


def clean_output(raw: bytes) -> str:
    text = raw.decode("utf-8", "replace")
    text = ANSI_RE.sub("", text).replace("\r\n", "\n").replace("\r", "\n")
    return CONTROL_RE.sub("", text)


def child_env() -> dict:
    """Ambiente do Hermes: herda o do serviço, sem nenhuma variável FORTALEZA_*."""
    env = {k: v for k, v in os.environ.items() if not k.startswith("FORTALEZA_")}
    home = env.get("HOME") or str(Path.home())
    local_bin = str(Path(home) / ".local" / "bin")
    path = env.get("PATH", "/usr/local/bin:/usr/bin:/bin")
    if local_bin not in path.split(":"):
        path = f"{local_bin}:{path}"
    env.update(PATH=path, HOME=home, TERM="dumb", NO_COLOR="1", PYTHONUNBUFFERED="1")
    return env


async def _read_capped(stream: asyncio.StreamReader, cap: int) -> Tuple[bytes, bool]:
    buffer = bytearray()
    truncated = False
    while True:
        chunk = await stream.read(65536)
        if not chunk:
            break
        room = cap - len(buffer)
        if room > 0:
            buffer.extend(chunk[:room])
        if len(chunk) > room:
            truncated = True
    return bytes(buffer), truncated


async def _kill_group(proc: asyncio.subprocess.Process) -> None:
    for sig in (signal.SIGTERM, signal.SIGKILL):
        try:
            os.killpg(proc.pid, sig)
        except ProcessLookupError:
            return
        try:
            await asyncio.wait_for(proc.wait(), timeout=5)
            return
        except asyncio.TimeoutError:
            continue


async def ask_ollama(client: httpx.AsyncClient, cfg: Config, model: str, prompt: str,
                     history: List[HistoryItem]) -> str:
    messages = [{"role": h.role, "content": h.content} for h in history[-cfg.max_history:]]
    budget = cfg.max_prompt_chars * 3
    while messages and sum(len(m["content"]) for m in messages) > budget:
        messages.pop(0)
    messages.append({"role": "user", "content": prompt})
    try:
        response = await client.post(
            f"{cfg.ollama_url}/api/chat",
            json={"model": model, "messages": messages, "stream": False},
            timeout=cfg.chat_timeout,
        )
    except httpx.TimeoutException as exc:
        raise UpstreamError(504, f"O Ollama não respondeu em {int(cfg.chat_timeout)} s.") from exc
    except httpx.HTTPError as exc:
        raise UpstreamError(502, "Não consegui falar com o Ollama em 127.0.0.1. Confira: systemctl status ollama") from exc
    if response.status_code == 404:
        raise UpstreamError(502, f"O Ollama não encontrou o modelo {model}. Confira: ollama list")
    if response.status_code != 200:
        raise UpstreamError(502, f"O Ollama respondeu com erro {response.status_code}.")
    try:
        content = response.json()["message"]["content"]
    except (ValueError, KeyError, TypeError) as exc:
        raise UpstreamError(502, "O Ollama respondeu num formato inesperado.") from exc
    if not isinstance(content, str):
        raise UpstreamError(502, "O Ollama respondeu num formato inesperado.")
    return content.strip() or "(resposta vazia)"


async def ask_hermes(cfg: Config, model: str, prompt: str) -> str:
    args = [cfg.hermes_bin, "chat"]
    if cfg.hermes_pass_model:
        args += ["--model", model]
    if cfg.hermes_toolsets:
        args += ["--toolsets", cfg.hermes_toolsets]
    args.append("--query=" + prompt)  # sem shell: o texto chega literal, nada é interpretado
    try:
        proc = await asyncio.create_subprocess_exec(
            *args,
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            env=child_env(),
            cwd=str(Path.home()),
            start_new_session=True,
        )
    except FileNotFoundError as exc:
        raise UpstreamError(502, f"Hermes não encontrado em {cfg.hermes_bin}. Ajuste FORTALEZA_HERMES_BIN.") from exc
    except PermissionError as exc:
        raise UpstreamError(502, f"Sem permissão para executar {cfg.hermes_bin}.") from exc

    assert proc.stdout is not None and proc.stderr is not None
    out_task = asyncio.create_task(_read_capped(proc.stdout, AGENT_OUTPUT_CAP))
    err_task = asyncio.create_task(_read_capped(proc.stderr, AGENT_OUTPUT_CAP))
    try:
        await asyncio.wait_for(proc.wait(), timeout=cfg.agent_timeout)
    except asyncio.TimeoutError:
        await _kill_group(proc)
        for task in (out_task, err_task):
            task.cancel()
        raise UpstreamError(504, f"O Hermes passou de {int(cfg.agent_timeout)} s e foi interrompido.")
    (out, out_truncated), (err, _) = await asyncio.gather(out_task, err_task)
    text = clean_output(out).strip()
    if proc.returncode != 0:
        tail = (clean_output(err).strip() or text)[-1500:]
        raise UpstreamError(502, f"O Hermes terminou com erro (código {proc.returncode}).\n{tail}".rstrip())
    if out_truncated:
        text += "\n\n[saída cortada: passou de 200 KB]"
    return text or "(o Hermes não devolveu texto)"


# --------------------------------------------------------------------------
# Aplicação web
# --------------------------------------------------------------------------

def security_headers() -> dict:
    return {
        "X-Content-Type-Options": "nosniff",
        "Referrer-Policy": "no-referrer",
        "X-Frame-Options": "DENY",
        "Cache-Control": "no-store",
        "Cross-Origin-Opener-Policy": "same-origin",
        "Cross-Origin-Resource-Policy": "same-origin",
        "Permissions-Policy": "camera=(), microphone=(), geolocation=(), payment=(), usb=()",
    }


def create_app(cfg: Config, *, http_client: Optional[httpx.AsyncClient] = None) -> FastAPI:
    index_template = (BASE_DIR / "index.html").read_text(encoding="utf-8")
    gate = Gate(cfg)
    audit = Audit(cfg.audit_log)
    busy = asyncio.Lock()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        client = http_client or httpx.AsyncClient(
            timeout=httpx.Timeout(cfg.chat_timeout, connect=5.0), trust_env=False
        )
        app.state.http = client
        try:
            yield
        finally:
            if http_client is None:
                await client.aclose()

    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None, lifespan=lifespan)

    @app.middleware("http")
    async def guard(request: Request, call_next):
        if request.method == "POST":
            length = request.headers.get("content-length", "")
            if not length.isdigit():
                return JSONResponse({"detail": "Envie o cabeçalho Content-Length."}, status_code=411)
            if int(length) > MAX_BODY_BYTES:
                return JSONResponse({"detail": "Mensagem grande demais."}, status_code=413)
        response = await call_next(request)
        for name, value in security_headers().items():
            response.headers.setdefault(name, value)
        response.headers.setdefault(
            "Content-Security-Policy", "default-src 'none'; frame-ancestors 'none'; base-uri 'none'"
        )
        return response

    # Por último = mais externo: host desconhecido é recusado antes de tudo.
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=list(cfg.allowed_hosts))

    async def require_pin(request: Request) -> Optional[JSONResponse]:
        ok, wait = await gate.check(request.headers.get("x-pin"))
        if ok:
            return None
        if wait > 0:
            audit.write("bloqueio", retry_after=wait)
            return JSONResponse(
                {"detail": f"Muitas tentativas erradas. Aguarde {wait} s.", "retry_after": wait},
                status_code=429,
                headers={"Retry-After": str(wait)},
            )
        audit.write("pin_incorreto")
        return JSONResponse({"detail": "PIN incorreto."}, status_code=401)

    async def status_payload(client: httpx.AsyncClient) -> dict:
        installed: List[str] = []
        ollama_ok = False
        try:
            response = await client.get(f"{cfg.ollama_url}/api/tags", timeout=3)
            if response.status_code == 200:
                ollama_ok = True
                installed = [m.get("name", "") for m in response.json().get("models", [])]
        except (httpx.HTTPError, ValueError):
            pass
        return {
            "models": list(cfg.models),
            "installed": [m for m in cfg.models if m in installed],
            "ollama": ollama_ok,
            "agent_enabled": cfg.agent_enabled,
            "busy": busy.locked(),
            "max_prompt_chars": cfg.max_prompt_chars,
        }

    @app.get("/", include_in_schema=False)
    async def index() -> HTMLResponse:
        nonce = secrets.token_urlsafe(18)
        response = HTMLResponse(index_template.replace("__CSP_NONCE__", nonce))
        response.headers["Content-Security-Policy"] = (
            f"default-src 'none'; script-src 'nonce-{nonce}'; style-src 'nonce-{nonce}'; "
            "connect-src 'self'; img-src 'self' data:; base-uri 'none'; form-action 'none'; "
            "frame-ancestors 'none'"
        )
        return response

    @app.get("/health", include_in_schema=False)
    async def health() -> dict:
        return {"ok": True}

    @app.post("/unlock", include_in_schema=False)
    async def unlock(request: Request):
        denied = await require_pin(request)
        if denied:
            return denied
        audit.write("destrancado")
        return await status_payload(request.app.state.http)

    @app.post("/ask", include_in_schema=False)
    async def ask(request: Request):
        denied = await require_pin(request)
        if denied:
            return denied
        try:
            body = AskRequest.model_validate_json(await request.body())
        except ValidationError:
            return JSONResponse({"detail": "Pedido inválido: confira modo, modelo e texto."}, status_code=422)
        if body.model not in cfg.models:
            return JSONResponse({"detail": "Modelo não permitido neste portal."}, status_code=400)
        prompt = body.prompt.strip()
        if not prompt:
            return JSONResponse({"detail": "Escreva algo antes de enviar."}, status_code=422)
        if len(prompt) > cfg.max_prompt_chars:
            return JSONResponse(
                {"detail": f"Texto longo demais: o limite é {cfg.max_prompt_chars} caracteres."}, status_code=413
            )
        if body.mode == "agent" and not cfg.agent_enabled:
            return JSONResponse(
                {"detail": "O modo Agente está desligado. Para ligar, ponha FORTALEZA_AGENT_ENABLED=1 "
                           "no .env e reinicie o portal."},
                status_code=403,
            )
        if busy.locked():
            return JSONResponse(
                {"detail": "A Fortaleza está ocupada com outra resposta. Tente de novo quando ela terminar."},
                status_code=503,
            )
        async with busy:
            started = time.monotonic()
            prompt_hash = hashlib.sha256(prompt.encode("utf-8")).hexdigest()[:16]
            try:
                if body.mode == "chat":
                    answer = await ask_ollama(request.app.state.http, cfg, body.model, prompt, body.history)
                else:
                    answer = await ask_hermes(cfg, body.model, prompt)
            except UpstreamError as exc:
                audit.write("pergunta", mode=body.mode, model=body.model, prompt_sha256=prompt_hash,
                            prompt_chars=len(prompt), seconds=round(time.monotonic() - started, 1),
                            ok=False, status=exc.status)
                return JSONResponse({"detail": str(exc)}, status_code=exc.status)
            seconds = round(time.monotonic() - started, 1)
        audit.write("pergunta", mode=body.mode, model=body.model, prompt_sha256=prompt_hash,
                    prompt_chars=len(prompt), seconds=seconds, ok=True)
        return {"answer": answer, "mode": body.mode, "model": body.model, "seconds": seconds}

    return app


# --------------------------------------------------------------------------
# Linha de comando
# --------------------------------------------------------------------------

def cmd_set_pin(env_file: Path) -> int:
    print("O PIN fica só como hash no .env. Use pelo menos 8 caracteres; 12 ou mais é melhor.")
    pin = getpass.getpass("Novo PIN: ")
    if len(pin) < MIN_PIN_LEN:
        print(f"PIN curto demais: use pelo menos {MIN_PIN_LEN} caracteres.", file=sys.stderr)
        return 1
    if len(pin) > 256:
        print("PIN longo demais (máximo 256 caracteres).", file=sys.stderr)
        return 1
    if pin != getpass.getpass("Repita o PIN: "):
        print("Os dois PINs não batem. Nada foi alterado.", file=sys.stderr)
        return 1
    write_env_value(env_file, "FORTALEZA_WEB_PIN_HASH", hash_pin(pin), clear=("FORTALEZA_WEB_PIN",))
    print(f"PIN gravado em {env_file} (só o hash). Agora reinicie: sudo systemctl restart fortaleza-portal")
    return 0


def cmd_add_host(env_file: Path, host: str) -> int:
    host = host.strip().lower()
    if not HOST_RE.match(host):
        print(f"Host inválido: {host!r}", file=sys.stderr)
        return 1
    current = [h.strip() for h in read_env_file(env_file).get("FORTALEZA_ALLOWED_HOSTS", "").split(",") if h.strip()]
    if host in current:
        print(f"{host} já estava liberado.")
        return 0
    write_env_value(env_file, "FORTALEZA_ALLOWED_HOSTS", ",".join(current + [host]))
    print(f"{host} liberado em FORTALEZA_ALLOWED_HOSTS.")
    return 0


def cmd_check(cfg: Config) -> int:
    print("Configuração da Fortaleza (sem segredos):")
    print(f"  escuta em:       {BIND_HOST}:{cfg.port}")
    print(f"  hosts liberados: {', '.join(cfg.allowed_hosts)}")
    print(f"  ollama:          {cfg.ollama_url}")
    print(f"  modelos:         {', '.join(cfg.models)}")
    print(f"  modo agente:     {'LIGADO' if cfg.agent_enabled else 'desligado'} ({cfg.hermes_bin})")
    print(f"  auditoria:       {cfg.audit_log}")
    problems = 0
    try:
        with httpx.Client(timeout=3, trust_env=False) as client:
            names = [m.get("name") for m in client.get(f"{cfg.ollama_url}/api/tags").json().get("models", [])]
        for model in cfg.models:
            mark = "ok" if model in names else "NÃO INSTALADO"
            print(f"  - {model}: {mark}")
    except (httpx.HTTPError, ValueError):
        print("  ! Ollama fora do ar ou inacessível.")
        problems += 1
    for warning in cfg.warnings:
        print(f"  ! {warning}")
    return 1 if problems else 0


def main(argv: Optional[List[str]] = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    # Menos metadado no journal: não registrar cada requisição ao Ollama.
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("httpcore").setLevel(logging.WARNING)
    env_file = Path(os.environ.get("FORTALEZA_ENV_FILE", str(DEFAULT_ENV_FILE)))
    command = argv[0] if argv else "serve"
    if command in {"-h", "--help", "help"}:
        print(__doc__)
        return 0
    if command == "set-pin":
        return cmd_set_pin(env_file)
    if command == "add-host":
        if len(argv) != 2:
            print("Uso: python server.py add-host ENDERECO", file=sys.stderr)
            return 2
        return cmd_add_host(env_file, argv[1])
    try:
        cfg = load_config(env_file)
    except ConfigError as exc:
        log.error("%s", exc)
        return 2
    for warning in cfg.warnings:
        log.warning("%s", warning)
    if command == "check":
        return cmd_check(cfg)
    if command != "serve":
        print(f"Comando desconhecido: {command}. Veja: python server.py --help", file=sys.stderr)
        return 2

    import uvicorn

    log.info("Fortaleza escutando só em %s:%s", BIND_HOST, cfg.port)
    uvicorn.run(
        create_app(cfg),
        host=BIND_HOST,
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
