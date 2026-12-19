# Planos (Claude → Hermes)

Um plano é um arquivo `planos/AAAA-MM-DD-nome-curto.md` com um objetivo só.
O Hermes executa seguindo o `AGENTS.md`. Copie o modelo abaixo.

```markdown
---
id: AAAA-MM-DD-nome-curto
risco: baixo | medio | alto
quem_executa: hermes | robert | os dois
---

# Título em uma linha

## Objetivo
O que muda e por quê, em 2 ou 3 frases.

## Antes de começar
- Condições que precisam ser verdade (ex.: "o portal está parado").

## Comandos
Blocos curtos, na ordem. Cada bloco diz o que faz.

## Como verificar
Comandos que provam que deu certo, com a saída esperada.

## Como desfazer
Comandos para voltar ao estado anterior.
```

Níveis de risco:

- **baixo**: só lê ou mostra informação, ou mexe em arquivo do próprio repositório.
- **medio**: instala pacote, cria ou reinicia serviço, muda configuração que tem volta fácil.
- **alto**: mexe em rede, firewall, Tor, VPN, usuários, disco ou qualquer coisa difícil de desfazer.
