# A jornada da Fortaleza Digital

Diário de bordo técnico: o que fizemos, o que descobrimos, onde erramos e o que vem depois.
O repositório é público, então este diário fica no lado técnico (sem segredos, sem dados pessoais).

---

## 18/12/2026 — A pergunta que começou tudo

**A ideia.** Um "funcionário autônomo": um agente que trabalha sozinho e só pede a
aprovação do Robert nas decisões importantes. A base escolhida foi o **Hermes Agent**
(Nous Research, código aberto), que já roda 24/7 numa VPS Oracle Cloud Always Free e
conversa pelo Telegram.

**O que a pesquisa mostrou.**
- O Hermes tem agendador de tarefas e um sistema de aprovação de comandos perigosos
  (`/approve` e `/deny` no chat). É o formato certo para trabalho autônomo com supervisão.
- O caso público mais parecido (um agente OpenClaw que opera um negócio) funciona com o dono
  revisando as prioridades do agente uns 5 minutos por dia. Autonomia total não é o padrão de quem dá certo.
- Agentes de vendas 100% automáticos tiveram cancelamento alto; ter um humano no circuito importa.

## 18/12/2026 — Qual cérebro usar sem gastar

**Decisão:** custo zero por enquanto. Ficou de fora a API paga (Claude, DeepSeek), e o Gemini
grátis ficou como opção futura.

**Descobertas na VPS** (pelo Termux, depois de quase perder a chave SSH):
- O Hermes já usava modelo **local** pelo Ollama, não o OpenRouter.
- Responder um simples "Oi" levou cerca de **14 minutos**: quase tudo era a CPU lendo o prompt
  grande do Hermes antes de gerar a primeira palavra, mais a partida a frio do modelo.
- Gemma 4 quantizado: o **31B não cabe** em 24 GB junto com o contexto de 64K que o Hermes exige;
  o **26B A4B (MoE)** cabe, mas apertado; os modelos E2B/E4B são os realistas para CPU.

**Lição sobre chaves:** quase perder o `.key` virou o Princípio 6 (`docs/PRINCIPIOS.md`).

## 18/12/2026 (noite) — A base da Fortaleza (feito na VPS, em outra sessão)

- Ollama nativo como serviço `systemd`, com `OLLAMA_KEEP_ALIVE=-1` (modelo fica na RAM e
  acaba a partida a frio) e `OLLAMA_CONTEXT_LENGTH=32768`.
- Três modelos próprios: `fortaleza-e2b` (padrão, cerca de 40–60 s por resposta),
  `fortaleza-agil` (cerca de 15 s) e `fortaleza-e4b` (análises mais densas).
- Hermes como serviço de usuário, com `~/.hermes/SOUL.md` (manifesto Zero-Trust) e
  `~/.hermes/REGRAS_DE_REDE.md` (nunca bloquear o SSH).
- Firewall `ufw` ativo, só SSH aberto.

## 19/12/2026 — Este repositório

Criamos `fortaleza-digital` como ponte entre o Claude (arquiteto) e o Hermes (executor).
O pedido original foi confrontado com pesquisa antes de virar código, e mudou em 5 pontos:

| Pedido original | O que fizemos | Por quê |
|---|---|---|
| PIN no cabeçalho | PIN guardado como hash scrypt + bloqueio progressivo | Atrás do Tor todo mundo vem de 127.0.0.1; bloquear por IP não funciona |
| Modo Agente disponível | Desligado por padrão e sem sudo pela web | Terminal atrás de senha é execução remota de código |
| `git pull` e executar | Só puxa commit assinado pelo merge aprovado | "Não confie, verifique" |
| Tor apontando para o portal | Tor v3 **com autorização de cliente** | Sem a chave, o endereço nem responde |
| VPN na porta 443 | Preparada, mas desligada | Abrir porta é risco alto e precisa da Oracle |

Também nasceram os princípios de segurança inspirados no Satoshi (`docs/PRINCIPIOS.md`)
e o registro de decisões (`docs/DECISOES.md`).

**Testes feitos antes de entregar:** 25 testes automáticos do portal; testes do verificador
de assinaturas com chave GPG real (commit sem assinatura, chave fora da lista e histórico
reescrito, todos recusados); vetores oficiais da RFC 7748 no gerador de chaves; shellcheck
limpo; o setup inteiro em modo simulação; fotos de tela da interface no celular e no PC.

