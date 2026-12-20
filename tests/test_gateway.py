"""Testes do portão de API. Rodar: .venv/bin/python -m pytest -q"""
from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import gateway  # noqa: E402
import server  # noqa: E402

TOKEN = "ftz_token-de-teste"
OTHER = "ftz_outro-token"


def make_cfg(tmp_path: Path, **overrides) -> gateway.GatewayConfig:
    return gateway.GatewayConfig(
        tokens={"reels": gateway.hash_token(TOKEN), "celular": gateway.hash_token(OTHER)},
        bind="127.0.0.1",
        audit_log=tmp_path / "audit.log",
        **overrides,
    )


def ollama_ok(request: httpx.Request) -> httpx.Response:
    assert request.url.path == "/v1/chat/completions"
    body = json.loads(request.content)
    return httpx.Response(200, json={
        "id": "x", "object": "chat.completion", "model": body["model"],
        "choices": [{"index": 0, "message": {"role": "assistant", "content": "olá"}, "finish_reason": "stop"}],
        "visto": body,  # os testes olham o que realmente chegou ao Ollama
    })


def make_client(tmp_path: Path, handler=ollama_ok, **overrides) -> TestClient:
    cfg = make_cfg(tmp_path, **overrides)
    http = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    return TestClient(gateway.create_app(cfg, http_client=http))


def auth(token: str = TOKEN) -> dict:
    return {"Authorization": f"Bearer {token}"}


def valid_body(**extra) -> dict:
    return {"model": "fortaleza-e2b:latest", "messages": [{"role": "user", "content": "oi"}], **extra}


@pytest.fixture
def client(tmp_path):
    with make_client(tmp_path) as c:
        yield c


# ---------------- token e rotas ----------------

def test_health_nao_pede_token(client):
    assert client.get("/health").json() == {"ok": True}


def test_sem_token_ou_errado_401(client):
    assert client.post("/v1/chat/completions", json=valid_body()).status_code == 401
    assert client.post("/v1/chat/completions", json=valid_body(), headers=auth("ftz_errado")).status_code == 401
    assert client.get("/v1/models").status_code == 401


def test_dois_tokens_funcionam_e_aparecem_na_auditoria(client, tmp_path):
    assert client.post("/v1/chat/completions", json=valid_body(), headers=auth()).status_code == 200
    assert client.post("/v1/chat/completions", json=valid_body(), headers=auth(OTHER)).status_code == 200
    audit = (tmp_path / "audit.log").read_text()
    assert '"app": "reels"' in audit and '"app": "celular"' in audit


def test_models_so_lista_os_permitidos(client):
    ids = [m["id"] for m in client.get("/v1/models", headers=auth()).json()["data"]]
    assert ids == list(server.DEFAULT_MODELS)


def test_rotas_do_ollama_nao_existem(client):
    for path in ("/api/pull", "/api/delete", "/api/create", "/api/tags", "/v1/embeddings", "/docs", "/openapi.json"):
        assert client.post(path, headers=auth()).status_code in (404, 405)
        assert client.get(path, headers=auth()).status_code in (404, 405)


def test_requisicao_de_navegador_e_recusada(client):
    r = client.post("/v1/chat/completions", json=valid_body(), headers={**auth(), "Origin": "https://evil.example"})
    assert r.status_code == 403


# ---------------- validação do corpo ----------------

def test_modelo_fora_da_lista_422(client):
    r = client.post("/v1/chat/completions", json=valid_body(model="llama3:70b"), headers=auth())
    assert r.status_code == 422


@pytest.mark.parametrize("extra", [
    {"tools": [{"type": "function"}]},
    {"keep_alive": -1},
    {"options": {"num_ctx": 999999}},
    {"n": 5},
])
def test_campos_perigosos_sao_recusados(client, extra):
    r = client.post("/v1/chat/completions", json=valid_body(**extra), headers=auth())
    assert r.status_code == 422


