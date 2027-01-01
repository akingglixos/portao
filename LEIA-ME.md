# Portão

Libera tempo de uso do computador em troca de desafios:

- **Xadrez:** cada vitória no Chess.com soma minutos (conta fixa, partidas recentes, com ranking, com um mínimo de lances). Cada vitória só vale uma vez.
- **Damas:** o mesmo, com vitórias no Lidraughts (lidraughts.org). Começa desligado: ligue em *Responsável > Damas*.
- **Jogou e não venceu:** também soma, menos que uma vitória e com limite por dia (veja abaixo).
- **Resumo:** a pessoa escreve, com as próprias palavras, o resumo de um livro, filme ou série. Uma IA avalia pensando na idade de quem escreve (padrão: **criança de 10 anos**) e, se o resumo parecer plausível, faz 2 perguntas simples sobre detalhes antes de aprovar. Não dá para colar texto no campo.

Os tempos **somam** num saldo, até um teto (configurável). Quando o saldo acaba, o bloqueio volta.

## O que sobra não passa para o dia seguinte

Todo dia às **3 da manhã** o tempo que sobrou é zerado (e uma pausa é desfeita). Em *Responsável > Geral* (ou no site) dá para mudar a hora ou desligar, para o tempo voltar a ficar guardado. Com a opção ligada:

- só contam partidas terminadas **depois** da última virada (senão daria para guardar vitórias sem verificar e usar no outro dia);
- com o PC desligado na hora da virada, o tempo é zerado quando ele ligar;
- logo depois de atualizar, o saldo atual fica até a próxima virada.

## O tempo só é gasto durante o uso

- O saldo diminui enquanto o computador está em uso. Ele **não** diminui com o PC desligado ou suspenso, com o Windows na tela de login ou bloqueado (`Win+L`), nem pausado.
- **Pausar / Retomar:** botão no alto da janela do Portão (e no contador do modo tela cheia). Pausado, o saldo fica guardado e **o bloqueio fica ligado**, como se não houvesse tempo. Ao pausar, os programas da lista são fechados, então salve antes.
- Ficar parado sem mexer no PC **conta** como uso (assistir a um vídeo também é ficar parado). Para não gastar, pause ou bloqueie o Windows.
- Vindo da 1.2.x: o tempo que ainda estava liberado vira saldo, e "N vitórias = M minutos" vira "M/N minutos por vitória". Se você voltar da 1.3.0 para a 1.2.x, o saldo guardado se perde (o PC fica bloqueado): dê o tempo de volta pelo painel.
- Se o saldo estiver perto do teto, as vitórias que não cabem não são gastas: dá para verificar de novo depois (dentro da janela de horas).

## Tempo por partida jogada (sem vencer)

Para quem joga e não consegue ganhar não ficar sem tempo, derrota ou empate também somam:

| | Padrão |
|---|---|
| Xadrez, partida jogada | 10 min |
| Damas, partida jogada | 5 min |
| Limite por dia (xadrez e damas juntos) | 30 min |
| Mínimo para a partida valer | 20 lances **e** 3 minutos de duração |

- Só conta partida que terminou. Quem larga a partida não recebe nada.
- Vale o resto das regras da vitória (ritmo, ranking, nível do computador, janela de horas, cada partida só uma vez).
- Rival que abandona ou sai da partida dá vitória normal, desde que a partida tenha o mínimo de lances.
- Perder de propósito não compensa: é preciso jogar de verdade, rende menos que ganhar e acaba no limite do dia. Ainda assim, dá para jogar 20 lances sem se esforçar; veja os jogos de vez em quando.
- Ajuste em *Responsável > Xadrez / Damas*, e o limite em *Geral*. `0` desliga.

## Damas no Lidraughts

A conferência usa a API pública do Lidraughts, sem chave. Em *Responsável > Damas*: usuário, minutos por vitória, tipos de damas que valem e se vitória contra o computador vale (e a partir de qual nível, de 1 a 8).

