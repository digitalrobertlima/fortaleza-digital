#!/usr/bin/env bash
# setup_fortaleza.sh — instala ou atualiza o Portal da Fortaleza Digital na VPS.
# Pode rodar quantas vezes quiser: o que já está certo fica como está.
#
# Uso:
#   ./setup_fortaleza.sh               portal + serviço onion (Tor v3)
#   ./setup_fortaleza.sh --sem-tor     só o portal
#   ./setup_fortaleza.sh --wireguard   também prepara a VPN e o portão de API dos modelos
#                                      (não liga a VPN nem abre porta)
#   ./setup_fortaleza.sh --simular     mostra o que faria, sem mudar nada
#
# Regras que este script segue (ver AGENTS.md):
#   - nunca mexe na porta 22: só garante que ela continua liberada;
#   - nunca roda "ufw enable", "ufw disable" ou "ufw reset";
#   - o portal escuta só em 127.0.0.1; o portão de API só no IP da VPN (10.8.0.1);
#   - não cria nem imprime segredos (o PIN você define com "server.py set-pin").
set -Eeuo pipefail

REPO_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SERVICO="fortaleza-portal"
UNIT="/etc/systemd/system/${SERVICO}.service"
GW_SERVICO="fortaleza-gateway"
GW_UNIT="/etc/systemd/system/${GW_SERVICO}.service"
HS_DIR="/var/lib/tor/fortaleza"
TORRC="/etc/tor/torrc"
MARCA_INICIO="# >>> fortaleza-digital (gerenciado pelo setup_fortaleza.sh) >>>"
MARCA_FIM="# <<< fortaleza-digital <<<"
# Chave com que o GitHub assina merges feitos pela interface (rotacionada em 16/01/2024).
GITHUB_FP="968479A1AFF927E37D1A566BB5690EEEBB952194"
CONFIAVEIS="$HOME/.config/fortaleza/assinaturas_confiaveis"

com_tor=1
com_wg=0
simular=0
for arg in "$@"; do
  case "$arg" in
    --sem-tor) com_tor=0 ;;
    --wireguard) com_wg=1 ;;
    --simular) simular=1 ;;
    -h|--ajuda|--help) sed -n '2,16p' "$0"; exit 0 ;;
    *) echo "Opção desconhecida: $arg (veja --ajuda)" >&2; exit 2 ;;
  esac
done

passo() { printf '\n==> %s\n' "$*"; }
info() { printf '    %s\n' "$*"; }
aviso() { printf '    ! %s\n' "$*" >&2; }
falha() { printf '\nERRO: %s\n' "$*" >&2; exit 1; }
run() {
  printf '    + %s\n' "$*"
  if (( simular == 0 )); then "$@"; fi
}
trap 'falha "o comando da linha $LINENO falhou. Corrija e rode o script de novo (ele é idempotente)."' ERR

