# Princípios de segurança da Fortaleza

> Usamos Satoshi Nakamoto como referência de **método**, não de mito.
> Aqui está o que ele (e a tradição cypherpunk que veio antes) fez de verdade,
> o que deu certo, o que falhou, e como cada lição virou um controle concreto aqui.

## Antes de tudo: nosso inimigo não é o do Satoshi

Satoshi se escondia de governos e de quem quisesse desmascarar o criador de uma moeda
bilionária. Copiar a paranoia dele inteira seria teatro. O nosso modelo de ameaça real é:

| Ameaça | Exemplo concreto |
|---|---|
| Robôs varrendo a internet | Scanners que testam portas abertas e senhas fracas o dia inteiro |
| Credencial vazada | PIN digitado num lugar errado, chave copiada para o chat |
| Injeção de prompt | Um site ou e-mail com texto que tenta mandar o Hermes rodar comandos |
| Erro nosso | Um comando que fecha o SSH e tranca a gente para fora |
| Perder a chave | Celular perdido, arquivo `.key` apagado (quase aconteceu em 18/12/2026) |
| Terceiros | Oracle, GitHub e Telegram veem ou controlam parte da infraestrutura |

Os princípios abaixo atacam exatamente essas ameaças.

---

## 1. Prova criptográfica em vez de confiança

**O que Satoshi escreveu.** A primeira seção do whitepaper do Bitcoin aponta as
"fraquezas inerentes do modelo baseado em confiança" e propõe um sistema "baseado em
prova criptográfica em vez de confiança".

**Como virou controle aqui.**
- O Hermes só executa commits **assinados** por uma chave da lista local de confiança
  (`scripts/verificar_e_atualizar.sh`). Não basta "estar no GitHub".
- O acesso pelo Tor usa **autorização de cliente v3**: sem a chave privada no seu aparelho,
  o endereço `.onion` nem responde.
- O PIN nunca é guardado: no `.env` fica só o hash scrypt, conferido em tempo constante.

## 2. Terceiros de confiança são brechas de segurança

**De onde vem.** Nick Szabo, em 2001, anos antes do Bitcoin: assumir um "terceiro de
confiança" num protocolo é introduzir uma brecha nele. Um problema não desaparece porque o
projetista decidiu ignorá-lo.

**Como virou controle aqui.** Não dá para eliminar todos os terceiros. Então eles ficam
**listados e limitados**:

| Terceiro | O que ele pode fazer | O que fizemos |
|---|---|---|
| Oracle (dona do hardware) | Ler disco e memória da VPS; desligar a máquina se a considerar ociosa | Nada de segredo valioso só na VPS; backups fora dela |
| GitHub | Hospedar o código; a chave dele assina os merges | Repositório público sem segredos; a chave do GitHub fica fixada por impressão digital e o Robert aprova cada merge |
| Telegram | Ver as mensagens do bot (não são criptografadas de ponta a ponta) | Regra 4 do AGENTS.md: segredo nunca passa pelo chat |
| Provedores de IA na nuvem | Ver tudo o que você manda | Modelos locais no Ollama; nuvem só por decisão consciente |

## 3. Superfície mínima: o perigoso nasce desligado

**O que aconteceu em 2010.** Em agosto de 2010, um bug de estouro de valor permitiu criar
cerca de 184 bilhões de bitcoins numa única transação. Logo depois, os desenvolvedores
desligaram de uma vez vários comandos da linguagem de script, por precaução: complexidade
que não dá para revisar vira superfície de ataque.

**Como virou controle aqui.**
- O modo **Agente** do portal nasce **desligado** (`FORTALEZA_AGENT_ENABLED=0`).
- O portal não tem páginas de documentação automáticas (`/docs`), não manda cabeçalho de
  servidor e só aceita os modelos da lista.
- Escuta só em `127.0.0.1`. O código nem tem opção para `0.0.0.0`.
- Pela web, o Hermes roda **sem poder virar root**: o serviço usa `NoNewPrivileges`.
- Nenhuma porta nova aberta: a VPN fica preparada, mas desligada até decisão do Robert.

**Portão de API (20/12/2026):** é a única coisa nova que escuta fora do `127.0.0.1`, e só no IP da
VPN. Quatro travas independentes: a porta UDP 443 só responde a quem tem a chave do WireGuard; o firewall
só deixa a porta 11435 entrar pela interface `wg0`; o programa se recusa a escutar em endereço público;
e cada app precisa do seu token. Cada trava sozinha já barra o scanner comum.

## 4. Resposta rápida quando algo dá errado

**O que aconteceu em 2010.** Satoshi publicou a correção em cerca de três horas, e uma
versão nova saiu em cerca de cinco horas depois do incidente. Velocidade de resposta é
parte da segurança.

**Como virou controle aqui.** Manual de emergência (decore estes três):
```bash
sudo systemctl stop fortaleza-portal          # 1. tira o portal do ar na hora
sudo rm /var/lib/tor/fortaleza/authorized_clients/NOME.auth && sudo systemctl restart tor   # 2. revoga um aparelho
cd ~/fortaleza-digital && .venv/bin/python server.py set-pin   # 3. troca o PIN
```
E o registro de auditoria (`logs/audit.log`) mostra PIN errado, bloqueios e perguntas,
sem guardar o PIN nem o texto.