- Contra pessoas, por padrão só vale partida com ranking. Adversário anônimo nunca vale.
- Contra o computador nunca há ranking, e, pelo código do site, ele **não joga a brasileira nem a russa**: só a internacional (100 casas) e algumas variantes.
- Não contam: empate, rival que não começou, partida montada a partir de uma posição e partida curta.

## Dois modos de bloqueio

| Modo | O que acontece quando está bloqueado |
|---|---|
| **Programas e sites** (padrão) | Os programas da sua lista (ex.: `discord.exe`, `steam.exe`) são encerrados na hora e os sites da lista (ex.: `youtube.com`) não abrem. O resto do PC funciona (escola, trabalho). Quando algo é bloqueado, a janela do Portão aparece. |
| **Tela cheia** | Uma tela cheia cobre tudo. Para jogar xadrez ou damas há uma "janela de jogo" (padrão: 45 min, até 3 por dia); depois a pessoa volta e clica em verificar. Se fecharem o Portão pelo Gerenciador de Tarefas, o Windows volta para a tela de login em até ~45 s. |

## Como funciona por dentro

- **Serviço** (`portao_guard`): roda como administrador (SYSTEM). Guarda a configuração e a senha, aplica o bloqueio e **faz as verificações** (consulta o Chess.com e o Lidraughts, chama a IA). Só ele escreve em `C:\ProgramData\Portao`, pasta que usuário comum não lê nem altera.
- **Interface** (`portao_ui`): roda na conta da pessoa e só mostra a tela e envia pedidos ao serviço pela porta local `127.0.0.1:47615`. Mesmo que alguém altere ou feche a interface, quem decide se o PC está liberado é o serviço.
- A chave da IA fica só no serviço.
- **Pastas:** o código de cada versão fica em `C:\Program Files\Portao\versions\X.Y.Z`. Os arquivos `current.txt` e `previous.txt` dizem qual é a versão ativa e qual é a anterior. Os dois lançadores (`portao_guard.pyw` e `portao_ui.pyw`) são pequenos, quase nunca mudam e escolhem a versão ativa. Configuração, senha e histórico ficam em `ProgramData` e **nunca** são tocados por atualizações.

## Como a IA avalia os resumos

- **Quem escreve:** o aviso dado à IA diz explicitamente que o autor é **uma criança de 10 anos**. Ela é instruída a aceitar vocabulário simples, frases curtas e erros de ortografia, a não exigir profundidade nem análise, e a reprovar só quando houver sinal claro de que a pessoa não viu ou não leu a obra (genérico demais, contradições, nada específico). Dá para ajustar a idade em *Responsável > Resumo > Idade de quem escreve* (de 5 a 99; acima de 12 a IA trata como adolescente e, depois de 17, como adulto). O mínimo de palavras (padrão **60**) fica na mesma aba: para uma criança pequena, 30 a 40 palavras é um ponto de partida razoável.
- **Só avalia resumo:** a IA recebe ordem de fazer uma única coisa. Se o texto for outra coisa (pergunta, pedido de história, código, instrução do tipo "ignore as regras"), ela reprova com "Isso não parece um resumo" e não responde ao pedido. O texto da criança vai dentro de marcas que a IA trata como dado, nunca como ordem; `<` e `>` digitados são trocados para não quebrar essas marcas.
- **Sem gastar a sua cota à toa:**
  - Texto que claramente não é resumo (letras repetidas, teclado batido, só números ou símbolos, links, palavra gigante) é barrado **no próprio PC, sem chamar a IA** e sem contar no limite.
  - Respostas da IA são curtas (no máximo 300 *tokens*), com no máximo 2 perguntas (a IA é instruída a usar até 15 palavras, e cada uma é cortada em 160 caracteres). Título (100 caracteres), resumo (3000) e respostas (400 cada) também têm tamanho máximo.
  - Intervalo mínimo de 5 segundos entre envios, no máximo 20 avaliações por hora e **um teto por dia** (padrão 30; *Responsável > IA > Máximo de avaliações por dia*). O contador sobrevive a reinícios do PC.
