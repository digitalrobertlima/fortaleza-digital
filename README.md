# Fortaleza Digital

Portal web privado para conversar com a sua IA local (Ollama) e, se você quiser, mandar o
Hermes Agent trabalhar na VPS. O portal escuta só em `127.0.0.1`; o acesso de fora chega pelo
Tor (com chave por aparelho) ou por túnel SSH. Os modelos também ficam disponíveis como API para
os seus apps, mas só pela VPN (WireGuard), com um token por app (veja "Portão de API").

```
 Seu aparelho                        VPS (nada exposto além do SSH)
 ─────────────                       ───────────────────────────────────────────
 Tor Browser ──(rede Tor)──▶ tor ──▶ 127.0.0.1:8080  Portal (server.py)
   + chave do onion                        │  PIN (hash scrypt, bloqueio)
                                           ├──▶ Ollama 127.0.0.1:11434  (Chat rápido)
                                           └──▶ hermes chat              (Agente, desligado
                                                                          por padrão, sem sudo)
 GitHub ──(merge aprovado e assinado)──▶ scripts/verificar_e_atualizar.sh ──▶ Hermes executa planos

 Actions/apps ──WireGuard UDP 443──▶ 10.8.0.1:11435 Portão de API (gateway.py, token por app)
                                            └──▶ Ollama 127.0.0.1:11434
```

Leia antes: [`docs/PRINCIPIOS.md`](docs/PRINCIPIOS.md) (por que é assim),
[`AGENTS.md`](AGENTS.md) (regras para os agentes) e [`docs/JORNADA.md`](docs/JORNADA.md) (como chegamos aqui).

## Instalação passo a passo

O roteiro completo, com quem faz o quê, está em
[`planos/2026-12-19-instalar-portal.md`](planos/2026-12-19-instalar-portal.md). Resumo:

1. **Na VPS, baixe o repositório e confira o commit** (só na primeira vez):
   ```bash
   cd ~ && git clone https://github.com/digitalrobertlima/fortaleza-digital.git
   cd ~/fortaleza-digital && git log -1 --format='%H %s'
   ```
   O hash tem que ser o mesmo do último merge que você aprovou no GitHub.

2. **Simule e depois instale:**
   ```bash
   ./setup_fortaleza.sh --simular   # mostra tudo o que vai fazer, sem mudar nada
   ./setup_fortaleza.sh             # instala o portal + Tor
   ```

3. **Defina o PIN você mesmo, pelo SSH** (nunca pelo Telegram):
   ```bash
   .venv/bin/python server.py set-pin
   sudo systemctl restart fortaleza-portal
   ```

4. **Gere a chave do Tor no seu aparelho** (Termux ou PC, não na VPS):
   ```bash
   curl -fsSLO https://raw.githubusercontent.com/digitalrobertlima/fortaleza-digital/main/scripts/gerar_chave_onion.py
   python3 gerar_chave_onion.py
   ```
   Guarde a chave **privada** no gerenciador de senhas. Na VPS, autorize a **pública**:
   ```bash
   scripts/onion_adicionar_cliente.sh celular 'descriptor:x25519:CHAVE_PUBLICA'
   ```

5. **Abra no Tor Browser do computador** o endereço que o setup mostrou (`http://....onion`).
   Ele pede a chave privada na primeira visita; depois, digite o PIN.
   **No celular Android, o Tor Browser não tem a tela da chave** (limitação conhecida do Tor
   Project, issue 31672): o onion não abre. Use o túnel SSH:
   ```bash
   autossh -M 0 -N -o ServerAliveInterval=30 -o ServerAliveCountMax=3 -o ExitOnForwardFailure=yes \
     -L 8080:127.0.0.1:8080 -i ~/.ssh/SUA_CHAVE.key ubuntu@IP_DA_VPS
   ```
   (no Termux: `pkg install autossh`) e abra `http://127.0.0.1:8080` no Chrome do celular.

## Uso do dia a dia

