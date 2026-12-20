# Registro de decisões

Cada decisão: o contexto, o que escolhemos e o preço que pagamos por ela.
Decisão nova entra no fim, com data. Decisão revista ganha uma linha "Revista em".

## D1. Portal escuta só em 127.0.0.1 — 19/12/2026
- **Contexto:** a VPS tem IP público; qualquer porta aberta é varrida por robôs em minutos.
- **Decisão:** o endereço de escuta é fixo no código (`BIND_HOST`); só a porta é configurável.
  O setup confere, no fim, se nada escuta na porta fora do loopback e para o serviço se escutar.
- **Preço:** para usar pela VPN é preciso um túnel SSH (ver D8).

## D2. Acesso externo pelo Tor v3 com autorização de cliente — 19/12/2026
- **Contexto:** queremos acessar de qualquer lugar sem abrir porta.
- **Decisão:** serviço onion apontando para `127.0.0.1:8080`, com chaves x25519 por aparelho.
  As chaves são geradas no aparelho (`scripts/gerar_chave_onion.py`), nunca na VPS.
- **Preço:** o Tor é mais lento, e cada aparelho novo precisa de uma chave.
  Até o primeiro aparelho ser autorizado, quem souber o endereço chega ao PIN.

## D3. PIN com hash scrypt e bloqueio progressivo global — 19/12/2026
- **Contexto:** o pedido original era "PIN no cabeçalho X-Pin". Atrás do Tor, todo acesso
  chega de 127.0.0.1, então bloquear por IP não funciona.
- **Decisão:** hash scrypt no `.env` (`server.py set-pin`), comparação em tempo constante,
  bloqueio global depois de 5 erros (60 s, dobrando até 1 h). PIN mínimo de 8 caracteres.
- **Preço:** um atacante que alcance o portal consegue manter o dono bloqueado (negação de
  serviço). A autorização de cliente do Tor (D2) torna isso bem difícil.

## D4. Modo Agente desligado por padrão e sem sudo — 19/12/2026
- **Contexto:** um portal web que dá terminal a quem tem o PIN é, na prática, execução remota
  de código protegida por uma senha. Pesquisas mostram agentes sequestrados por injeção de prompt.
- **Decisão:** `FORTALEZA_AGENT_ENABLED=0` por padrão; o serviço roda com `NoNewPrivileges`,
  então o Hermes chamado pela web não vira root. O texto vai ao Hermes como um argumento só,
  sem shell. Variáveis `FORTALEZA_*` não passam para o processo do Hermes.
- **Preço:** pela web, o agente não instala pacotes nem mexe no sistema. Para isso, Telegram ou SSH.

## D5. Só executar merge assinado pelo GitHub — 19/12/2026
- **Contexto:** "não confie, verifique". Se alguém roubasse um token e desse push na `main`,
  o Hermes executaria código malicioso.
- **Decisão:** o Claude trabalha em branch e abre PR; o Robert aprova o merge pelo app do
  GitHub, que assina o commit com a chave `968479A1AFF927E37D1A566BB5690EEEBB952194`.
  O `scripts/verificar_e_atualizar.sh` exige essa assinatura em todo commit novo da linha principal
  e recusa histórico reescrito. A lista de chaves fica fora do repositório.
- **Preço:** confiamos no GitHub como assinante (um terceiro, ver PRINCIPIOS §2). Alternativa
  futura: o Robert assinar com chave SSH própria pelo Termux e incluí-la na lista.
  A primeira cópia na VPS é conferida à mão (hash do commit), como na primeira conexão SSH.

## D6. Interface sem nada externo — 19/12/2026
- **Contexto:** fontes e bibliotecas de CDN vazam acesso para terceiros e quebram no Tor.
- **Decisão:** HTML, CSS e JS num arquivo só, fontes do sistema, CSP com nonce novo a cada
  carregamento, PIN só na memória da aba, trava após 15 min sem uso.
- **Preço:** a aparência varia um pouco entre aparelhos (fontes do sistema).

## D7. Resposta inteira, sem streaming (por enquanto) — 19/12/2026
- **Contexto:** em CPU, o `fortaleza-e2b` leva de 40 a 60 s por resposta.
- **Decisão:** resposta completa, com um contador no botão. Streaming fica para depois.
- **Preço:** a tela fica parada enquanto o modelo pensa.

## D8. WireGuard preparado, mas desligado — 19/12/2026
- **Contexto:** abrir UDP 443 exige mexer na Oracle e no firewall, que é risco alto.
- **Decisão:** `setup_fortaleza.sh --wireguard` instala, gera a chave do servidor (só root a lê)
  e escreve a configuração sem ligar nada. Para usar o portal pela VPN:
  `ssh -L 8080:127.0.0.1:8080 ubuntu@10.8.0.1`.
- **Preço:** um passo a mais (túnel SSH) para quem usar a VPN.

## D9. Dependências por faixa de versão — 19/12/2026
- **Contexto:** FastAPI e Uvicorn atuais exigem Python 3.11+, e o Ubuntu 22.04 traz 3.10.
- **Decisão:** `requirements.txt` com faixas; o pip escolhe a versão que roda no Python da VPS.
  O código é compatível com Python 3.9+ (conferido com `vermin`).