def test_mensagem_com_conteudo_nao_texto_422(client):
    body = valid_body()
    body["messages"] = [{"role": "user", "content": [{"type": "image_url", "image_url": {"url": "http://x"}}]}]
    assert client.post("/v1/chat/completions", json=body, headers=auth()).status_code == 422


def test_papel_invalido_ou_campo_extra_na_mensagem_422(client):
    for message in ({"role": "tool", "content": "x"}, {"role": "user", "content": "x", "name": "y"}):
        body = valid_body()
        body["messages"] = [message]
        assert client.post("/v1/chat/completions", json=body, headers=auth()).status_code == 422


def test_json_invalido_400(client):
    r = client.post("/v1/chat/completions", content=b"{nao e json", headers={**auth(), "Content-Type": "application/json"})
    assert r.status_code == 400


def test_corpo_grande_demais_413(tmp_path):
    with make_client(tmp_path, max_body=4096) as c:
        r = c.post("/v1/chat/completions", json=valid_body(extra="x" * 5000), headers=auth())
        assert r.status_code == 413


def test_max_tokens_e_limitado_e_preenchido(tmp_path):
    with make_client(tmp_path, max_tokens=500) as c:
        visto = c.post("/v1/chat/completions", json=valid_body(max_tokens=99999), headers=auth()).json()["visto"]
        assert visto["max_tokens"] == 500
        visto = c.post("/v1/chat/completions", json=valid_body(), headers=auth()).json()["visto"]
        assert visto["max_tokens"] == 500
        visto = c.post("/v1/chat/completions", json=valid_body(max_tokens=100), headers=auth()).json()["visto"]
        assert visto["max_tokens"] == 100


def test_json_object_e_repassado(client):
    visto = client.post(
        "/v1/chat/completions", json=valid_body(response_format={"type": "json_object"}, temperature=0.8), headers=auth()
    ).json()["visto"]
    assert visto["response_format"] == {"type": "json_object"} and visto["temperature"] == 0.8


# ---------------- falhas do Ollama e auditoria ----------------

def test_ollama_fora_vira_502_sem_vazar_detalhes(tmp_path):
    def boom(request):
        raise httpx.ConnectError("conexão recusada em 127.0.0.1:11434")

    with make_client(tmp_path, handler=boom) as c:
        r = c.post("/v1/chat/completions", json=valid_body(), headers=auth())
        assert r.status_code == 502 and "127.0.0.1" not in r.text


def test_erro_do_ollama_vira_502_generico(tmp_path):
    with make_client(tmp_path, handler=lambda req: httpx.Response(500, text="segredo interno")) as c:
        r = c.post("/v1/chat/completions", json=valid_body(), headers=auth())
        assert r.status_code == 502 and "segredo" not in r.text


def test_auditoria_nao_guarda_texto_nem_token(client, tmp_path):
    client.post("/v1/chat/completions", json=valid_body(messages=[{"role": "user", "content": "SEGREDO-DO-PROMPT"}]),
                headers=auth())
    client.post("/v1/chat/completions", json=valid_body(), headers=auth("ftz_errado"))
    audit = (tmp_path / "audit.log").read_text()
    assert "SEGREDO-DO-PROMPT" not in audit and TOKEN not in audit and "ftz_errado" not in audit
    assert "gateway_ok" in audit and "gateway_negado" in audit


def test_streaming_e_repassado(tmp_path):
    async def pedacos():
        yield b'data: {"choices":[{"delta":{"content":"ol"}}]}\n\n'
        yield b"data: [DONE]\n\n"

    def sse(request):
        return httpx.Response(200, headers={"content-type": "text/event-stream"}, content=pedacos())

    with make_client(tmp_path, handler=sse) as c:
        r = c.post("/v1/chat/completions", json=valid_body(stream=True), headers=auth())
        assert r.status_code == 200 and b"[DONE]" in r.content
        # a fila foi liberada: uma segunda pergunta passa
        assert c.post("/v1/chat/completions", json=valid_body(stream=True), headers=auth()).status_code == 200


