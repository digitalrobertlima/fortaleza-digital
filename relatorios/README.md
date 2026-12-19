# Relatórios (Hermes → Robert)

Esta pasta fica **fora do Git** (veja `.gitignore`), porque o repositório é público e os
relatórios podem conter detalhes da VPS. Só este README é versionado.

Modelo de `relatorios/AAAA-MM-DD-nome.md`:

```markdown
# Relatório: <id do plano>

- Data e hora:
- Resultado: OK | FALHOU | PAREI
- Commit verificado: <hash curto>

## O que mudou na VPS

## Saída relevante (sem segredos)

## Problemas e o que fiz

## Próximo passo sugerido
```

O resumo vai para o Robert no Telegram. Nunca inclua `.env`, chaves, PIN, tokens
nem o endereço `.onion`.
