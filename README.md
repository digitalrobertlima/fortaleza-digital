# Fortaleza Digital

Portal web privado para conversar com a sua IA local (Ollama) e, se você quiser, mandar o
Hermes Agent trabalhar na VPS. Tudo escuta só em `127.0.0.1`; o acesso de fora chega pelo
Tor (com chave por aparelho) ou por túnel SSH dentro de uma VPN.

```
 Seu aparelho                        VPS (nada exposto além do SSH)
 ─────────────                       ───────────────────────────────────────────
 Tor Browser ──(rede Tor)──▶ tor ──▶ 127.0.0.1:8080  Portal (server.py)
   + chave do onion                        │  PIN (hash scrypt, bloqueio)
                                           ├──▶ Ollama 127.0.0.1:11434  (Chat rápido)
                                           └──▶ hermes chat              (Agente, desligado
                                                                          por padrão, sem sudo)
 GitHub ──(merge aprovado e assinado)──▶ scripts/verificar_e_atualizar.sh ──▶ Hermes executa planos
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

5. **Abra no Tor Browser** o endereço que o setup mostrou (`http://....onion`).
   No computador, o Tor Browser pede a chave privada na primeira visita. No Android, se o
   Tor Browser não pedir, cadastre a chave no Orbot (autenticação de cliente de serviço onion v3).
   Depois, digite o PIN.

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

## Arquivos

| Arquivo | O que é |
|---|---|
| `server.py` | Backend FastAPI (portal, PIN, Ollama, Hermes, auditoria) |
| `index.html` | Interface (HTML/CSS/JS num arquivo só, sem nada externo) |
| `setup_fortaleza.sh` | Instalação idempotente (portal, Tor, âncora de confiança, VPN opcional) |
| `.env.example` | Modelo de configuração (o `.env` real nunca vai para o Git) |
| `scripts/` | Verificação de assinaturas, checagem de planos, chaves do Tor, VPN |
| `planos/`, `relatorios/` | Protocolo Claude ↔ Hermes |
| `docs/` | Princípios, decisões, jornada |
| `tests/` | Testes automáticos |

## Licença

MIT. Veja [`LICENSE`](LICENSE).
