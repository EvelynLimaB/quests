# Quests para Home Assistant

Integração que transforma as Quests em algo automático: todas as pessoas com usuário ativo
no Home Assistant participam sozinhas (usuário novo entra e ganha listas, moedas e painel sem
configurar nada) e você só escolhe **onde ficam as listas** (no próprio Home Assistant ou no
seu CalDAV) e o aparelho de notificação de cada uma. O resto é gerado sozinho — listas,
moedas, serviços, painel e card.

## O que você precisa

- Home Assistant 2026.12 ou mais novo.
- Usuários do HA para cada pessoa que participa (o nome do usuário é o nome que aparece nas
  quests).
- Opcional: uma integração CalDAV já configurada no HA (ex.: Radicale).
- Opcional: o app do Home Assistant no celular de cada pessoa (as notificações são detectadas
  sozinhas pelo serviço `mobile_app_<slug>*`).
- Opcional: **Tailscale** (ou outro acesso HTTPS/HTTP) no Home Assistant de cada casa, só para
  o recurso de **amigas** (mandar quests de um Home Assistant para o de outra pessoa).

## Instalar

**Pelo HACS (repositório customizado):**

1. HACS → três pontos → **Custom repositories**.
2. `https://github.com/EvelynLimaB/quests`, categoria **Integration**.
3. Instalar e reiniciar o Home Assistant.
4. **Configurações → Dispositivos e serviços → Adicionar integração → Quests**.

**Ou manual:** copie a pasta `custom_components/quests` para
`<config>/custom_components/quests` do Home Assistant e reinicie.

Depois de adicionar a integração:

1. Escolha o backend, o **nome das moedas** (padrão "moedas"; ex.: "Puppy Points") e, para
   cada pessoa que já existe no HA, o aparelho de notificação (pode deixar em Automático ou
   Desligado e mudar depois):
   - **Listas locais do Home Assistant (automático)**: cria as listas `Quests - Nome`,
     `Mimos - Nome` e `Mural` dentro do HA.
   - **CalDAV: <seu servidor>**: cria as coleções `quests_<slug>`, `mimos_<slug>` e
     `quests_mural` no seu CalDAV (e recarrega a integração CalDAV para encontrá-las).
2. Pronto. O painel **Quests** aparece na barra lateral em `/quests/quests`.

As opções (backend e aparelho de cada pessoa) podem ser alteradas depois em **Configurar** na
própria integração; a entry recarrega sozinha.

## O que é criado

- **Participantes**: todos os usuários ativos do Home Assistant entram sozinhos. Quando alguém
  novo é criado (ou removido/desativado), a integração recarrega, cria as listas, o sensor de
  moedas e a seção dessa pessoa no painel, sem precisar mexer em opções.
- **Notificações**: na configuração (e em **Configurar**) você escolhe o aparelho do app Home
  Assistant de cada pessoa. Em "Automático" a integração tenta detectar pelo nome do usuário
  (`mobile_app_<slug>_*`); se o aparelho tiver outro nome, escolha na lista. Também dá para
  deixar "Desligado". Quando um aparelho novo é registrado, a integração recarrega sozinha e
  passa a usá-lo.
- **Listas**: `todo.quests_<slug>`, `todo.mimos_<slug>` e `todo.mural` (local ou CalDAV).
- **Moedas**: `sensor.quests_<slug>_moedas`. O nome exibido é escolhido na configuração
  (padrão "moedas"; ex.: "Puppy Points") e aparece no painel, nos formulários, no sensor e
  nas notificações.
- **Serviços** `quests.*`:
  - `enviar` — cria uma quest para uma pessoa ou para o Mural (`texto`, `para`, `moedas`,
    `mimo`, `prazo`, `repetir` = `diaria`, `semanal` ou `mensal`).
  - `concluir` — marca como concluída (só a dona da lista; qualquer pessoa no Mural).
  - `editar` — só quem enviou; edita texto, prazo, moedas, mimo e repetição.
  - `apagar` — só quem enviou.
  - `aprovar` / `recusar` — só quem enviou, quando a quest tem recompensa ou repetição e foi
    concluída. Aprovar paga moedas, cria o mimo na lista da pessoa, registra no histórico,
    remove a quest e recria a próxima ocorrência (com o prazo avançado) se ela repete.
  - `resgatar_mimo` — só a dona do mimo.
  - `dar_bonus` — moedas e/ou mimo direto para outra pessoa, sem quest.
  - `gerar_convite`, `revogar_convite`, `listar_amigas`, `adicionar_amiga`, `remover_amiga`
    — convite de amiga e lista de amigas (ver **Amigas** abaixo).
  - `enviar_amiga` — manda uma quest para o Home Assistant de uma amiga (`amiga`, `texto`,
    `moedas`, `mimo`, `prazo`, `repetir`).
  - `pedir_amiga` — pede amizade pelo endereço da outra casa na tailnet (`endereco`,
    `retorno` = o seu endereço na tailnet); `aceitar_pedido` / `recusar_pedido` — responde
    a um pedido pendente (`pedido` = id).
  - `configurar_tailscale` — salva o token da API do Tailscale, a URL da LocalAPI e as
    portas a testar (`token`, `portas`, `limpar_token`, `localapi`, `limpar_localapi`);
    `buscar_amigas` — lista os HAs com Quests na tailnet (`retorno` = o seu endereço)
    para pedir amizade com um clique.
