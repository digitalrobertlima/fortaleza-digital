---
id: 2026-12-19-instalar-portal
risco: medio
quem_executa: os dois
---

# Instalar o portal web da Fortaleza (primeira vez)

## Objetivo
Instalar o portal em `127.0.0.1:8080` como serviço do sistema, publicar um endereço
`.onion` (Tor v3) apontando para ele e instalar a âncora de confiança que permite ao Hermes
verificar os próximos commits. O modo Agente do portal continua **desligado**.

## Antes de começar
- O Robert aprovou o merge deste plano pelo GitHub.
- O Ollama está no ar: `systemctl is-active ollama` responde `active`.
- O SSH está funcionando (você está lendo isto por ele ou pelo Telegram).

## Comandos

### 1. Hermes: baixar o repositório (primeira vez)
```bash
cd ~
test -d fortaleza-digital || git clone https://github.com/digitalrobertlima/fortaleza-digital.git
cd ~/fortaleza-digital
git log -1 --format='%H %s'
```
Mande ao Robert o hash que apareceu. **Pare** até ele confirmar que é o mesmo hash do
merge que ele aprovou no GitHub. Essa conferência manual vale só na primeira vez: depois,
o `scripts/verificar_e_atualizar.sh` faz isso sozinho.

### 2. Hermes: simular a instalação
```bash
cd ~/fortaleza-digital
./setup_fortaleza.sh --simular
```
Mande ao Robert a lista de passos que apareceu. **Pare** até ele responder "pode instalar".

### 3. Hermes: instalar
```bash
cd ~/fortaleza-digital
./setup_fortaleza.sh
scripts/verificar_e_atualizar.sh --verificar-tudo
```

### 4. Robert (pelo SSH no Termux, não pelo Hermes): definir o PIN
```bash
cd ~/fortaleza-digital
.venv/bin/python server.py set-pin
sudo systemctl restart fortaleza-portal
```

### 5. Robert: autorizar o celular no .onion
No Termux (no celular, não na VPS):
```bash
pkg install -y python curl
curl -fsSLO https://raw.githubusercontent.com/digitalrobertlima/fortaleza-digital/main/scripts/gerar_chave_onion.py
python3 gerar_chave_onion.py
```
Guarde a chave PRIVADA no gerenciador de senhas. Mande só a linha PÚBLICA ao Hermes, que roda:
```bash
cd ~/fortaleza-digital
scripts/onion_adicionar_cliente.sh celular 'descriptor:x25519:COLE_A_CHAVE_PUBLICA'
```

## Como verificar
```bash
systemctl is-active fortaleza-portal          # esperado: active
curl -s --noproxy '*' http://127.0.0.1:8080/health   # esperado: {"ok":true}
ss -ltn 'sport = :8080'                       # esperado: só 127.0.0.1:8080
cd ~/fortaleza-digital && .venv/bin/python server.py check
```

## Como desfazer
```bash
sudo systemctl disable --now fortaleza-portal
sudo rm -f /etc/systemd/system/fortaleza-portal.service
sudo systemctl daemon-reload
# Tor: apague o bloco entre as marcas "fortaleza-digital" no /etc/tor/torrc
# (há um backup em /etc/tor/torrc.bak-fortaleza-*) e rode: sudo systemctl restart tor
```