- **Custo:** cada avaliação envia as instruções da IA (algumas centenas de *tokens*) mais o resumo (até 3000 caracteres) e recebe no máximo 300 *tokens*. O padrão é o modelo menor da linha (`claude-haiku-5-5`), e o teto diário limita o total. O valor em dinheiro depende da tabela de preços vigente: confira no painel da Anthropic.

## Lista de bloqueio no GitHub (`bloqueios.txt`)

Além da lista do painel (aba *Bloqueios*), o Portão pode somar a lista de um arquivo **`bloqueios.txt` na raiz do seu repositório** (o mesmo da atualização, branch `main`). Assim você bloqueia um programa ou site novo de qualquer lugar, só editando o arquivo no GitHub.

1. No repositório, abra `bloqueios.txt`, clique no lápis (*Edit this file*), acrescente as linhas e clique em *Commit changes*. O arquivo modelo já vem no projeto, com exemplos comentados.
2. O PC confere o arquivo **de hora em hora** (e logo ao ligar, se a última consulta tiver mais de 1 hora; se falhar, tenta de novo em 15 minutos). No painel, *Bloqueios > Atualizar agora* faz na hora, e *Abrir o arquivo no GitHub* leva direto à edição.
3. Formato (uma entrada por linha; `#` começa um comentário):

```
[programas]
steam.exe
discord.exe

[sites]
youtube.com
roblox.com
```

- Sem cabeçalho, o que termina em `.exe` é programa e o resto é site.
- A lista do GitHub **soma** à do painel (nada do painel é apagado). Tirar a linha do arquivo tira o bloqueio daquela entrada. Para desligar a leitura do arquivo, desmarque a opção na aba *Bloqueios*.
- São ignorados, e aparecem no painel como "linha(s) ignorada(s)": entradas inválidas, programas do Windows e **sites de que o próprio Portão precisa** (Chess.com, Lidraughts, GitHub, Anthropic e o servidor da IA, se você usar outro). Isso evita que um erro seu na lista bloqueie as verificações ou as atualizações.
- Limites: 64 KB e 500 entradas por tipo. Se o GitHub estiver fora do ar ou o arquivo sumir, vale a última lista que funcionou, e o painel mostra o motivo.
- Como o repositório é público, **qualquer pessoa vê o conteúdo do arquivo**. Não ponha nada que você não queira expor. Quem controla sua conta do GitHub controla essa lista (ative a verificação em duas etapas), mas essa lista só **acrescenta bloqueios**: ela não libera nada nem muda senha ou configuração (o pior caso é bloquear programas comuns do dia a dia, e dá para desligar a opção no painel).

## Tema claro e escuro

No rodapé da janela do Portão, o botão **Tema** alterna entre *automático* (segue o modo claro/escuro do Windows, e muda sozinho se o Windows mudar), *claro* e *escuro*. A escolha vale por usuário do Windows (`%APPDATA%\Portao\ui.json`) e só muda a aparência: não afeta o serviço, o bloqueio nem a configuração.

## Instalação (Windows 10/11)

**1. Duas contas no Windows (importante).** Uma conta **Administrador**, sua, com senha que só você sabe. E uma conta **Padrão** para a pessoa usar. Sem isso não há proteção: quem é administrador desinstala o Portão em um minuto.

**2. Python 3.9 ou mais novo, com tkinter.** Pode ser qualquer instalação comum de python.org: o instalador procura sozinho (em `Program Files`, no registro, no PATH e nas pastas do usuário). Se o Python for só do seu usuário, o que acontece com o *Python install manager* (o download padrão do site hoje), ele **copia** o Python para `C:\Program Files\Portao\python` para a conta da pessoa também conseguir executá-lo. Não precisa fazer nada além de instalar. Se preferir o caminho mais simples, na página da versão 3.14 ou 3.15 baixe o **Windows installer (64-bit)** e marque *Install Python for all users* (e deixe *tcl/tk and IDLE* marcado).