- **Histórico**: `sensor.quests_historico` (estado = quantas entregas aprovadas estão
  guardadas; atributo `entregas` com as últimas 20, ex.: `22/12 22:34 — Comida 9: Lara → Eve
  (+5 Puppy Points, mimo: pirulito)`), persistido em `.storage/quests_historico` e mostrado no
  card **Últimas entregas** do painel.
- **Painel** `/quests/quests` (arquivo `/config/quests-painel.yaml`, gerado; não editar à mão)
  com formulário de nova quest (incluindo **Repetir**), formulário de recompensa sem quest,
  placar de moedas, listas de cada pessoa, Mural, **Amigas** e histórico. Os mimos de cada
  pessoa só aparecem para ela.
- **Card** `/config/www/quests-integracao-card.js`, registrado como recurso Lovelace, com os
  cartões `custom:quests-integracao-list`, `custom:quests-integracao-form` e
  `custom:quests-integracao-amigas`. A lista ordena por prazo (mais próximo primeiro) e
  destaca quests atrasadas em vermelho.
- **Notificações**: quando uma quest nova é enviada, a pessoa recebe uma notificação com o
  botão **Concluir**; ao concluir, quem enviou recebe **Aprovar** / **Recusar**; ao aprovar com
  mimo, a dona recebe um botão **Resgatar mimo**.

## Permissões

Toda ação é conferida no backend pelo usuário autenticado (`context.user_id`), não só no card:

- concluir: dona da lista (ou qualquer pessoa, no Mural);
- editar, apagar, aprovar, recusar: só quem enviou (`De: <Nome>` na descrição do item);
- resgatar mimo: só a dona;
- quests recebidas de uma amiga (marcadas com `amiga: 1` na descrição): a dona da lista
  conclui, aprova, recusa, edita e apaga, porque o remetente não é usuário local.

## Amigas (outro Home Assistant)

Dá para mandar uma quest para o Home Assistant de outra pessoa (outra casa, outro banco de
dados). Cada instância continua com as suas listas, moedas, histórico e notificações; o que
atravessa é só a quest.

### Jeito mais fácil: pedido de amizade pela tailnet (0.4.0)

As duas casas precisam se enxergar no Tailscale (mesma tailnet ou nó compartilhado).

**Busca automática:** em **Busca automática na tailnet**, ajuste as portas a testar (padrão
`8123,8085`) e clique em **Buscar HAs na tailnet**. O Quests lista os nós ativos (fora
celulares), manda um "ping" de descoberta (`{"v":1,"tipo":"info"}` em
`/api/webhook/quests_amiga_pedido`, sem efeito colateral) nas portas escolhidas e mostra os
HAs com Quests encontrados com o botão **Pedir amizade**. Não precisa decorar endereço nem
trocar códigos.

A lista de nós vem, em ordem, de:

1. **LocalAPI do Tailscale (sem token):** tenta `GET /localapi/v0/status` em
   `http://100.100.100.100`, `http://127.0.0.1:41112`, na URL configurada em
   `configurar_tailscale(localapi=...)` e nos sockets locais
   (`/run/tailscale/tailscaled.sock`, `/var/run/tailscale/tailscaled.sock`,
   `/var/run/tailscaled.socket`). Funciona quando o `tailscaled` está acessível de dentro do
   HA (mesmo host/namespace, socket montado ou um proxy local no host). Em HAOS com o
   Tailscale rodando só no host/VM separada, a LocalAPI não é alcançável e cai no passo 2.
2. **Token da API do Tailscale (opcional):** cole um token (admin.tailscale.com → Settings →
   Keys; fica guardado só no seu HA e pode ser apagado no botão **Esquecer token**). Usa
   `GET https://api.tailscale.com/api/v2/tailnet/-/devices`.
