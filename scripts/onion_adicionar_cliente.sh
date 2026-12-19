#!/usr/bin/env bash
# Autoriza um aparelho a acessar o endereço .onion da Fortaleza.
#
# Uso:  scripts/onion_adicionar_cliente.sh NOME 'descriptor:x25519:CHAVEPUBLICA'
#       (a linha vem do scripts/gerar_chave_onion.py rodado no SEU aparelho)
#
# Depois do primeiro cliente, o Tor só entrega o endereço para quem tem uma
# chave privada autorizada. Para revogar: apague o arquivo NOME.auth e reinicie o tor.
set -Eeuo pipefail

HS_DIR="${FORTALEZA_HS_DIR:-/var/lib/tor/fortaleza}"
nome="${1:-}"
chave="${2:-}"

if [[ ! "$nome" =~ ^[a-z0-9_-]{1,32}$ ]]; then
  echo "Nome inválido. Use só letras minúsculas, números, - e _ (ex.: celular-robert)." >&2
  exit 2
fi
chave="${chave#descriptor:x25519:}"
if [[ ! "$chave" =~ ^[A-Z2-7]{52}$ ]]; then
  echo "Chave pública inválida: espero 52 caracteres (A-Z e 2-7), vinda do gerar_chave_onion.py." >&2
  exit 2
fi
if ! sudo test -d "$HS_DIR"; then
  echo "Não achei o serviço onion em $HS_DIR. Rode o setup_fortaleza.sh antes." >&2
  exit 1
fi

dono="$(sudo stat -c %U "$HS_DIR")"
sudo install -d -m 700 -o "$dono" -g "$dono" "$HS_DIR/authorized_clients"
arquivo="$HS_DIR/authorized_clients/$nome.auth"
tmp="$(mktemp)"
trap 'rm -f "$tmp"' EXIT
printf 'descriptor:x25519:%s\n' "$chave" > "$tmp"
sudo install -m 600 -o "$dono" -g "$dono" "$tmp" "$arquivo"

sudo -u "$dono" tor --verify-config -f /etc/tor/torrc >/dev/null
sudo systemctl restart tor
echo "Cliente '$nome' autorizado ($arquivo)."
echo "A partir de agora o endereço .onion só abre em aparelhos com chave autorizada."
echo "No Tor Browser: abra o endereço e cole a chave PRIVADA quando ele pedir."