def test_streaming_com_ollama_fora_libera_a_fila(tmp_path):
    def boom(request):
        raise httpx.ConnectError("fora")

    with make_client(tmp_path, handler=boom, queue_wait=1, queue_max=1) as c:
        for _ in range(3):  # se vazasse a fila, a 2ª já daria 503
            assert c.post("/v1/chat/completions", json=valid_body(stream=True), headers=auth()).status_code == 502


# ---------------- fila ----------------

def test_fila_cheia_recusa_e_libera():
    async def run():
        cfg = gateway.GatewayConfig(tokens={}, queue_max=1, queue_wait=0.2)
        fila = gateway.Fila(cfg)
        assert await fila.acquire() is True      # primeiro entra
        waiter = asyncio.ensure_future(fila.acquire())  # segundo espera
        await asyncio.sleep(0.05)
        assert await fila.acquire() is False     # terceiro: fila cheia
        assert await waiter is False             # o que esperava estoura o prazo
        fila.release()
        assert await fila.acquire() is True      # liberou, volta a funcionar

    asyncio.run(run())


# ---------------- configuração e tokens ----------------

@pytest.mark.parametrize("host", ["0.0.0.0", "::", "8.8.8.8", "147.15.16.144", "localhost", "224.0.0.1"])
def test_bind_publico_ou_invalido_e_recusado(host):
    with pytest.raises(server.ConfigError):
        gateway.check_bind(host)


@pytest.mark.parametrize("host", ["10.8.0.1", "127.0.0.1", "192.168.1.5"])
def test_bind_da_vpn_e_aceito(host):
    assert gateway.check_bind(host) == host


def test_tokens_formato_invalido():
    with pytest.raises(server.ConfigError):
        gateway.parse_tokens("reels:abc")
    assert gateway.parse_tokens("") == {}


def test_gen_e_revoke_token(tmp_path, capsys):
    env = tmp_path / ".env"
    env.write_text("FORTALEZA_GATEWAY_TOKENS=\n")
    env.chmod(0o600)
    assert gateway.cmd_gen_token(env, "reels") == 0
    saida = capsys.readouterr().out
    token = next(line for line in saida.splitlines() if line.startswith("ftz_"))
    texto = env.read_text()
    assert token not in texto and gateway.hash_token(token) in texto  # só o hash vai para o .env
    assert oct(env.stat().st_mode & 0o777) == "0o600"
    assert gateway.cmd_gen_token(env, "reels") == 1      # nome repetido
    assert gateway.cmd_gen_token(env, "Nome Ruim!") == 2
    assert gateway.cmd_revoke_token(env, "reels") == 0
    assert gateway.parse_tokens(server.read_env_file(env)["FORTALEZA_GATEWAY_TOKENS"]) == {}
    assert gateway.cmd_revoke_token(env, "reels") == 1


def test_load_config_exige_token_e_ollama_local(tmp_path):
    env = tmp_path / ".env"
    env.write_text("FORTALEZA_GATEWAY_BIND=10.8.0.1\n")
    with pytest.raises(server.ConfigError):
        gateway.load_gateway_config(env)
    env.write_text(f"FORTALEZA_GATEWAY_TOKENS=reels:{gateway.hash_token('x')}\nFORTALEZA_OLLAMA_URL=http://10.0.0.9:11434\n")
    with pytest.raises(server.ConfigError):
        gateway.load_gateway_config(env)
    env.write_text(f"FORTALEZA_GATEWAY_TOKENS=reels:{gateway.hash_token('x')}\n")
    cfg = gateway.load_gateway_config(env)
    assert cfg.bind == "10.8.0.1" and cfg.port == 11435 and "reels" in cfg.tokens