## 5. O que entrega você é o metadado, não o conteúdo

**O que se sabe.** Satoshi é lembrado como mestre do anonimato, e o administrador do fórum
Bitcointalk disse em 2013 que, até onde ele sabia, Satoshi sempre usava Tor. Mesmo assim,
pesquisadores ainda tentam identificá-lo por rastros indiretos: inconsistências de horário
em cabeçalhos de e-mail, por exemplo. Em 2014, alguém invadiu o e-mail antigo dele e afirmou
que um erro de configuração do Tor em 2010 teria vazado o IP dele, alegação de um invasor que
nunca foi comprovada. A lição vale de qualquer jeito: a criptografia raramente é o ponto
fraco; os rastros ao redor dela são.

**Como virou controle aqui.**
- O portal não grava log de acesso (`access_log=False`) nem registra cada chamada ao Ollama.
- A auditoria guarda só um pedaço do hash da pergunta, nunca o texto.
- O endereço `.onion` não vai para o GitHub, nem para o Telegram, nem para relatórios.
- Relatórios do Hermes ficam fora do Git, porque o repositório é público.

## 6. Sua chave é a sua soberania

**A lição do Bitcoin.** Quem tem a chave privada tem o dinheiro; quem perde a chave perde
tudo, sem suporte para reclamar.

**Como virou controle aqui.** Plano de chaves (faça uma vez, revise todo mês):
- **Chave SSH da VPS**: duas cópias fora do celular (pendrive + gerenciador de senhas).
- **Chave privada do onion**: só no gerenciador de senhas e no aparelho autorizado.
- **PIN do portal**: no gerenciador de senhas.
- **Rota de resgate**: o console da Oracle (com 2FA na conta) abre a VPS mesmo se o SSH cair.

## 7. "Não confie, verifique" vale também para a IA

**O que a pesquisa mostra.** Pesquisadores de segurança chamam a injeção de prompt de
"XSS da era da IA": texto malicioso escondido em conteúdo confiável sequestra o agente.
Testes reais conseguiram executar código em agentes contornando listas de comandos
"seguros" por injeção de argumentos. Filtros por padrão sozinhos não seguram.

**Como virou controle aqui.** Camadas, porque nenhuma basta sozinha:
1. Regra 5 do AGENTS.md: texto de fora é dado, não ordem.
2. `scripts/checar_plano.sh` aponta comandos perigosos conhecidos (cinto de segurança, não fechadura).
3. Aprovação humana para risco médio ou alto.
4. O sistema operacional impede o pior: sem sudo pela web, bind só em loopback, SSH protegido.
5. Modelos pequenos erram mais em chamada de ferramentas, então planos curtos e explícitos.

## 8. Escreva suas premissas, como Satoshi escreveu as dele

O whitepaper diz com todas as letras de que o Bitcoin depende: o sistema é seguro enquanto
os nós honestos controlarem a maior parte do poder de processamento. Premissa escrita é
premissa que dá para vigiar. As nossas:

1. O celular do Robert e o gerenciador de senhas dele não estão comprometidos.
2. A conta do GitHub do Robert tem 2FA e só ele aprova merges.
3. A chave de assinatura do GitHub não foi roubada (se for, o GitHub troca e nós atualizamos a impressão digital).
4. O Tor e o OpenSSH não têm falha grave conhecida sem correção (mantemos o sistema atualizado).
5. A Oracle não age contra nós (aceito: é infraestrutura gratuita).

Se uma premissa deixar de valer, a defesa que depende dela precisa ser revista.

---

## Fontes

- Bitcoin whitepaper, seções 1 (Introdução) e 10 (Privacidade): https://bitcoin.org/bitcoin.pdf
- Nick Szabo, *Trusted Third Parties Are Security Holes* (2001): https://www.fon.hum.uva.nl/rob/Courses/InformationInSpeech/CDROM/Literature/LOTwinterschool2006/szabo.best.vwh.net/ttps.html
- Incidente de estouro de valor de 2010: https://decrypt.co/39750/184-billion-bitcoin-anonymous-creator e https://hackernoon.com/bitcoins-biggest-hack-in-history-184-4-ded46310d4ef
- Opcodes desligados em 2010: https://hub.bsvblockchain.org/higher-learning/bsv-academy/bsv-opcodes/historical-opcodes-and-chronicle-restoration/the-2010-restrictions-context-and-rationale
- Satoshi e o Tor (citação do administrador do Bitcointalk): https://forum.torproject.org/t/satoshi-nakamoto-was-a-tor-user/3982
- Invasão do e-mail do Satoshi em 2014: https://www.bitmex.com/blog/satoshis-2014-email-hack
- Horários inconsistentes nos e-mails com Hal Finney: https://www.coindesk.com/satoshi-nakamoto-hal-finney-emails
- Injeção de prompt como o "XSS da era da IA": https://arxiv.org/html/2508.21669v1
- Injeção de prompt levando a execução remota de código: https://blog.trailofbits.com/2025/10/22/prompt-injection-to-rce-in-ai-agents/
- Autorização de cliente em serviços onion v3: https://community.torproject.org/onion-services/advanced/client-auth/
- Chave de assinatura do GitHub (rotação de 2024): https://github.blog/2024-01-16-rotating-credentials-for-github-com-and-new-ghes-patches/
