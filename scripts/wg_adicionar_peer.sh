#!/usr/bin/env bash
# Adiciona um aparelho (peer) à VPN WireGuard preparada pelo setup.
#
# Uso:  scripts/wg_adicionar_peer.sh NOME CHAVE_PUBLICA_DO_APARELHO NUMERO
#       NUMERO vira o IP 10.8.0.NUMERO (2 a 254). Ex.: celular ABC...= 2
#
# A chave privada do aparelho é gerada no próprio app WireGuard e nunca vem
# para a VPS. Aqui só entra a chave pública.
set -Eeuo pipefail

CONF="/etc/wireguard/wg0.conf"
nome="${1:-}"
chave="${2:-}"
numero="${3:-}"

[[ "$nome" =~ ^[a-z0-9_-]{1,32}$ ]] || { echo "Nome inválido (minúsculas, números, - e _)." >&2; exit 2; }
[[ "$chave" =~ ^[A-Za-z0-9+/]{42}[AEIMQUYcgkosw048]=$ ]] || { echo "Chave pública WireGuard inválida." >&2; exit 2; }
if [[ ! "$numero" =~ ^[0-9]{1,3}$ ]] || (( numero < 2 || numero > 254 )); then
  echo "NUMERO precisa ficar entre 2 e 254." >&2
  exit 2
fi
sudo test -f "$CONF" || { echo "Falta $CONF. Rode: ./setup_fortaleza.sh --wireguard" >&2; exit 1; }

ip="10.8.0.${numero}"
if sudo grep -q "^PublicKey = ${chave}\$" "$CONF"; then
  echo "Esse aparelho já está na VPN."
  exit 0
fi
if sudo grep -q "^AllowedIPs = ${ip}/32\$" "$CONF"; then
  echo "O IP ${ip} já está em uso. Escolha outro NUMERO." >&2
  exit 1
fi

printf '\n[Peer]\n# %s\nPublicKey = %s\nAllowedIPs = %s/32\n' "$nome" "$chave" "$ip" | sudo tee -a "$CONF" >/dev/null
if sudo wg show wg0 >/dev/null 2>&1; then
  sudo wg set wg0 peer "$chave" allowed-ips "${ip}/32"
fi

servidor_pub="$(sudo cat /etc/wireguard/server.pub)"
cat <<EOF
Aparelho '$nome' adicionado com IP ${ip}.

No app WireGuard do aparelho, crie o túnel assim:
  [Interface]
  PrivateKey = (a que o app gerou)
  Address = ${ip}/32

  [Peer]
  PublicKey = ${servidor_pub}
  Endpoint = IP_PUBLICO_DA_VPS:443
  AllowedIPs = 10.8.0.1/32
  PersistentKeepalive = 25

Para abrir o portal pela VPN (ele escuta só em 127.0.0.1), use um túnel SSH:
  ssh -L 8080:127.0.0.1:8080 ubuntu@10.8.0.1
e abra http://127.0.0.1:8080 no navegador do aparelho.
EOF
