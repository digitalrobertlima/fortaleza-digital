---
id: 2026-12-20-portao-de-api
risco: alto
quem_executa: o Robert (o Hermes só faz as partes marcadas)
---

# Ligar o portão de API dos modelos pela VPN (WireGuard)

## Objetivo
Deixar o `fortaleza-e2b` (e os outros modelos) disponíveis como uma API para os apps do
Robert, inclusive o roteirista do Reels Studio no GitHub Actions, **sem expor o Ollama**:

```
GitHub Actions ──WireGuard (UDP 443)──▶ 10.8.0.1:11435  portão (gateway.py, token por app)
Celular/PC     ──WireGuard──────────────▶                   │
                                                             └──▶ Ollama 127.0.0.1:11434
```

Risco **alto** porque abre uma porta no firewall e na Oracle. Pelo `AGENTS.md`, o Hermes
**não** abre porta, **não** liga a VPN e **não** gera chaves. Esses passos são do Robert.

## Antes de começar
- O PR do portão foi aprovado por você no GitHub ("Create a merge commit" ou "Squash and merge").
- O portal já funciona (`sudo systemctl status fortaleza-portal`).
- O SSH continua funcionando. **Este plano nunca mexe na porta 22.**

## Passos

### 1. Hermes: atualizar e preparar (risco baixo)
```bash
cd ~/fortaleza-digital && scripts/verificar_e_atualizar.sh
.venv/bin/pip install -q -r requirements.txt
./setup_fortaleza.sh --simular --wireguard --sem-tor
./setup_fortaleza.sh --wireguard --sem-tor
```
Isso cria a chave do servidor VPN (só root lê), o `wg0.conf` sem peers e o serviço
`fortaleza-gateway` (habilitado, ainda sem token, então não sobe). **Não liga nada.**
Anote a "Chave pública do servidor" que o setup mostra (ela não é segredo).

### 2. Robert: liberar a porta UDP 443 na Oracle
1. Console da Oracle → Networking → Virtual Cloud Networks → sua VCN → Security Lists → a lista padrão.
2. **Add Ingress Rules**: Source CIDR `0.0.0.0/0`, IP Protocol **UDP**, Destination Port Range **443**.
   (O GitHub Actions usa IPs que mudam, por isso a origem é aberta. O WireGuard não responde
   a quem não tem a chave, então a porta parece fechada para scanners.)
3. Salve. Não mexa em nenhuma regra da porta 22.

### 3. Robert: firewall da VPS e ligar a VPN
```bash
sudo ufw allow 443/udp comment 'WireGuard'
sudo ufw allow in on wg0 to any port 11435 proto tcp comment 'Fortaleza gateway (so VPN)'
sudo systemctl enable --now wg-quick@wg0
sudo wg show wg0
```
A imagem Ubuntu da Oracle pode ter regras próprias de iptables. Se a VPN não conectar mais
adiante, confira: `sudo iptables -L INPUT -n --line-numbers | head -20`.

### 4. Robert: chaves (no celular, no Termux, **nunca na VPS**)
```bash
curl -fsSLO https://raw.githubusercontent.com/digitalrobertlima/fortaleza-digital/main/scripts/gerar_chave_onion.py
python3 gerar_chave_onion.py --teste
python3 gerar_chave_onion.py --wireguard   # rode UMA vez para o GitHub Actions
```
- Copie a chave **privada** direto para o cofre (ou para o segredo do GitHub, passo 6). Depois: `clear`.
- A **pública** vai para a VPS (passo 5). Para outro aparelho (celular, PC), rode de novo no aparelho dele.

### 5. Robert: autorizar o peer do Actions na VPS
```bash
cd ~/fortaleza-digital
scripts/wg_adicionar_peer.sh actions 'CHAVE_PUBLICA_DO_PASSO_4' 10
```
O Actions vira `10.8.0.10`. (Numeração sugerida: celular 2, PC 3, actions 10.)

### 6. Robert: token do portão
```bash
.venv/bin/python gateway.py gen-token reels
clear
sudo systemctl restart fortaleza-gateway
.venv/bin/python gateway.py check
curl -s http://10.8.0.1:11435/health
```
O token aparece **uma vez**: copie para o cofre. Um token por app; para tirar um app:
`.venv/bin/python gateway.py revoke-token NOME` e reinicie o serviço.

### 7. Robert: segredos e variáveis no GitHub (repositório `reels-studio`)
Settings → Secrets and variables → Actions.

| Tipo | Nome | Valor |
|---|---|---|
| Secret | `WG_PRIVATE_KEY` | a chave privada do passo 4 |
| Secret | `LLM_API_KEY` | o token do passo 6 |
| Variable | `WG_SERVER_PUBLIC_KEY` | a chave pública do servidor (passo 1) |
| Variable | `WG_ENDPOINT` | `IP_PUBLICO_DA_VPS:443` |
| Variable | `WG_ADDRESS` | `10.8.0.10/32` |
| Secret | `LLM_BASE_URL` | `http://10.8.0.1:11435/v1` |
| Secret | `LLM_MODEL` | `fortaleza-e2b:latest` |

Opcional: `AI_ORDER` = `propria,gemini` (usa a VPS primeiro e cai para o Gemini se ela estiver fora).

### 8. Teste de fumaça do modelo (Hermes pode fazer; leva vários minutos)
```bash
git clone https://github.com/digitalrobertlima/reels-studio ~/reels-studio
python3 scripts/teste_fumaca_llm.py --curto
python3 scripts/teste_fumaca_llm.py --modelo fortaleza-e2b:latest --system ~/reels-studio/docs/prompt-shorts.md
```
Mande o resultado ao Robert: tempo, tokens por segundo, se o JSON veio e quantas cenas.

## Como verificar
- `sudo wg show wg0` mostra o peer `actions` com "latest handshake" depois de uma execução do workflow.
- `sudo ss -ltnH 'sport = :11435'` mostra **só** `10.8.0.1:11435`.
- `curl -s -m 3 http://IP_PUBLICO_DA_VPS:11435/health` **falha** (de fora, a porta não existe).
- `tail -n 5 ~/fortaleza-digital/logs/audit.log` mostra `gateway_ok` com o app `reels`, sem texto nem token.

## Como desfazer
```bash
sudo systemctl disable --now fortaleza-gateway wg-quick@wg0
sudo ufw delete allow 443/udp
sudo ufw delete allow in on wg0 to any port 11435 proto tcp
```
E remova a regra UDP 443 no console da Oracle. A porta 22 não é tocada em nenhum passo.