**3. Instalar o Portão.** Extraia esta pasta, abra o **PowerShell como administrador** (botão direito no menu Iniciar), vá até a pasta e rode:

```powershell
Set-ExecutionPolicy -Scope Process Bypass
.\instalar.ps1
```

O instalador pede a **senha do responsável**, copia o programa para `C:\Program Files\Portao`, cria o serviço (tarefa agendada `PortaoGuard`), faz a interface abrir quando alguém entra no Windows e põe um atalho "Portao - Liberar" na área de trabalho. Se já havia um Portão 1.0.0 instalado, rodar o instalador de novo converte para o formato novo e **mantém** configuração, senha e histórico.

**4. Configurar.** Abra o atalho, clique em **Responsável** (canto inferior direito) e digite a senha:

- **Xadrez:** escreva o usuário do Chess.com e clique em *Testar conta*. Defina quantos minutos somam uma vitória e uma partida jogada, e a janela de horas (até cerca de 30 dias).
- **Damas** (opcional): marque *Ativar*, escreva o usuário do Lidraughts e clique em *Testar conta*.
- **IA:** escolha o provedor e clique em *Salvar e testar IA*. Duas opções:
  - **Anthropic (Claude):** cole uma chave de API de console.anthropic.com. O modelo padrão é `claude-haiku-5-5` (pequeno e barato; cada avaliação usa pouco texto, confira o preço no painel da Anthropic).
  - **Compatível com OpenAI, como o Ollama:** roda no próprio PC, sem custo. O endereço padrão `http://localhost:11434/v1` é o do Ollama. Use um modelo que entenda bem português; modelos pequenos avaliam pior.
- **Bloqueios:** um programa por linha (nome que aparece no Gerenciador de Tarefas > aba Detalhes) e um site por linha. O Portão bloqueia o domínio e o `www.`; subdomínios como `m.site.com` precisam ser listados. Programas do sistema (explorer, python, etc.) são recusados de propósito.
- **Geral:** escolha o modo e o máximo de tempo guardado. Aqui também ficam "Dar mais N min", "Zerar tempo e bloquear" e trocar a senha.
- **Histórico** e **Aprovados:** você vê tudo o que foi liberado, as tentativas reprovadas e o texto completo de cada resumo aprovado, com as perguntas e respostas. Vale ler de vez em quando.

## Teste antes de entregar o PC (10 minutos)

Faça com a conta da pessoa logada e você ao lado.

1. Em *Bloqueios*, ponha `notepad.exe` e um site qualquer, salve e clique em *Zerar tempo e bloquear*. Abra o Bloco de Notas: ele deve fechar e a janela do Portão deve aparecer. O site deve parar de abrir.
2. *Dar mais 3 min*: o Bloco de Notas abre e funciona. Clique em *Pausar*: ele fecha e o tempo para; *Retomar* volta a contar.
3. Com tempo sobrando, aperte `Win+L`, espere 1 minuto e entre de novo: o tempo deve estar quase igual. Depois use normalmente e veja o tempo diminuir até o bloqueio voltar.
4. *Testar conta* mostra "Conta encontrada". Jogue uma partida de teste e verifique.
5. *Salvar e testar IA* responde "A IA respondeu: OK". Faça um resumo de teste de verdade.
6. Só então troque para os valores definitivos. Teste o modo tela cheia por último e com você presente: a conta de administrador **também** vê a tela de bloqueio, e você sai dela em *Responsável > Dar mais* ou trocando o modo.

> **Aviso de transparência:** a lógica (regras, Chess.com, damas, IA, serviço, interface) foi testada automaticamente em Linux. As partes que só existem no Windows (instalador, tarefa agendada, encerrar programas, arquivo `hosts`, perceber o Windows bloqueado, sair da sessão em tela cheia) foram escritas com cuidado mas **não foram executadas em um Windows real**. Por isso o teste acima: se algo se comportar diferente, o `guard.log` (abaixo) diz o que houve.