---

## 19/12/2026 (noite) e 20/12 — Do portal ao primeiro uso de verdade

- O PR #1 foi aprovado e o setup rodou na VPS: portal em `127.0.0.1:8080`, onion criado, PIN definido
  (só o hash fica no `.env`), serviço no ar. O setup conferiu a impressão digital da chave do GitHub.
- A chave do onion foi gerada no Termux (o autoteste da RFC 7748 passou lá) e autorizada na VPS.
- O Tor Browser do Android não abriu o onion. A pesquisa mostrou o motivo (veja D12). Funcionou pelo
  túnel SSH, e o `autossh` (atalho `portal`) resolveu as quedas de conexão. O `fortaleza-agil` respondeu em ~2 s.
- O Robert pediu os modelos como API para qualquer app dele, com prioridade para os vídeos do canal
  Guru Investidor. Lendo o Reels Studio, vimos que ele já tem roteirista automático e uma "IA própria".
  Nasceu o portão de API pela VPN (D11), com `gateway.py`, token por app e o `teste_fumaca_llm.py`.
- Pedido novo: a IA precisa pesquisar dados reais na internet. Desenho: o código busca (APIs de dados e
  um buscador local), o modelo só lê e resume com fontes. Ficou para o próximo PR.

## 19/12/2026 (23h) — Parar para conferir se o caminho vale a pena

O Robert pediu para confrontar tudo com dados reais. Resultado em D13: a segurança está certa; o modelo da VPS
não deve ser o escritor principal dos roteiros; o maior risco é a monetização do YouTube e a regra da CVM; a
Oracle encolheu o plano gratuito. Nasceu a regra de trabalho: o Claude só chama o Robert para o que exige as mãos dele.

## Erros que cometemos (e corrigimos)

- O Claude indicou `hermes config get model`, que não existe. O certo é `hermes config show`.
- O Claude supôs que o Hermes rodava em Docker; está instalado direto no sistema.
- O Claude disse que o Tor Browser do Android "pediria a chave". Não pede (D12). A conferência de
  que isso funciona no Android estava na lista de coisas não testadas, e devia ter sido avisada.
- O Claude indicou o Bitwarden como cofre sem lembrar que ele guarda os dados num servidor de
  terceiros, o que o Robert evita. O formato KeePass (arquivo local, sem servidor) combina mais.
- O Claude propôs uma fila privada para os apps e só depois de ler o Reels Studio percebeu que o
  WireGuard encaixava melhor (D11). A recomendação mudou, e o motivo está registrado.
- No primeiro teste do verificador, uma configuração global de git do ambiente de testes
  mascarou o resultado. O teste agora isola a configuração do git.

## Pendências abertas

1. **Contexto desencontrado:** o Hermes está configurado com `context_length: 65536`, mas o
   Ollama serve no máximo 32.768 tokens (e o `fortaleza-agil` só 16.384). Quando a conversa
   passar disso, o começo do prompt (com as regras) pode ser cortado sem aviso. Caminho
   sugerido: usar no Hermes um modelo Gemma 4 E2B/E4B (contexto nativo de 128K) com
   `num_ctx 65536` no Modelfile, e deixar o `fortaleza-agil` só para o Chat rápido do portal.
   Precisa de um plano próprio.
2. Ligar a autorização de cliente do onion logo depois da instalação (passo 5 do plano).
3. Ligar a VPN e o portão de API (plano `2026-12-20-portao-de-api`): decidido pelo WireGuard, falta
   executar os passos do Robert (Oracle, chaves, segredos do GitHub).
3b. Medir o `e2b` com o prompt real do roteirista (`teste_fumaca_llm.py`): o prompt tem ~12 mil
   tokens e não cabe no `fortaleza-agil` (16 mil de contexto). Cabe no `e2b` (32 mil), mas o modelo
   pequeno pode errar o JSON.
3c. Pesquisa na internet para a IA (próximo PR).
4. Testar `hermes chat -q` na versão instalada: confirmar `--model` com provedor `custom`
   e como ele se comporta quando um comando pede aprovação sem ninguém no terminal.
5. Backup das chaves conforme o Princípio 6.
