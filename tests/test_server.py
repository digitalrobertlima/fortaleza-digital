"""Testes do portal. Rodar: .venv/bin/python -m pytest -q"""
from __future__ import annotations

import json
import os
import re
import stat
import sys
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import server  # noqa: E402

PIN = "senha-de-teste-123"
FAST_HASH = server.hash_pin(PIN, n=2**10, r=8, p=1)  # hash leve só para os testes


def fake_ollama(request: httpx.Request) -> httpx.Response:
    if request.url.path == "/api/tags":
        return httpx.Response(200, json={"models": [{"name": "fortaleza-e2b:latest"}]})
    if request.url.path == "/api/chat":
        body = json.loads(request.content)
        if body["model"] == "fortaleza-e4b:latest":
            return httpx.Response(404, json={"error": "model not found"})
        last = body["messages"][-1]["content"]
        return httpx.Response(200, json={"message": {"role": "assistant", "content": f"eco: {last}"},
                                         "extra": len(body["messages"])})
    return httpx.Response(404)


def make_client(tmp_path: Path, **overrides) -> TestClient:
    cfg = server.Config(
        pin_hash=FAST_HASH,
        allowed_hosts=("127.0.0.1", "localhost", "testserver"),
        audit_log=tmp_path / "audit.log",
        **overrides,
    )
    http = httpx.AsyncClient(transport=httpx.MockTransport(fake_ollama))
    return TestClient(server.create_app(cfg, http_client=http))


@pytest.fixture
def client(tmp_path):
    with make_client(tmp_path) as c:
        yield c


def fake_hermes(tmp_path: Path, body: str) -> str:
    script = tmp_path / "hermes"
    script.write_text("#!/usr/bin/env bash\n" + body + "\n")
    script.chmod(0o755)
    return str(script)


# ---------------- página e cabeçalhos ----------------

def test_index_usa_nonce_novo_no_csp(client):
    first = client.get("/")
    second = client.get("/")
    assert first.status_code == 200
    nonce = re.search(r"'nonce-([^']+)'", first.headers["content-security-policy"]).group(1)
    assert f'nonce="{nonce}"' in first.text
    assert "__CSP_NONCE__" not in first.text
    assert nonce not in second.text
    assert first.headers["x-frame-options"] == "DENY"
    assert first.headers["cache-control"] == "no-store"
    assert "server" not in first.headers


def test_health_e_aberto(client):
    assert client.get("/health").json() == {"ok": True}


def test_host_desconhecido_e_recusado(client):
    assert client.get("/health", headers={"Host": "evil.example"}).status_code == 400


def test_post_sem_tamanho_ou_grande_demais(client):
    big = "x" * (server.MAX_BODY_BYTES + 10)
    r = client.post("/unlock", content=big, headers={"X-Pin": PIN, "Content-Type": "application/json"})
    assert r.status_code == 413


# ---------------- PIN ----------------

def test_pin_errado_401_e_auditoria_sem_pin(client, tmp_path):
    r = client.post("/unlock", headers={"X-Pin": "errado-errado"})
    assert r.status_code == 401
    log = (tmp_path / "audit.log").read_text()
    assert "pin_incorreto" in log and "errado-errado" not in log
    assert stat.S_IMODE((tmp_path / "audit.log").stat().st_mode) == 0o600


def test_bloqueio_depois_de_5_erros(client):
    codes = [client.post("/unlock", headers={"X-Pin": f"errado-{i}"}).status_code for i in range(5)]
    assert codes == [401, 401, 401, 401, 429]
    locked = client.post("/unlock", headers={"X-Pin": PIN})
    assert locked.status_code == 429
    assert int(locked.headers["retry-after"]) > 0


def test_pin_certo_devolve_status(client):
    r = client.post("/unlock", headers={"X-Pin": PIN})
    assert r.status_code == 200
    data = r.json()
    assert data["ollama"] is True
    assert data["installed"] == ["fortaleza-e2b:latest"]
    assert data["agent_enabled"] is False


def test_sem_pin_401(client):
    assert client.post("/ask", json={"mode": "chat", "model": "fortaleza-e2b:latest", "prompt": "oi"}).status_code == 401


# ---------------- modo chat ----------------

def ask(client, **body):
    payload = {"mode": "chat", "model": "fortaleza-e2b:latest", "prompt": "oi"}
    payload.update(body)
    return client.post("/ask", json=payload, headers={"X-Pin": PIN})


def test_chat_responde(client, tmp_path):
    r = ask(client, prompt="olá fortaleza")
    assert r.status_code == 200
    assert r.json()["answer"] == "eco: olá fortaleza"
    assert isinstance(r.json()["seconds"], float)
    log = (tmp_path / "audit.log").read_text()
    assert "olá fortaleza" not in log and "prompt_sha256" in log


def test_chat_modelo_nao_permitido(client):
    assert ask(client, model="llama-qualquer").status_code == 400


def test_chat_modelo_ausente_no_ollama(client):
    r = ask(client, model="fortaleza-e4b:latest")
    assert r.status_code == 502 and "ollama list" in r.json()["detail"]


def test_chat_pedido_invalido(client):
    assert ask(client, mode="root").status_code == 422
    assert ask(client, prompt="   ").status_code == 422