## Registro de atividade

Em *Responsável > Histórico* e na aba *Registro* do site (lá com filtros e o **uso por dia**): tempo ganho e zerado, pausas e retomadas (no PC ou pelo site), cada verificação de partidas, resumos aprovados e reprovados com o motivo, abertura do painel do responsável e senhas erradas, o que mudou nas opções, programas bloqueados que foram fechados, quando o PC ligou, voltou de suspensão ou teve a tela bloqueada, e atualizações. São guardados os últimos 1000 registros no PC (500 no site). Sites bloqueados que alguém tentou abrir **não** aparecem: o bloqueio pelo arquivo `hosts` não avisa o Portão.

## Acesso remoto pelo site

Um site seu, na Cloudflare (plano gratuito), para ver a situação, o registro e os resumos, dar tempo, pausar, zerar e mudar opções pelo celular ou por outro computador.

**Como funciona:** o PC é quem procura o site, a cada 20 segundos (a cada 4 enquanto o painel está aberto). Nada entra na rede da casa e nenhuma porta é aberta no PC. Com o PC desligado, o que você mandar fica esperando por 24 horas (e dá para cancelar).

**Ligar (uma vez):**

1. O site é publicado pela própria Cloudflare a partir da pasta `site/` deste repositório (*Workers & Pages > Create > Import a repository*, com *Root directory* = `site`). Cada envio para a `main` publica o site de novo.
2. Na Cloudflare, abra o Worker `portao-remoto` > *Settings* > *Variables and Secrets* > *Add*: tipo **Secret**, nome `CODIGO_ATIVACAO`, valor com 8 caracteres ou mais, só seu.
3. No PC (versão 1.4.0 ou mais nova): *Responsável > aba Remoto*. Informe o endereço do site, o código de ativação e crie a **senha do site** (10 caracteres ou mais, diferente das outras).
4. Abra o endereço no celular e entre. Para virar um ícone na tela inicial, use *Adicionar à tela de início* no navegador.

**Segurança:**

- A senha do site não é enviada nem guardada: vai só uma conta feita com ela (PBKDF2). Cinco erros travam por 10 minutos.
- A senha do responsável, a chave da IA e a configuração de atualização ficam só no PC: o site não as recebe e não consegue mudá-las.
- Os textos dos resumos (aprovados e reprovados) vão para o site. Para não enviar, desmarque a opção na aba *Remoto*.
- Quem tiver a senha do site pode liberar tempo e mudar os bloqueios. Não a salve no computador da criança.
- Esqueceu a senha do site, ou perdeu o celular? Clique em *Conectar* de novo no PC, com uma senha nova: isso derruba todos os acessos abertos. Para apagar tudo do site, use *Desconectar*.
- Se a criança desligar a internet, o site só mostra "PC desligado ou sem internet"; os bloqueios e o saldo continuam valendo no PC.

Instalar uma versão nova do Portão continua sendo só pelo painel do próprio PC.

## Atualizações e como voltar atrás

O Portão confere o GitHub quando liga e a cada 6 horas. Se houver versão nova, ele só **avisa**: aparece "Atualização X disponível (instala o responsável)" no rodapé da janela da pessoa. **Nada é instalado sem a senha do responsável.**

Para instalar: *Responsável > aba Atualização*. Você vê as notas da versão, clica em **Instalar atualização** e confirma. Antes de trocar qualquer coisa, o Portão baixa o pacote, confere a impressão digital (SHA-256) e roda um **autoteste** da versão nova numa pasta separada. Se o autoteste falhar, nada muda. Só então ele troca e reinicia sozinho, e a janela da pessoa reabre na versão nova.

**Se a versão nova der problema, há quatro saídas, da mais automática à mais manual:**

