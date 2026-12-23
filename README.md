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
- **Histórico**: `sensor.quests_historico` (estado = quantas entregas aprovadas estão
  guardadas; atributo `entregas` com as últimas 20, ex.: `22/12 22:34 — Comida 9: Lara → Eve
  (+5 Puppy Points, mimo: pirulito)`), persistido em `.storage/quests_historico` e mostrado no
  card **Últimas entregas** do painel.
- **Painel** `/quests/quests` (arquivo `/config/quests-painel.yaml`, gerado; não editar à mão)
  com formulário de nova quest (incluindo **Repetir**), formulário de recompensa sem quest,
  placar de moedas, listas de cada pessoa, Mural e histórico. Os mimos de cada pessoa só
  aparecem para ela.
- **Card** `/config/www/quests-integracao-card.js`, registrado como recurso Lovelace, com os
  cartões `custom:quests-integracao-list` e `custom:quests-integracao-form`. A lista ordena por
  prazo (mais próximo primeiro) e destaca quests atrasadas em vermelho.
- **Notificações**: quando uma quest nova é enviada, a pessoa recebe uma notificação com o
  botão **Concluir**; ao concluir, quem enviou recebe **Aprovar** / **Recusar**; ao aprovar com
  mimo, a dona recebe um botão **Resgatar mimo**.

## Permissões

Toda ação é conferida no backend pelo usuário autenticado (`context.user_id`), não só no card:

- concluir: dona da lista (ou qualquer pessoa, no Mural);
- editar, apagar, aprovar, recusar: só quem enviou (`De: <Nome>` na descrição do item);
- resgatar mimo: só a dona.

## Estrutura

```
custom_components/quests/
  __init__.py      setup, geração do painel, card e recurso
  config_flow.py   fluxo de configuração e opções
  listas.py        criação/resolução das listas (local_todo ou CalDAV)
  services.py      serviços quests.*, permissões e notificações
  sensor.py        sensores de moedas e do histórico
  quests-card.js   cartões do painel
  const.py, manifest.json, services.yaml, strings.json
```

## Desinstalar

Remova a integração em **Configurações → Dispositivos e serviços**. As listas locais criadas
(`Quests - Nome`, `Mimos - Nome`, `Mural`) e as coleções no CalDAV não são apagadas
automaticamente; apague-as se quiser. O arquivo `quests-painel.yaml`, o card em `www` e o
recurso Lovelace podem ser removidos à mão.
