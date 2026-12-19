#!/usr/bin/env bash
# "Não confie, verifique": só atualiza o repositório se TODOS os commits novos
# da linha principal estiverem assinados por uma chave da lista local de
# confiança. A lista fica FORA do repositório, para que um commit malicioso
# não possa se autorizar.
#
# Uso:  scripts/verificar_e_atualizar.sh                  verifica e atualiza
#       scripts/verificar_e_atualizar.sh --so-verificar   só verifica, não muda nada
#       scripts/verificar_e_atualizar.sh --verificar-tudo confere desde o primeiro commit
#
# Saídas: 0 = atualizado/ok | 3 = PARADO por assinatura | 4 = histórico reescrito | 1 = erro
set -Eeuo pipefail

REPO_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
CONFIAVEIS="${FORTALEZA_ASSINATURAS:-$HOME/.config/fortaleza/assinaturas_confiaveis}"
RAMO="${FORTALEZA_RAMO:-main}"
so_verificar=0
verificar_tudo=0
for arg in "$@"; do
  case "$arg" in
    --so-verificar) so_verificar=1 ;;
    --verificar-tudo) verificar_tudo=1 ;;
    *) echo "Opção desconhecida: $arg" >&2; exit 1 ;;
  esac
done

if [[ ! -s "$CONFIAVEIS" ]]; then
  echo "Falta a lista de chaves confiáveis em $CONFIAVEIS. Rode o setup_fortaleza.sh." >&2
  exit 1
fi
mapfile -t confiaveis < <(grep -Ev '^[[:space:]]*(#|$)' "$CONFIAVEIS" | awk '{print toupper($1)}')

cd "$REPO_DIR"
git fetch --quiet origin "$RAMO"
alvo="$(git rev-parse FETCH_HEAD)"
atual="$(git rev-parse HEAD)"

if (( verificar_tudo )); then
  faixa="$alvo"
else
  if ! git merge-base --is-ancestor "$atual" "$alvo"; then
    echo "PARADO: o histórico remoto não contém o commit atual (${atual:0:10})." >&2
    echo "Alguém reescreveu a história (force push). Não atualizo. Avise o Robert." >&2
    exit 4
  fi
  faixa="$atual..$alvo"
fi

mapfile -t commits < <(git rev-list --first-parent "$faixa")
if (( ${#commits[@]} == 0 )); then
  echo "Nada novo: já está em ${atual:0:10}."
  exit 0
fi

for c in "${commits[@]}"; do
  status="$(git log -1 --format='%G?' "$c")"
  chave="$(git log -1 --format='%GF' "$c" | tr '[:lower:]' '[:upper:]')"
  primaria="$(git log -1 --format='%GP' "$c" | tr '[:lower:]' '[:upper:]')"
  titulo="$(git log -1 --format='%s' "$c")"
  aprovado=0
  if [[ "$status" == "G" || "$status" == "U" ]]; then
    for fp in "${confiaveis[@]}"; do
      if [[ -n "$fp" && ( "$chave" == "$fp" || "$primaria" == "$fp" ) ]]; then
        aprovado=1
        break
      fi
    done
  fi
  if (( ! aprovado )); then
    echo "PARADO: commit ${c:0:10} (\"$titulo\") sem assinatura confiável." >&2
    echo "  status=${status} chave=${chave:-nenhuma}" >&2
    echo "  Só executo o que foi aprovado (merge pelo GitHub ou assinatura de chave da lista)." >&2
    exit 3
  fi
  echo "ok  ${c:0:10}  $titulo"
done

if (( so_verificar || verificar_tudo )); then
  echo "Verificação concluída: ${#commits[@]} commit(s) com assinatura confiável. Nada foi alterado."
  exit 0
fi
git merge --ff-only --quiet "$alvo"
echo "Atualizado para $(git rev-parse --short HEAD): ${#commits[@]} commit(s) verificados."