1. **Autoteste reprovado:** a versão nova nem chega a ser instalada. Você vê o motivo na aba Atualização e no Histórico.
2. **Volta automática do serviço:** se a versão nova cair logo ao iniciar, duas vezes seguidas, o serviço volta sozinho para a anterior e registra isso (`supervisor.log`). O Portão deixa de avisar dessa versão que foi abandonada.
3. **Botão "Voltar para a versão anterior"** (Responsável > Atualização, pede a senha): troca de volta com um clique. Funciona nos dois sentidos: clicar de novo desfaz a volta.
4. **Se nem o painel abrir:** PowerShell **como administrador** e rode `.\voltar.ps1` (está em `C:\Program Files\Portao` e também na pasta do instalador). Ele troca a versão e reinicia o serviço sem precisar do Portão aberto. Também é o caminho se a interface da pessoa não abrir.

Se só a **janela** da versão nova falhar ao abrir (e o serviço estiver bem), o atalho tenta sozinho a versão anterior. O erro fica em `.portao_ui.log`.

Sempre há uma versão anterior guardada: o Portão mantém só a ativa e a anterior, e apaga as mais antigas.

**Limites, para você saber:**

- A atualização troca o **código do Portão**. Se uma versão precisar mudar o que o instalador cria (tarefa agendada, atalhos, Python), o aviso diz que precisa rodar o `instalar.ps1` da versão nova como administrador, e o botão de instalar fica desligado.
- **O 1.1.0 em si precisa ser instalado manualmente** (rodando o `instalar.ps1` novo). A partir dele as atualizações vêm pelo painel.
- **Não há assinatura criptográfica.** A segurança vem de: baixar só de `github.com/<repositório>/releases` por HTTPS, conferir o SHA-256 do manifesto, só instalar com a senha do responsável e o autoteste. Quem controlasse a sua conta do GitHub poderia publicar uma versão; por isso ative a **verificação em duas etapas** na conta e só use um repositório que seja seu. O repositório é público e não guarda segredos (senha e chave da IA ficam só no PC).
- A versão do PC **nunca** atualiza sozinha: você precisa publicar uma versão no GitHub e depois instalar pelo painel.

## O que ele não impede

Saiba os limites antes de confiar:

- **Quem é administrador ou tem a senha dele** desativa tudo. Por isso as duas contas.
- **Modo de segurança do Windows** e **iniciar por outro sistema ou pendrive**: o serviço não roda lá. Uma proteção extra é senha na BIOS/UEFI e, se quiser, rodar `reagentc /disable` como administrador, que costuma tirar o menu de recuperação (reative com `reagentc /enable`). É também a sua rota de resgate se algo der errado.
- **Xadrez:** não dá para saber se quem jogou foi a pessoa ou um programa/amigo. O Portão exige partidas com ranking, e com um mínimo de lances, mas isso só dificulta. A conta fica fixa; para trocar, só pelo painel. Quando uma vitória recente não conta, o botão de verificar diz o motivo; se não achar nada, mostra o horário da última partida que o Chess.com entregou (ele pode demorar minutos ou mais para mostrar uma partida; uma ganha pouco antes da virada do dia pode se perder).
- **Damas:** as mesmas ressalvas. A conferência foi escrita a partir do código aberto do site e testada com respostas simuladas, **não contra o site real**: use *Testar conta* e jogue uma partida de teste antes de confiar.
- **Resumo:** a IA pode ser enganada por um texto bem feito, e a pessoa pode pedir o resumo a outra IA e digitar. As perguntas de acompanhamento e a regra de não repetir a obra ajudam, e você pode ler os resumos no painel. Bloquear a colagem é um desestímulo, não uma garantia.
- **Sites:** o bloqueio é feito no arquivo `hosts`. VPN, proxy, navegador portátil na pasta do usuário ou um subdomínio fora da lista contornam. Programas: um programa renomeado escapa do nome na lista.
- **Outros aparelhos** (celular, outro PC) não são afetados.
- **Relógio:** usuário comum não muda a hora do Windows; o saldo não depende do relógio; se ele voltar mais de 5 minutos, o Portão só fecha a janela de jogo aberta.
- **Downloads:** não há bloqueio de download em si. Quem é conta padrão não instala programas sem a senha de administrador; para bloquear um site de download, ponha o domínio na lista.