3. Sem LocalAPI nem token: erro amigável pedindo o token ou o endereço manual.

**Sem token (manual):**

1. No painel Quests → **Amigas**, no campo **"Endereço deste Home Assistant na tailnet"**, deixe
   o seu endereço que a outra casa alcança (ex.: `http://pc-eve:8123` ou
   `http://100.81.206.22:8123`).
2. Em **Adicionar amiga → Endereço da amiga**, digite o endereço da outra casa (ex.:
   `gotei13:8085` — o `http://` é opcional, a porta é a do HA dela) e clique em **Pedir
   amizade**. O seu HA chama `POST /api/webhook/quests_amiga_pedido` dela.
3. No HA dela, a integração cria um **pedido de amizade**: chega notificação (se houver
   aparelho configurado) e o painel mostra **Pedidos de amizade** com **Aceitar / Recusar**.
4. Ao **Aceitar**, o HA dela responde assinado (HMAC com o convite embutido no pedido) no
   webhook da sua casa: os dois lados se cadastram sozinhos, sem copiar código. O convite de
   quem aceitou vira o canal de volta (é a pessoa logada que aceitou).
5. Pronto: cada uma aparece em **Suas amigas** e já dá para enviar pelo formulário
   **Enviar quest para amiga**.

Pedidos não aceitos ficam numa lista de até 20; quem manda só é adicionado depois do aceite.
Aceitar um pedido é confiar naquele endereço/nome — confira o nome mostrado antes de aceitar.
Quem não tem acesso pela tailnet ainda pode usar o fluxo de convite `QST1...` abaixo.

### Fluxo por convite (continua funcionando)

1. **No HA da amiga** (painel Quests → **Amigas**): ela preenche o endereço deste HA na tailnet
   (ex.: `http://100.64.0.10:8123`, com o IP do Tailscale e a porta 8123), clica em **Gerar
   convite** e copia o código `QST1...`. O código funciona como uma senha: quem tiver o código
   pode mandar quests para ela. **Revogar** invalida o código na hora.
2. **No seu HA**: cole o código em **Adicionar amiga**. A amiga aparece na lista e no
   formulário **Enviar quest para amiga**.
3. Ao enviar, o seu HA chama o webhook do HA dela (em `/api/webhook/quests_<token>`) com
   assinatura HMAC-SHA256 e horário; o HA dela confere a assinatura, cria a quest na lista da
   dona do convite (`De: <SeuNome> (amiga) | amiga: 1`) e avisa pelo aparelho dela. A entrega é
   idempotente pelo id da mensagem.

Detalhes:

- **Rede**: as duas máquinas precisam se enxergar (ex.: as duas na mesma tailnet, ou a sua
  com acesso ao IP Tailscale dela). O endereço do convite é o que o seu HA vai chamar; teste
  abrindo esse endereço no navegador antes.
- **Recompensa**: moedas e mimo são pagos pela instância que recebe, na moeda e no histórico
  dela. O texto "(na moeda dela)" aparece no formulário para lembrar.
- **Aprovação**: como o remetente não é usuário local, a dona da lista conclui e aprova ou
  recusa (inclusive pelos botões da notificação). Ao aprovar, a quest paga moedas/mimo na casa
  dela e, se repetir, recria a próxima ocorrência localmente.
- **CalDAV compartilhado não é preciso**: cada casa pode usar listas locais ou o próprio
  CalDAV. Só o HA que recebe precisa do webhook (dependência `webhook`, já carregada pelo HA).
- O estado fica em `.storage/quests_amigas` (amigas, convites e ids recentes para não duplicar).

## Estrutura

```
custom_components/quests/
  __init__.py      setup, geração do painel, card e recurso
  config_flow.py   fluxo de configuração e opções
  listas.py        criação/resolução das listas (local_todo ou CalDAV)
  services.py      serviços quests.*, permissões e notificações
  amigas.py        convite, webhook de entrada e envio de quest para outra instância
  convites.py      codificação do convite e assinatura HMAC (só stdlib)
  sensor.py        sensores de moedas e do histórico
  quests-card.js   cartões do painel
  const.py, manifest.json, services.yaml, strings.json
```

## Desinstalar

Remova a integração em **Configurações → Dispositivos e serviços**. As listas locais criadas
(`Quests - Nome`, `Mimos - Nome`, `Mural`) e as coleções no CalDAV não são apagadas
automaticamente; apague-as se quiser. O arquivo `quests-painel.yaml`, o card em `www` e o
recurso Lovelace podem ser removidos à mão.
