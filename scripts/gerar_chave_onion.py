#!/usr/bin/env python3
"""
Gera um par de chaves x25519 para a autorização de cliente do Tor (onion v3).

Rode no SEU aparelho (PC ou Termux), nunca na VPS: a chave privada não deve
existir no servidor. Só usa a biblioteca padrão do Python.

    python3 gerar_chave_onion.py                      # gera o par
    python3 gerar_chave_onion.py --onion ENDERECO     # já monta a linha .auth_private
    python3 gerar_chave_onion.py --wireguard          # par de chaves WireGuard (base64)
    python3 gerar_chave_onion.py --teste              # confere a matemática (RFC 7748)

Saída:
  - linha PÚBLICA  -> vai para a VPS (scripts/onion_adicionar_cliente.sh)
  - chave PRIVADA  -> fica com você (o Tor Browser pede quando você abre o .onion)

Com --wireguard, a mesma matemática (x25519) gera chaves no formato do WireGuard:
  - chave PÚBLICA  -> vai para a VPS (scripts/wg_adicionar_peer.sh)
  - chave PRIVADA  -> fica com você (app WireGuard, ou segredo do GitHub Actions)

Nota: implementação didática em Python puro, sem garantia de tempo constante.
Serve para gerar a chave uma vez no seu aparelho, não para uso contínuo.
"""
from __future__ import annotations

import base64
import re
import secrets
import sys

P = 2**255 - 19
A24 = 121665


def _clamp(scalar: bytes) -> bytes:
    k = bytearray(scalar)
    k[0] &= 248
    k[31] &= 127
    k[31] |= 64
    return bytes(k)


def x25519(scalar: bytes, u_point: bytes) -> bytes:
    """Escada de Montgomery da RFC 7748, seção 5."""
    k = int.from_bytes(_clamp(scalar), "little")
    x1 = int.from_bytes(u_point, "little") & ((1 << 255) - 1)
    x2, z2, x3, z3, swap = 1, 0, x1, 1, 0
    for t in reversed(range(255)):
        bit = (k >> t) & 1
        swap ^= bit
        if swap:
            x2, x3, z2, z3 = x3, x2, z3, z2
        swap = bit
        a = (x2 + z2) % P
        aa = a * a % P
        b = (x2 - z2) % P
        bb = b * b % P
        e = (aa - bb) % P
        c = (x3 + z3) % P
        d = (x3 - z3) % P
        da = d * a % P
        cb = c * b % P
        x3 = (da + cb) ** 2 % P
        z3 = x1 * (da - cb) ** 2 % P
        x2 = aa * bb % P
        z2 = e * (aa + A24 * e) % P
    if swap:
        x2, x3, z2, z3 = x3, x2, z3, z2
    return (x2 * pow(z2, P - 2, P) % P).to_bytes(32, "little")


BASE_POINT = (9).to_bytes(32, "little")


def b32(raw: bytes) -> str:
    return base64.b32encode(raw).decode("ascii").rstrip("=")


def self_test() -> bool:
    vectors = [
        ("a546e36bf0527c9d3b16154b82465edd62144c0ac1fc5a18506a2244ba449ac4",
         "e6db6867583030db3594c1a424b15f7c726624ec26b3353b10a903a6d0ab1c4c",
         "c3da55379de9c6908e94ea4df28d084f32eccf03491c71f754b4075577a28552"),
        ("77076d0a7318a57d3c16c17251b26645df4c2f87ebc0992ab177fba51db92c2a",
         BASE_POINT.hex(),
         "8520f0098930a754748b7ddcb43ef75a0dbf3a0d26381af4eba4a98eaa9b4e6a"),
    ]
    return all(x25519(bytes.fromhex(k), bytes.fromhex(u)).hex() == out for k, u, out in vectors)


def main(argv: list) -> int:
    if "--teste" in argv:
        ok = self_test()
        print("RFC 7748: ok" if ok else "RFC 7748: FALHOU")
        return 0 if ok else 1
    if not self_test():
        print("A conferência matemática falhou. Não use este script.", file=sys.stderr)
        return 1

    onion = ""
    if "--onion" in argv:
        index = argv.index("--onion")
        onion = argv[index + 1] if index + 1 < len(argv) else ""
        onion = onion.strip().lower().removesuffix(".onion")
        if not re.fullmatch(r"[a-z2-7]{56}", onion):
            print("Endereço onion inválido (esperado 56 letras a-z e números 2-7).", file=sys.stderr)
            return 2

    private = _clamp(secrets.token_bytes(32))
    public = x25519(private, BASE_POINT)
    if "--wireguard" in argv:
        print("Chave PÚBLICA (vai para a VPS; não é segredo):")
        print(f"  {base64.b64encode(public).decode('ascii')}\n")
        print("Chave PRIVADA (só sua: cofre de senhas ou segredo do GitHub. NUNCA na VPS, no chat ou no Git):")
        print(f"  {base64.b64encode(private).decode('ascii')}\n")
        print("Depois de copiar a privada, limpe a tela do terminal:  clear")
        return 0
    priv_b32, pub_b32 = b32(private), b32(public)

    print("Linha PÚBLICA (mande para a VPS; pode passar pelo chat do Hermes):")
    print(f"  descriptor:x25519:{pub_b32}\n")
    print("Chave PRIVADA (só sua: guarde no gerenciador de senhas; cole no Tor Browser quando ele pedir):")
    print(f"  {priv_b32}\n")
    if onion:
        print("Se usar o tor de linha de comando, crie ARQUIVO.auth_private no ClientOnionAuthDir com:")
        print(f"  {onion}:descriptor:x25519:{priv_b32}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