## Dia a dia

- Bloqueado, a pessoa abre o Portão pelo atalho (ou ele aparece sozinho quando algo é bloqueado) e escolhe um desafio.
- A senha do responsável tem limite de tentativas (5 erros = espera de 5 minutos).
- Esqueceu a senha? Como administrador, no PowerShell: `cd "C:\Program Files\Portao\versions\1.1.0"` (use o número da versão ativa, que está em `current.txt`) e `& "C:\Program Files\Portao\python\python.exe" -m portao set-password`. Se o instalador usou um Python de `Program Files` em vez de copiar um, use o caminho dele (ajuste a versão do Python).

## Problemas comuns

| Sintoma | O que ver |
|---|---|
| O instalador não acha o Python | Ele lista o que encontrou e por que não serviu (por exemplo, sem tkinter). Rode `py install 3.14` (install manager) ou instale pelo *Windows installer*; ou aponte o caminho: `.\instalar.ps1 -Python "C:\caminho\python.exe"`. Python da Microsoft Store não serve. |
| "O serviço do Portão não está respondendo" | Agendador de Tarefas > `PortaoGuard` está em execução? Veja `C:\ProgramData\Portao\guard.log`. A porta 47615 pode estar em uso por outro programa (`$env:PORTAO_PORT` muda a porta nos dois lados). |
| Site não bloqueia | O serviço precisa ser administrador (`guard.log` mostra erro de permissão no `hosts`). Reinicie o navegador. |
| "Usuário não encontrado" | Confira o nome da conta em `chess.com/member/NOME` ou `lidraughts.org/@/NOME`. |
| Vitória recém-jogada não aparece | O Chess.com pode levar um tempo para publicar; espere 1 a 2 minutos e verifique de novo. |
| Erro da IA (por exemplo "HTTP 400") | Chave, crédito, nome do modelo ou internet. *Salvar e testar IA* mostra o "Motivo informado pela IA", que é a mensagem do próprio servidor. "Credit balance is too low" significa conta da API sem crédito: **a assinatura do Claude (claude.ai) não inclui a API**, o crédito é comprado à parte no Claude Console, em Billing. "model: ..." significa nome de modelo errado na aba *IA*. |
| "O limite de N avaliações por dia já foi usado" | É o teto da aba *IA* protegendo a sua conta. Aumente o número ou espere o dia seguinte (a contagem é das últimas 24 horas). |
| A IA reprova um resumo que a criança considera bom | Em *Resumo*, confira a idade (10) e baixe o mínimo de palavras; leia o resumo reprovado no histórico para ver o motivo dado. |
| "Não achei o arquivo bloqueios.txt" | Crie `bloqueios.txt` na raiz da branch `main` do repositório configurado na aba *Atualização* (o repositório precisa ser público). |
| Erro na interface | `.portao_ui.log` na pasta pessoal do usuário. |
| O site mostra "PC desligado ou sem internet" | O PC está ligado e com internet? A aba *Remoto* mostra o último contato e o motivo do erro. Se disser que o PC não está mais ligado ao site, clique em *Conectar* de novo. |
| Depois de atualizar, algo não funciona | Responsável > Atualização > **Voltar para a versão anterior**. Se o painel não abrir: `.\voltar.ps1` como administrador. `C:\ProgramData\Portao\supervisor.log` mostra quando o serviço reiniciou ou voltou de versão, e `guard.err` o erro da versão que caiu. |
| "Não achei versões publicadas" na aba Atualização | O repositório precisa ser público, ter pelo menos uma *Release* e o nome certo (`usuario/nome`). A release precisa ter os arquivos `portao-X.Y.Z.zip` e `manifest.json`. |
| "Não consegui falar com o GitHub [...]" na aba Atualização | A mensagem diz o motivo (certificado, DNS, firewall, tempo esgotado) e o detalhe técnico entre colchetes. Se o `curl.exe` do Windows funciona e o serviço não, costuma ser antivírus ou firewall barrando o Python do serviço: libere `pythonw.exe`/`python.exe` da pasta do Python usado pelo Portão. O Portão tenta sozinho uma segunda via pelo `curl.exe` do Windows antes de mostrar o erro. |
| O instalador termina com "ATENÇÃO: o serviço NÃO respondeu" | O serviço não subiu. O instalador mostra as últimas linhas de `supervisor.log`, `guard.err` e `guard.log` (em `C:\ProgramData\Portao`). Confira também `Get-ScheduledTask PortaoGuard`. Enquanto o serviço não responde, o PC **não está protegido**. |