- **Preço:** duas VPS podem acabar com versões diferentes das bibliotecas.

## D10. Repositório público, então nada sensível nele — 19/12/2026
- **Contexto:** o repositório `fortaleza-digital` é público.
- **Decisão:** `.env`, logs e relatórios ficam no `.gitignore`; a jornada registra só o lado técnico.
- **Preço:** decisões de negócio e números pessoais ficam fora daqui (num lugar privado).

## D11. Modelos como API pela VPN (WireGuard), não por fila nem por runner — 20/12/2026
- **Contexto:** o Reels Studio já escreve roteiros no GitHub Actions com uma "IA própria" (uma única
  chamada `LLM_BASE_URL`, no formato OpenAI). O guia dele manda abrir as portas 80 e 443 para o mundo,
  o que quebra a regra "nada exposto". O Robert também quer o `e2b` como API para qualquer app dele.
- **Alternativas pesquisadas:** (a) runner self-hosted do GitHub na VPS: descartado, a recomendação geral
  é nunca usá-lo em repositório público (OWASP e a documentação do GitHub); (b) fila em repositório
  privado, com a VPS buscando os pedidos: não abre porta, mas exige código novo nos dois lados e as
  respostas são assíncronas; (c) WireGuard do runner até a VPS: o GitHub documenta e suporta esse padrão
  nos runners hospedados, e o roteirista continua com a mesma chamada.
- **Decisão:** WireGuard (UDP 443, que não responde a quem não tem a chave) + `gateway.py`, que escuta só
  no IP da VPN, com token por app, rotas e modelos fixos, limites e fila de uma pergunta por vez.
  A fila privada fica como plano B se a porta UDP 443 incomodar.
- **Preço:** uma porta UDP aberta na Oracle; uma chave privada da VPN guardada como segredo do GitHub
  (se vazar, remove-se o peer na VPS); apps que não entram na VPN não alcançam os modelos.

## D12. Tor Browser do Android não abre onion com chave; no celular, túnel SSH — 20/12/2026
- **Contexto:** o onion com autorização de cliente falhou no Tor Browser do Android com "Não foi possível
  conectar", mesmo com Tor conectado. É uma limitação conhecida: a tela para colar a chave não existe
  no Android (issue 31672 do Tor Project).
- **Decisão:** no celular, usar `autossh` com túnel para o portal (`127.0.0.1:8080`). O onion com chave
  fica para computadores. A chave do onion gerada no celular serve para um PC.
- **Preço:** o Termux precisa ficar aberto (wakelock ligado) enquanto se usa o portal.

## D13. Avaliação estratégica com dados (19/12/2026): o que manter, o que rebaixar
- **Pergunta:** vale continuar do jeito que estamos? Confronto com fontes de dez/2026 (lista no fim).
- **Manter:** acesso sem porta aberta (WireGuard/Tor/SSH), commits assinados, Hermes sem sudo e com modo Agente
  desligado. Bate com o que se sabe do Satoshi: pseudônimo, Tor, pouca confiança em terceiros, e passar o
  repositório adiante sem ficar como ponto único de falha.
- **Rebaixar:** o modelo da VPS como escritor principal dos roteiros. Gemini 2.5 Flash-Lite custa US$ 0,10/0,40
  por milhão de tokens (entrada/saída): um roteiro de ~12 mil tokens de entrada e ~4 mil de saída sai por
  ~US$ 0,003 (estimativa nossa). Modelo pequeno em CPU é lento e erra JSON com mais frequência. O modelo da VPS
  fica como reserva e para o que é privado. **Portão (gate):** só ligar a VPN se `teste_fumaca_llm.py` provar
  JSON válido em tempo aceitável.
- **Risco nº 1 (negócio, não técnico):** o YouTube só monetiza o que não for genérico/repetitivo e proíbe
  monetizar "IA se passando por especialista em finanças". Na CVM, analisar ativos publicamente pode exigir
  registro (Res. CVM 20) e o aviso "não é recomendação" não basta. Ação: auditar o Reels Studio contra isso.
- **Risco de infraestrutura:** a Oracle cortou o Always Free A1 de 4 CPU/24 GB para 2 CPU/12 GB em 15/06/2026 e
  recria só dentro do novo limite. A VPS atual (~24 GB) pode ser exceção temporária. Plano: tudo reproduzível
  por script, com backup fora dela.
- **Hermes:** muito usado (centenas de milhares de estrelas) e com CVEs de injeção em 2026; a própria política
  de segurança deles deixa prompt injection fora de escopo. Isolamento do terminal (contêiner) passa a ser pendência.
- **Busca na internet:** primeiro APIs de dados exatos; busca aberta depois (SearXNG local, com Brave/Tavily
  gratuitos de reserva).
- **Fontes principais:** tubefilter e techrepublic (política do YouTube, jul/2026); support.google.com/youtube/answer/14328491;
  infoq (corte da Oracle) e docs.oracle.com (ociosidade: CPU, rede e memória abaixo de 20% por 7 dias);
  ai.google.dev (preços); neuraltrust e CSA (Hermes); forum.torproject.org e en.bitcoin.it (Satoshi);
  anbima.com.br (regras para quem analisa ativos).