temporarios=()
limpar() { if (( ${#temporarios[@]} )); then rm -f "${temporarios[@]}"; fi; }
trap limpar EXIT
novo_temp() { local t; t="$(mktemp)"; temporarios+=("$t"); printf '%s' "$t"; }

# ---------------------------------------------------------------------------
passo "Conferindo o ambiente"
(( EUID != 0 )) || falha "Rode como seu usuário normal (ex.: ubuntu), não como root. O script pede sudo quando precisa."
[[ "$REPO_DIR" != *[[:space:]]* ]] || falha "O caminho do repositório não pode ter espaços: $REPO_DIR"
if [[ -r /etc/os-release ]]; then
  # shellcheck source=/dev/null
  distro="$(. /etc/os-release && printf '%s %s' "${ID:-?}" "${VERSION_ID:-?}")"
  [[ "$distro" == ubuntu* ]] || aviso "Sistema não é Ubuntu ($distro). Sigo, mas o script foi pensado para Ubuntu."
  info "Sistema: $distro ($(uname -m))"
fi
command -v python3 >/dev/null || falha "python3 não encontrado."
python3 -c 'import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)' \
  || falha "Preciso de Python 3.10 ou mais novo (tenho $(python3 -V 2>&1))."
info "Python: $(python3 -V 2>&1)"
sudo -v || falha "Preciso de sudo para instalar pacotes e o serviço."

porta=8080
if [[ -f "$REPO_DIR/.env" ]]; then
  valor="$(grep -E '^FORTALEZA_PORT=[0-9]+$' "$REPO_DIR/.env" | tail -n1 | cut -d= -f2 || true)"
  [[ -n "$valor" ]] && porta="$valor"
fi

# ---------------------------------------------------------------------------
passo "Garantindo o SSH (porta 22) liberado"
if command -v ufw >/dev/null && grep -q '^Status: active' < <(sudo ufw status 2>/dev/null); then
  run sudo ufw allow 22/tcp comment 'SSH - nunca remover'
else
  info "ufw inativo ou ausente: não mexo no firewall."
fi

# ---------------------------------------------------------------------------
passo "Pacotes do sistema"
precisa=(python3-venv git curl gnupg)
if (( com_tor )); then precisa+=(tor); fi
if (( com_wg )); then precisa+=(wireguard); fi
faltando=()
for pacote in "${precisa[@]}"; do
  dpkg -s "$pacote" >/dev/null 2>&1 || faltando+=("$pacote")
done
if (( ${#faltando[@]} )); then
  run sudo apt-get update -qq
  run sudo DEBIAN_FRONTEND=noninteractive apt-get install -y -qq "${faltando[@]}"
else
  info "Tudo já instalado: ${precisa[*]}"
fi

# ---------------------------------------------------------------------------
passo "Ambiente Python (.venv)"
if [[ ! -x "$REPO_DIR/.venv/bin/python" ]]; then
  run python3 -m venv "$REPO_DIR/.venv"
fi
run "$REPO_DIR/.venv/bin/pip" install --quiet --upgrade pip
run "$REPO_DIR/.venv/bin/pip" install --quiet -r "$REPO_DIR/requirements.txt"

# ---------------------------------------------------------------------------
passo "Configuração (.env) e pasta de logs"
if [[ -f "$REPO_DIR/.env" ]]; then
  run chmod 600 "$REPO_DIR/.env"
  info ".env já existe: mantido."
else
  run install -m 600 "$REPO_DIR/.env.example" "$REPO_DIR/.env"
fi
run install -d -m 700 "$REPO_DIR/logs"

# ---------------------------------------------------------------------------
passo "Âncora de confiança dos commits (chave do GitHub)"
if ! gpg --batch --with-colons --fingerprint "$GITHUB_FP" >/dev/null 2>&1; then
  chave_tmp="$(novo_temp)"
  run curl -fsSL --proto '=https' --tlsv1.2 -o "$chave_tmp" https://github.com/web-flow.gpg
  run gpg --batch --quiet --import "$chave_tmp"
fi
if (( simular == 0 )); then
  grep -q "^fpr:::::::::${GITHUB_FP}:" < <(gpg --batch --with-colons --fingerprint "$GITHUB_FP" 2>/dev/null) \
    || falha "A chave do GitHub não tem a impressão digital esperada ($GITHUB_FP). Não confio. Avise o Robert."
  info "Chave do GitHub conferida: $GITHUB_FP"
fi
if [[ ! -s "$CONFIAVEIS" ]]; then
  run install -d -m 700 "$(dirname "$CONFIAVEIS")"
  if (( simular == 0 )); then
    umask 077
    {
      echo "# Impressões digitais aceitas pelo scripts/verificar_e_atualizar.sh (uma por linha)."
      echo "# Este arquivo fica FORA do repositório de propósito. Edite só à mão."
      echo "$GITHUB_FP  GitHub web-flow (merges aprovados pela interface do GitHub)"
    } > "$CONFIAVEIS"
    umask 022
  fi
  info "Lista de confiança criada em $CONFIAVEIS"
else
  info "Lista de confiança já existe: mantida ($CONFIAVEIS)"
fi

# ---------------------------------------------------------------------------
passo "Serviço systemd ($SERVICO)"
usuario="$(id -un)"
grupo="$(id -gn)"
unit_tmp="$(novo_temp)"
cat > "$unit_tmp" <<EOF
# Gerado pelo setup_fortaleza.sh. Não edite à mão: rode o setup de novo.
[Unit]
Description=Fortaleza Digital - portal web (somente 127.0.0.1)
After=network-online.target ollama.service
Wants=network-online.target

[Service]
Type=simple
User=${usuario}
Group=${grupo}
WorkingDirectory=${REPO_DIR}
ExecStart=${REPO_DIR}/.venv/bin/python ${REPO_DIR}/server.py
Restart=on-failure
RestartSec=5
UMask=0077
Environment=PYTHONUNBUFFERED=1
# Endurecimento. NoNewPrivileges também vale para o Hermes chamado pelo portal:
# pela web ele NUNCA vira root (sudo não funciona). O Hermes do Telegram não é afetado.
NoNewPrivileges=yes
PrivateTmp=yes
ProtectKernelTunables=yes
ProtectKernelModules=yes
ProtectKernelLogs=yes
ProtectControlGroups=yes
ProtectClock=yes
ProtectHostname=yes
RestrictSUIDSGID=yes
RestrictRealtime=yes
LockPersonality=yes
RestrictAddressFamilies=AF_UNIX AF_INET AF_INET6
SystemCallArchitectures=native

[Install]
WantedBy=multi-user.target
EOF
if sudo test -f "$UNIT" && sudo cmp -s "$unit_tmp" "$UNIT"; then
  info "Unidade já está atualizada."
else
  run sudo install -m 644 -o root -g root "$unit_tmp" "$UNIT"
  run sudo systemctl daemon-reload
fi
run sudo systemctl enable --quiet "$SERVICO"

# ---------------------------------------------------------------------------
onion=""
if (( com_tor )); then
  passo "Serviço onion (Tor v3) apontando para 127.0.0.1:${porta}"
  if sudo grep -qF "$MARCA_INICIO" "$TORRC" 2>/dev/null; then
    info "Bloco da Fortaleza já está no $TORRC."
  elif (( simular )) && ! sudo test -f "$TORRC"; then
    info "(simulação) $TORRC ainda não existe; seria criado pelo pacote tor e receberia o bloco da Fortaleza."
  else
    backup="${TORRC}.bak-fortaleza-$(date +%Y%m%d%H%M%S)"
    run sudo cp -p "$TORRC" "$backup"
    torrc_tmp="$(novo_temp)"
    # Lê como root, grava no temporário do usuário (intencional).
    # shellcheck disable=SC2024
    sudo cat "$TORRC" > "$torrc_tmp"
    printf '\n%s\nHiddenServiceDir %s/\nHiddenServicePort 80 127.0.0.1:%s\n%s\n' \
      "$MARCA_INICIO" "$HS_DIR" "$porta" "$MARCA_FIM" >> "$torrc_tmp"
    run sudo install -m 644 -o root -g root "$torrc_tmp" "$TORRC"
    if (( simular == 0 )) && ! sudo -u debian-tor tor --verify-config -f "$TORRC" >/dev/null 2>&1; then
      sudo cp -p "$backup" "$TORRC"
      falha "O Tor recusou a configuração. Restaurei o torrc anterior ($backup)."
    fi
  fi
  run sudo systemctl enable --quiet tor
  run sudo systemctl restart tor
  if (( simular == 0 )); then
    for _ in $(seq 1 45); do
      sudo test -s "$HS_DIR/hostname" && break
      sleep 1
    done
    sudo test -s "$HS_DIR/hostname" \
      || falha "O Tor não criou $HS_DIR/hostname em 45 s. Veja: sudo journalctl -u tor@default -n 50"
    onion="$(sudo cat "$HS_DIR/hostname" | tr -d '[:space:]')"
    run "$REPO_DIR/.venv/bin/python" "$REPO_DIR/server.py" add-host "$onion"
    clientes="$(sudo find "$HS_DIR/authorized_clients" -name '*.auth' 2>/dev/null | wc -l)"
    if (( clientes == 0 )); then
      aviso "Nenhum aparelho autorizado no onion ainda. Até você autorizar um, quem souber"
      aviso "o endereço chega ao portão do PIN. Faça o passo 2 do final logo em seguida."
    else
      info "Aparelhos autorizados no onion: $clientes"
    fi
  fi
fi

# ---------------------------------------------------------------------------
if (( com_wg )); then
  passo "VPN WireGuard: só preparação (não liga a VPN nem abre porta)"
  if sudo test -f /etc/wireguard/wg0.conf; then
    info "/etc/wireguard/wg0.conf já existe: mantido."
  else
    run sudo install -d -m 700 -o root -g root /etc/wireguard
    # A chave privada nasce e fica só no root; o wg0.conf aponta para ela.
    run sudo sh -c 'umask 077; wg genkey > /etc/wireguard/server.key'
    run sudo sh -c 'wg pubkey < /etc/wireguard/server.key > /etc/wireguard/server.pub; chmod 644 /etc/wireguard/server.pub'
    wg_tmp="$(novo_temp)"
    cat > "$wg_tmp" <<'EOF'
# Fortaleza Digital: VPN só para alcançar o próprio servidor (não roteia internet).
[Interface]
Address = 10.8.0.1/24
ListenPort = 443
PostUp = wg set %i private-key /etc/wireguard/server.key

# Peers entram com: scripts/wg_adicionar_peer.sh NOME CHAVE_PUBLICA NUMERO
EOF
    run sudo install -m 600 -o root -g root "$wg_tmp" /etc/wireguard/wg0.conf
  fi
  if (( simular == 0 )); then
    info "Chave pública do servidor: $(sudo cat /etc/wireguard/server.pub)"
  fi

  # Portão de API dos modelos: escuta só no IP da VPN (10.8.0.1). Fica habilitado,
  # mas só sobe depois que o wg0 existir e houver pelo menos um token (gateway.py gen-token).
  gw_tmp="$(novo_temp)"
  cat > "$gw_tmp" <<EOF
[Unit]
Description=Fortaleza Digital - portão de API dos modelos (somente VPN)
After=network-online.target wg-quick@wg0.service ollama.service
Wants=network-online.target

[Service]
Type=simple
User=${usuario}
Group=${grupo}
WorkingDirectory=${REPO_DIR}
ExecStart=${REPO_DIR}/.venv/bin/python ${REPO_DIR}/gateway.py
# Erro de configuração (código 2) não fica em loop; falha ao ligar a porta (VPN ainda desligada) tenta de novo.
Restart=on-failure
RestartSec=15
RestartPreventExitStatus=2
StartLimitIntervalSec=0
UMask=0077
Environment=PYTHONUNBUFFERED=1
NoNewPrivileges=yes
PrivateTmp=yes
ProtectKernelTunables=yes
ProtectKernelModules=yes
ProtectKernelLogs=yes
ProtectControlGroups=yes
ProtectClock=yes
ProtectHostname=yes
RestrictSUIDSGID=yes
RestrictRealtime=yes
LockPersonality=yes
RestrictAddressFamilies=AF_UNIX AF_INET
SystemCallArchitectures=native

[Install]
WantedBy=multi-user.target
EOF
  if sudo test -f "$GW_UNIT" && sudo cmp -s "$gw_tmp" "$GW_UNIT"; then
    info "Unidade do portão já está atualizada."
  else
    run sudo install -m 644 -o root -g root "$gw_tmp" "$GW_UNIT"
    run sudo systemctl daemon-reload
  fi
  run sudo systemctl enable --quiet "$GW_SERVICO"

  info "Para LIGAR depois, nesta ordem (veja README, seção VPN e portão de API):"
  info "  1. Console da Oracle: libere UDP 443 na Security List da VCN."
  info "  2. sudo ufw allow 443/udp comment 'WireGuard'"
  info "  3. sudo ufw allow in on wg0 to any port 11435 proto tcp comment 'Fortaleza gateway (so VPN)'"
  info "  4. sudo systemctl enable --now wg-quick@wg0"
  info "  5. .venv/bin/python gateway.py gen-token NOME_DO_APP   (depois: sudo systemctl restart ${GW_SERVICO})"
fi

# ---------------------------------------------------------------------------
passo "Ligando o portal"
pin_ok=0
if grep -Eq '^FORTALEZA_WEB_PIN_HASH=scrypt:' "$REPO_DIR/.env" 2>/dev/null; then
  pin_ok=1
  run sudo systemctl restart "$SERVICO"
else
  aviso "PIN ainda não definido: o portal fica parado até você fazer o passo 1 do final."
fi

if (( pin_ok && simular == 0 )); then
  sleep 2
  if curl -fsS --noproxy '*' --max-time 5 "http://127.0.0.1:${porta}/health" >/dev/null; then
    info "Portal respondendo em 127.0.0.1:${porta}."
  else
    aviso "O portal não respondeu. Veja: sudo journalctl -u ${SERVICO} -n 50"
  fi
  if grep -vqE '^(127\.0\.0\.1|\[::1\]):' < <(ss -ltnH "sport = :${porta}" | awk '{print $4}'); then
    sudo systemctl stop "$SERVICO"
    falha "Algo escutava na porta ${porta} fora do 127.0.0.1. Parei o portal. Investigue antes de religar."
  fi
  info "Porta ${porta} escutando só em 127.0.0.1: ok."
fi

# ---------------------------------------------------------------------------
passo "Pronto. Próximos passos"
if (( pin_ok == 0 )); then
  cat <<EOF
  1. Defina o PIN (você digita; só o hash fica salvo):
       cd ${REPO_DIR} && .venv/bin/python server.py set-pin
       sudo systemctl restart ${SERVICO}
EOF
else
  echo "  1. PIN já definido. Para trocar: .venv/bin/python server.py set-pin"
fi
if (( com_tor )); then
  cat <<EOF
  2. No SEU aparelho (PC ou Termux), gere a chave do Tor:
       python3 scripts/gerar_chave_onion.py
     Traga só a linha PÚBLICA para cá e rode:
       scripts/onion_adicionar_cliente.sh celular 'descriptor:x25519:...'
  3. Abra no Tor Browser: http://${onion:-ENDERECO.onion}
     (ele pede a chave PRIVADA na primeira vez; depois, o PIN do portal)
EOF
fi
echo
echo "  Conferir configuração: .venv/bin/python server.py check"
echo "  Ver registros:         sudo journalctl -u ${SERVICO} -n 50"