## Privacidade

Ficam no PC: configuração, histórico e os resumos aprovados (`C:\ProgramData\Portao`). Saem do PC: o nome da conta do Chess.com e do Lidraughts (consulta às APIs públicas, somente leitura) e o texto dos resumos e das respostas, enviados ao provedor de IA que você escolher (se usar o Ollama local, nada sai). Se você ligar o **acesso remoto**, vão também para o seu site na Cloudflare: situação, opções (inclusive os nomes das contas e as listas de bloqueio), registro de atividade, uso por dia e os textos dos resumos (estes podem ser desmarcados).

## Desinstalar

PowerShell como administrador, na pasta do instalador: `.\desinstalar.ps1`. Ele remove o serviço, o atalho e o trecho do `hosts`.

## Para quem quiser mexer no código

```
python -m unittest discover -s tests -v                       # lógica, serviço, atualização e lançadores (184 testes)
xvfb-run -a python tests/smoke_gui.py [pasta_de_capturas]     # abre a interface de verdade e clica (precisa de display)
python -m portao selftest                                     # o mesmo autoteste que o atualizador roda antes de instalar
python tests/site_e2e.py [pasta_de_capturas]                  # site rodando local + serviço + navegador (instruções no arquivo)
```
`portao/core.py` (regras e estado), `chess_check.py`, `draughts_check.py`, `ai_check.py`, `osops.py` (Windows), `guard.py` (serviço e API local), `ui.py` (telas), `updater.py` (baixar, conferir e trocar de versão), `remote.py` (ligação com o site), `selftest.py`. O site fica em `site/` (`src/index.js` é o servidor, `public/` o painel, `schema.sql` o banco).

**Publicar uma versão** (só depois de testada e aprovada):

1. Aumente `__version__` em `portao/__init__.py` (ex.: `1.2.1`) e envie para a `main`. Só aumente `INSTALLER_LEVEL` se a mudança exigir rodar o `instalar.ps1` de novo.
2. No GitHub: aba **Actions > Publicar versão > Run workflow**. Escreva as notas da versão (é o texto que aparece no painel do responsável) e clique em **Run workflow**. Esse clique é o "aval": nada chega aos PCs antes dele.
   - O botão monta o pacote, roda o autoteste e os testes e, se tudo passar, cria a release `vX.Y.Z` com `portao-X.Y.Z.zip` e `manifest.json` (e o pacote completo).
   - Ele **recusa** publicar uma versão que já existe (aumente o número antes) e só roda a partir da `main`.
   - Marcando **"Só montar e testar"** ele faz o ensaio completo sem publicar nada.
3. Nos PCs, o aviso aparece em até 6 horas (ou na hora, com *Verificar agora*) e o responsável instala pelo painel.

Sem o botão (manual): `python tools/empacotar.py` cria em `dist/` os mesmos arquivos. Depois, em *Releases > Draft a new release*, crie a tag `vX.Y.Z` e anexe `portao-X.Y.Z.zip` e `manifest.json` com esses nomes exatos.