| Quero... | Comando (na VPS, dentro de `~/fortaleza-digital`) |
|---|---|
| Atualizar com segurança | `scripts/verificar_e_atualizar.sh` |
| Ver se está tudo certo | `.venv/bin/python server.py check` |
| Ver os registros | `sudo journalctl -u fortaleza-portal -n 50` |
| Trocar o PIN | `.venv/bin/python server.py set-pin && sudo systemctl restart fortaleza-portal` |
| Tirar o portal do ar agora | `sudo systemctl stop fortaleza-portal` |
| Revogar um aparelho do Tor | `sudo rm /var/lib/tor/fortaleza/authorized_clients/NOME.auth && sudo systemctl restart tor` |
| Rodar os testes | `.venv/bin/pip install -r requirements-dev.txt && .venv/bin/python -m pytest -q && bash tests/test_scripts.sh` |

## Modo Agente (desligado por padrão)

Ligado, quem tiver o PIN pode mandar o Hermes executar comandos na VPS. Por isso:
- só ligue depois que a autorização de cliente do Tor estiver ativa;
- pela web o Hermes **não consegue usar sudo** (o serviço roda com `NoNewPrivileges`);
- o texto vai ao Hermes como um argumento só, sem passar por shell.

Para ligar: `FORTALEZA_AGENT_ENABLED=1` no `.env` e `sudo systemctl restart fortaleza-portal`.

## VPN WireGuard (opcional, preparada mas desligada)

```bash
./setup_fortaleza.sh --wireguard                 # instala e gera a chave do servidor
scripts/wg_adicionar_peer.sh celular CHAVE_PUB 2 # o aparelho vira 10.8.0.2
```
Para ligar, nesta ordem: (1) libere UDP 443 na Security List da VCN no console da Oracle;
(2) `sudo ufw allow 443/udp comment 'WireGuard'`; (3) `sudo systemctl enable --now wg-quick@wg0`.
A imagem Ubuntu da Oracle costuma trazer regras próprias de iptables; confira se elas não
bloqueiam a porta. O portal continua só em `127.0.0.1`. Pela VPN, use túnel SSH:
`ssh -L 8080:127.0.0.1:8080 ubuntu@10.8.0.1` e abra `http://127.0.0.1:8080`.

## Portão de API dos modelos (só pela VPN)

`gateway.py` expõe `GET /v1/models` e `POST /v1/chat/completions` (formato OpenAI) para os apps do Robert.
Plano completo, com quem faz o quê: [`planos/2026-12-20-portao-de-api.md`](planos/2026-12-20-portao-de-api.md).

- Escuta **só** no IP da VPN (`10.8.0.1:11435`). `0.0.0.0` e endereços públicos são recusados no código.
- **Um token por app** (`python gateway.py gen-token NOME`; só o hash SHA-256 fica no `.env`). Revogar: `revoke-token`.
- Só duas rotas, só os modelos de `FORTALEZA_MODELS`, sem `tools`, `keep_alive` nem `options`;
  corpo e saída limitados; uma pergunta por vez, as outras esperam ou recebem 503.
- Requisições de navegador (com `Origin`) são recusadas. A auditoria guarda app, modelo e tempo, nunca o texto.

Exemplo, de um aparelho dentro da VPN:
```bash
curl http://10.8.0.1:11435/v1/chat/completions -H "Authorization: Bearer $TOKEN" \
  -H 'Content-Type: application/json' \
  -d '{"model":"fortaleza-agil:latest","messages":[{"role":"user","content":"Oi"}]}'
```
Teste de velocidade e de formato com o prompt real do roteirista: `scripts/teste_fumaca_llm.py`.

## Arquivos

| Arquivo | O que é |
|---|---|
| `server.py` | Backend FastAPI (portal, PIN, Ollama, Hermes, auditoria) |
| `gateway.py` | Portão de API dos modelos, só na VPN, token por app |
| `index.html` | Interface (HTML/CSS/JS num arquivo só, sem nada externo) |
| `setup_fortaleza.sh` | Instalação idempotente (portal, Tor, âncora de confiança, VPN opcional) |
| `.env.example` | Modelo de configuração (o `.env` real nunca vai para o Git) |
| `scripts/` | Verificação de assinaturas, checagem de planos, chaves (Tor e WireGuard), VPN, teste de fumaça do modelo |
| `planos/`, `relatorios/` | Protocolo Claude ↔ Hermes |
| `docs/` | Princípios, decisões, jornada |
| `tests/` | Testes automáticos |

## Licença

MIT. Veja [`LICENSE`](LICENSE).