def test_chat_limite_de_texto(tmp_path):
    with make_client(tmp_path, max_prompt_chars=100) as c:
        assert ask(c, prompt="a" * 101).status_code == 413


# ---------------- modo agente ----------------

def test_agente_desligado_por_padrao(client):
    r = ask(client, mode="agent")
    assert r.status_code == 403 and "FORTALEZA_AGENT_ENABLED" in r.json()["detail"]


def test_agente_recebe_texto_literal_e_sem_segredos(tmp_path, monkeypatch):
    monkeypatch.setenv("FORTALEZA_SEGREDO_TESTE", "nao-deveria-vazar")
    hermes = fake_hermes(tmp_path, 'printf "%s\\n" "$@"; env | grep -c "^FORTALEZA_" || true')
    with make_client(tmp_path, agent_enabled=True, hermes_bin=hermes) as c:
        r = ask(c, mode="agent", prompt="$(rm -rf ~) `id`; echo oi")
    assert r.status_code == 200, r.text
    lines = r.json()["answer"].splitlines()
    assert lines[:3] == ["chat", "--model", "fortaleza-e2b:latest"]
    assert "--query=$(rm -rf ~) `id`; echo oi" in lines
    assert lines[-1] == "0"


def test_agente_erro_devolve_502(tmp_path):
    hermes = fake_hermes(tmp_path, 'echo "falhou feio" >&2; exit 3')
    with make_client(tmp_path, agent_enabled=True, hermes_bin=hermes) as c:
        r = ask(c, mode="agent")
    assert r.status_code == 502 and "código 3" in r.json()["detail"] and "falhou feio" in r.json()["detail"]


def test_agente_tempo_esgotado_504(tmp_path):
    hermes = fake_hermes(tmp_path, "sleep 30")
    with make_client(tmp_path, agent_enabled=True, hermes_bin=hermes, agent_timeout=1) as c:
        r = ask(c, mode="agent")
    assert r.status_code == 504


def test_agente_binario_inexistente(tmp_path):
    with make_client(tmp_path, agent_enabled=True, hermes_bin=str(tmp_path / "nao-existe")) as c:
        r = ask(c, mode="agent")
    assert r.status_code == 502 and "FORTALEZA_HERMES_BIN" in r.json()["detail"]


def test_limpa_codigos_ansi():
    assert server.clean_output(b"\x1b[31mvermelho\x1b[0m\r\nok\x07") == "vermelho\nok"


# ---------------- configuração e CLI ----------------

def test_hash_do_pin():
    encoded = server.hash_pin("abcdefgh", n=2**10)
    assert server.verify_pin("abcdefgh", encoded)
    assert not server.verify_pin("abcdefgi", encoded)


def test_config_recusa_ollama_fora_do_localhost(tmp_path, monkeypatch):
    env = tmp_path / ".env"
    env.write_text(f"FORTALEZA_WEB_PIN_HASH={FAST_HASH}\nFORTALEZA_OLLAMA_URL=http://10.0.0.5:11434\n")
    with pytest.raises(server.ConfigError):
        server.load_config(env)


def test_config_exige_pin(tmp_path):
    env = tmp_path / ".env"
    env.write_text("FORTALEZA_PORT=8080\n")
    with pytest.raises(server.ConfigError):
        server.load_config(env)


def test_config_le_hosts_e_comentarios(tmp_path):
    env = tmp_path / ".env"
    env.write_text(
        "# comentário\n"
        f"FORTALEZA_WEB_PIN_HASH='{FAST_HASH}'\n"
        "FORTALEZA_ALLOWED_HOSTS=abc.onion , Outro.Local # nota\n"
    )
    cfg = server.load_config(env)
    assert cfg.allowed_hosts == ("127.0.0.1", "localhost", "abc.onion", "outro.local")
    assert cfg.agent_enabled is False


def test_set_pin_grava_so_o_hash(tmp_path, monkeypatch):
    env = tmp_path / ".env"
    env.write_text("FORTALEZA_WEB_PIN=antigo-em-texto\nFORTALEZA_PORT=8080\n")
    answers = iter(["novo-pin-seguro", "novo-pin-seguro"])
    monkeypatch.setattr(server.getpass, "getpass", lambda _prompt="": next(answers))
    assert server.cmd_set_pin(env) == 0
    text = env.read_text()
    assert "novo-pin-seguro" not in text and "antigo-em-texto" not in text
    assert "FORTALEZA_WEB_PIN=\n" in text and "FORTALEZA_PORT=8080" in text
    assert stat.S_IMODE(env.stat().st_mode) == 0o600
    cfg = server.load_config(env)
    assert server.verify_pin("novo-pin-seguro", cfg.pin_hash)


def test_add_host_idempotente(tmp_path):
    env = tmp_path / ".env"
    env.write_text("FORTALEZA_ALLOWED_HOSTS=\n")
    assert server.cmd_add_host(env, "xyz.onion") == 0
    assert server.cmd_add_host(env, "xyz.onion") == 0
    assert server.read_env_file(env)["FORTALEZA_ALLOWED_HOSTS"] == "xyz.onion"
    assert server.cmd_add_host(env, "inválido host") == 1
