#!/usr/bin/env bash
# Lista de conferência automática para planos (planos/*.md) antes de executar.
#
# Uso: scripts/checar_plano.sh planos/2026-12-19-exemplo.md
#
# IMPORTANTE: isto é um cinto de segurança, não uma fechadura. Procura padrões
# conhecidos de comandos perigosos; um comando disfarçado pode passar. Se algo
# for apontado, PARE e pergunte ao Robert. Se nada for apontado, continue
# seguindo o AGENTS.md normalmente (aprovação para risco médio/alto).
set -Euo pipefail

arquivo="${1:-}"
if [[ -z "$arquivo" || ! -f "$arquivo" ]]; then
  echo "Uso: $0 ARQUIVO_DO_PLANO" >&2
  exit 2
fi

# Os padrões usam $ e \ literais de regex: aspas simples de propósito.
# shellcheck disable=SC2016
regras=(
  'ufw[[:space:]]+(--force[[:space:]]+)?(reset|disable)@@desliga ou zera o firewall'
  'ufw[[:space:]]+(deny|reject|delete|limit)[^#]*\b22\b@@mexe na regra do SSH (porta 22)'
  'ufw[[:space:]]+default[[:space:]]+deny[[:space:]]+outgoing@@bloqueia toda saída'
  'iptables[[:space:]]+(-F|--flush|-P[[:space:]]+INPUT[[:space:]]+DROP)@@zera ou fecha o iptables'
  'nft[[:space:]]+flush@@zera o nftables'
  'systemctl[[:space:]]+(stop|disable|mask)[[:space:]]+(ssh|sshd)\b@@derruba o SSH'
  'sshd_config@@altera a configuração do SSH'
  'authorized_keys@@mexe nas chaves de acesso SSH'
  '0\.0\.0\.0@@abre serviço para a internet inteira'
  '(--host|--bind|-H)[=[:space:]]+(\[?::\]?)([[:space:]]|$)@@abre serviço em todas as interfaces IPv6'
  'rm[[:space:]]+-[a-zA-Z]*r[a-zA-Z]*f?[[:space:]]+(/|~|\$HOME)([[:space:]]|$)@@apaga a raiz ou a pasta pessoal'
  'chmod[[:space:]]+(-R[[:space:]]+)?0?777@@permissão aberta para todos'
  '(curl|wget)[^|]*\|[[:space:]]*(sudo[[:space:]]+)?(ba|z|da)?sh\b@@baixa e executa script sem conferir'
  '(cat|less|more|head|tail|grep)[^|]*\.env\b@@pode expor segredos do .env'
  '\bprintenv\b|(^|[[:space:]])env[[:space:]]*($|\|)@@pode expor variáveis secretas'
  '--yolo@@pula as aprovações do Hermes'
  '\b(passwd|userdel|usermod|visudo|chpasswd)\b@@mexe em usuários ou no sudo'
  '\b(mkfs|fdisk|parted|wipefs)\b|dd[[:space:]]+if=@@mexe em disco'
  'crontab[[:space:]]+-r@@apaga todos os agendamentos'
)

achados=0
for regra in "${regras[@]}"; do
  padrao="${regra%%@@*}"
  motivo="${regra##*@@}"
  while IFS= read -r linha; do
    [[ -z "$linha" ]] && continue
    echo "ALERTA: $motivo"
    echo "   $linha"
    achados=$((achados + 1))
  done < <(grep -nEi -- "$padrao" "$arquivo" || true)
done

if (( achados > 0 )); then
  echo
  echo "PARE: $achados alerta(s) em $arquivo. Mostre ao Robert e espere a resposta dele."
  exit 1
fi
echo "Nenhum padrão perigoso conhecido em $arquivo. Siga o AGENTS.md (risco médio/alto pede aprovação)."
