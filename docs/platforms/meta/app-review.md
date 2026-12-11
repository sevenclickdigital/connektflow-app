# App Review da Meta: o que enviar, permissão por permissão

Para cada permissão e recurso que o app da Meta pede: o que o código faz com ela, o texto para colar no formulário do App Review e o roteiro da gravação de tela.

- **App:** Connekt Flow, App ID `4547728542177947`, portfólio empresarial `1575031336120607`.
- **Verificado em:** 30 de novembro de 2026, contra o código em `main`, o estado do app lido pelas ferramentas de desenvolvedor da Meta e o painel do app (developers.facebook.com).
- **Para quem é:** este é o arquivo de referência para qualquer pedido sobre as permissões, os recursos, os webhooks e a análise do app da Meta. Um agente que receba um pedido desses lê este arquivo antes de agir (a seção 8 diz como mexer no app) e o atualiza quando o estado mudar. `docs/platforms/api-approvals.md` é outra coisa: só a lista de caixas que o dono do projeto marca para acompanhar; não leva explicação.
- **Escopo:** tudo o que faz login pela Meta: Páginas do Facebook, Instagram (Login do Facebook), Threads, WhatsApp e Meta Ads.

Os blocos "Texto para enviar" estão em inglês porque os revisores da Meta leem em inglês; todo o resto está em português. Os nomes dos botões aparecem como a interface em inglês mostra, com o rótulo em português entre parênteses, porque a Meta recomenda gravar com a interface em inglês.

## 1. Situação do app

| Item | Estado |
|---|---|
| Modo do app | **Ao vivo** (lido em 30/11/2026). Sem acesso avançado, as permissões só funcionam para quem tem papel no app. Antes de gravar, confirme que o diálogo de login mostra a lista completa de permissões para a conta usada; se não mostrar, volte o app para Desenvolvimento até a aprovação |
| Envio de App Review | Existe um rascunho (`4547728542177947` → Análise do app), **não enviado**, com 28 itens: as 27 permissões deste guia, incluindo `instagram_manage_contents` e `threads_delete`, mais o Marketing API Access Tier. Nenhum envio anterior no histórico. Nenhum recurso da seção 6 está no rascunho |
| Acesso avançado | Nenhum concedido ainda |
| Verificação da empresa | Aprovada |
| Política de privacidade / termos | `https://connektflow.com.br/privacidade/`, `https://connektflow.com.br/termos/` |
| Exclusão de dados do usuário | Configurada: em Configurações do app → Básico, a *URL de callback para exclusão de dados* é `https://app.connektflow.com.br/data-deletion/` (responde 200) |
| Conformidade | Sem violações nem ações obrigatórias em aberto |
| Webhooks | Página: `feed`, `mention`, `messages`. Instagram: `comments`, `mentions`, `messages`. Conta do WhatsApp Business: `messages`, `account_update`. Threads: `replies` assinado (o campo `delete` existe e não está assinado; o código não o usa), visto no painel em 30/11/2026, em Casos de uso → *Acessar a API do Threads* → **Webhooks com o Threads**. Todos batem com o código |
| Servidor de produção | Conferido em 30/11/2026: o App ID e o App Secret do `.env.dokploy` são aceitos pela Meta, e `/webhooks/facebook/`, `/webhooks/whatsapp/` e `/webhooks/threads/` respondem ao desafio de verificação com os tokens desse arquivo e recusam (403) um token errado. `/webhooks/instagram_login/` recusa tudo porque o login direto do Instagram não é usado (`PLATFORM_INSTAGRAM_APP_ID` vazio); o Instagram entra pelo Login do Facebook e seus eventos chegam em `/webhooks/facebook/` |
| Chamadas por permissão | O painel (Casos de uso → Personalizar → Permissões e recursos) mostra a contagem de chamadas e o status **Pronto para teste** de cada permissão. Em 30/11/2026, no caso de uso do Instagram: `pages_read_engagement` 354,6 mil, `business_management` 246 mil, `ads_management` 102,6 mil, `instagram_basic` 76,3 mil, `instagram_manage_messages` 60,4 mil, `instagram_manage_comments` 20,4 mil, `instagram_manage_insights` 7 mil, `instagram_content_publish` 3,7 mil, `instagram_manage_contents` 626; no do Threads: `threads_basic` 7,1 mil, `threads_content_publish` 6. A ferramenta de desenvolvedor da Meta devolve 0 de 1 no teste de API das mesmas permissões: os dois números não medem a mesma coisa, e o que libera o botão de envio é o que o painel de Análise do app mostra em cada item |
| URIs de redirecionamento OAuth | Callbacks do Facebook, Instagram e Meta Ads registrados. O do Threads fica em Casos de uso → *Acessar a API do Threads* → **Configurações** e não foi lido |

## 2. O que falta para enviar

**A análise foi enviada em 02/12/2026 e aguarda a resposta da Meta.** O que segue é o registro de como o envio foi montado.

Lido no painel em 30/11/2026, em Análise do app → **Avançar** (tela *Enviar para a análise do app*). O envio não está bloqueado: o botão **Enviar para análise** fica desabilitado só até as cinco etapas da tela estarem concluídas. A ferramenta de desenvolvedor da Meta diz o contrário ("um envio anterior está em análise") e devolve 0 de 1 nas chamadas de teste; nos dois casos vale o painel.

| Etapa da tela | Estado |
|---|---|
| Verificação | Concluída |
| Configurações do app | Concluída |
| Uso permitido | Concluída em 02/12/2026: texto, vídeo e concordância em cada item |
| Tratamento de dados | Concluída em 02/12/2026 (respostas no passo 6, abaixo) |
| Instruções da análise | Concluída em 02/12/2026: plataforma **Site** (`https://app.connektflow.com.br/`), o texto da seção 4, "Facebook Login integrado: Sim" e o login do revisor (`meta@connektflow.com.br`, workspace "Minha marca", plano cortesia; a senha não pode ser trocada enquanto a análise durar) |

**Chamadas de teste** (Analisar → Teste): concluídas em todos os casos de uso (Threads, Páginas, Instagram, Messenger, WhatsApp) e em todas as permissões do Meta Ads. Faltam a de `threads_delete` (0 de 1, adicionada em 01/12/2026) e o **Marketing API Access Tier: 349 de 500 chamadas**, com pelo menos 85% de sucesso. Cada teste vale 30 dias e leva até 24 horas para aparecer.

O que cada item de *Uso permitido* pede: a descrição de uso (os blocos "Texto para enviar" da seção 5), o screencast, a confirmação das chamadas de teste e o aceite do uso permitido. Além disso:

- `whatsapp_business_messaging` e `whatsapp_business_management` têm o campo **Descrição do negócio**, e o botão "Começar" deles fica desabilitado até esse campo ser preenchido. Texto usado nos dois: "We are a software company that offers a social media management platform where businesses schedule their posts and answer their customers' messages, including WhatsApp, from one shared inbox."
- `pages_messaging` pede também instruções para reproduzir o recurso.

Pendências, na ordem:

1. **`threads_delete` ainda não pode ser gravada.** Em 01/12/2026 ela foi adicionada ao caso de uso *Acessar a API do Threads* (acesso padrão, **Pronto para teste**) e está no rascunho; o código a pede em todo login do Threads. Falta: publicar essa versão do código em produção; reconectar o perfil do Threads usado na gravação, para ele conceder a permissão; excluir um post pelo Connekt Flow, que é a chamada de teste (0 de 1); gravar o roteiro da seção 5.4. Um perfil conectado antes disso mostra a opção de excluir do Threads, mas a Meta recusa a exclusão (o usuário vê o motivo) até o perfil ser reconectado.
2. **`instagram_manage_contents` ainda não pode ser gravada.** Está no rascunho e o código pede a permissão em todo login do Instagram. Falta: publicar essa versão do código em produção; reconectar a conta do Instagram usada na gravação, para ela conceder a permissão; gravar o roteiro da seção 5.3. Uma conta conectada antes disso mostra a opção de excluir do Instagram, mas a Meta recusa a exclusão (o usuário vê o motivo) até a conta ser reconectada.
3. **Gravar os screencasts**, um por permissão (seções 3 e 5). O Marketing API Access Tier e `public_profile` não pedem gravação.
4. **Chegar a 500 chamadas à API de Marketing** em 15 dias, com menos de 15% de erro: usar as telas de Anúncios com uma conta de anúncios real (seção 5.6).
5. **Preencher cada item de *Uso permitido***: colar o texto, enviar o vídeo, aceitar. Nos dois do WhatsApp, preencher antes a Descrição do negócio.
6. **Responder o Tratamento de dados.** Respostas preparadas em 02/12/2026:
   - *Operadores de dados*: **Sim** — Hetzner Online GmbH (Alemanha; servidor do app e do banco, e o backup), Cloudflare, Inc. (Estados Unidos; proxy do domínio) e Zoho Corporation (envio de e-mails, Zoho Mail). Os arquivos ficam no próprio servidor e o monitor de erros (GlitchTip) roda nele, então não são operadores à parte.
   - *Responsável pelos dados*: 36.582.545 Robison Felipe Borges da Veiga, CNPJ 36.582.545/0001-09 (nome fantasia Seven Click), Rua Santo Antônio, 1460, Sala 405, Barreiros, São José/SC, CEP 88117-351.
   - *País*: Brasil.
   - *Dados fornecidos a autoridades nos últimos 12 meses*: Não.
   - *Processos para solicitações de autoridades*: análise de legitimidade, contestação de pedidos ilegais, minimização de dados e registro das solicitações.
7. **Preencher as Instruções da análise** (seção 4), com um workspace e um login criados para o revisor.
8. **Decidir os recursos extras.** Business Asset User Profile Access, Instagram Public Content Access, Human Agent e Page Public Metadata Access são usados pelo código e não estão no rascunho. Os três primeiros têm o botão **Adicionar à análise do app** no painel (seção 8); o quarto não aparece em nenhum caso de uso do app. Human Agent e Instagram Public Content Access pedem gravação própria, e recurso no rascunho sem gravação é rejeitado. Veja a seção 6.

Sem impedir o envio: o e-mail de contato `contato@connektflow.com.br` aparece como não verificado na ferramenta de desenvolvedor, embora a etapa Configurações do app esteja concluída. As notificações da análise vão para ele; vale verificar.

## 3. Regras para todas as gravações

Exigências da Meta, do guia de envio:

- Uma gravação por permissão, mostrando a pessoa concedendo a permissão no diálogo de login e, em seguida, o app usando-a. Permissão sem gravação não é aprovada.
- Interface em inglês. Troque pelo seletor de idioma da barra lateral antes de gravar. Onde a tela não for autoexplicativa, adicione legendas.
- 1080p ou mais, apenas a janela do navegador, largura de tela de 1440 ou menos, cursor do mouse grande, mouse em vez de atalhos de teclado, sem áudio.
- Nas permissões de mensagens, grave a mensagem saindo do app e chegando no Messenger, Instagram ou WhatsApp. Capturas de tela da mensagem recebida são recusadas.

Como preparar:

- Grave em `https://app.connektflow.com.br`, com uma conta do Facebook que tenha papel no app.
- **Grave num workspace criado só para isso**, nunca no workspace de trabalho. Desconectar uma conta no Connekt Flow apaga tudo o que está guardado para ela naquele workspace: os posts que só iam para ela, as mensagens do inbox e as métricas (`remove_account_data`). A mesma Página pode estar conectada em dois workspaces, então conectá-la no de gravação não mexe no de trabalho, e desconectá-la lá não derruba os webhooks do outro. O mesmo workspace serve depois para o revisor (seção 4).
- Use uma Página vinculada a uma conta profissional do Instagram, um perfil do Threads adicionado como testador do Threads, um número de WhatsApp e uma conta de anúncios.
- O diálogo de login só mostra a lista completa de permissões na primeira vez que a pessoa autoriza o app. Para ele aparecer inteiro de novo é preciso remover o Connekt Flow em Facebook → Configurações → Apps e sites, e **isso tira o acesso do app a tudo o que aquele usuário do Facebook conectou**, em todos os workspaces: cada conta dele precisa de **Reconnect** (Reconectar) depois, o que mantém os dados. Não é preciso remover: o caminho **Editar configurações** do passo 4 da sequência de login mostra a mesma lista (conferido em 30/11/2026, no card do Facebook).
- Tenha a conta de uma segunda pessoa pronta para comentar e enviar mensagens como cliente.
- O post usado nas gravações de publicação está em `docs/platforms/meta/post/`: a imagem `MOTI Apresenta o Universo Meta.png` e a legenda em `post.md`.

### Gravar tudo numa sequência e cortar depois

A Meta quer um arquivo por permissão, mas a gravação pode ser uma só, corrida, do começo da etapa 1 ao fim da etapa 6 (tabela *Etapas da gravação*, na seção 5). Os arquivos saem dela na edição:

- **Marcador de corte:** antes de cada trecho, abra no navegador uma aba em branco com o nome do trecho em letras grandes (por exemplo `CONNECT — FACEBOOK` ou `pages_manage_posts`) e deixe-a na tela por uns dois segundos. A tela branca acha o ponto de corte na linha do tempo, e o nome diz a que permissão o trecho pertence. O marcador não entra em nenhum arquivo final.
- **Página de marcadores:** `docs/platforms/meta/recording-markers.html`, aberta numa aba, tem um botão por trecho; o clique mostra a tela branca com o nome por 3 segundos e volta sozinha. Quem grava à mão usa essa página. Um marcador repetido é uma nova tomada do mesmo trecho, e vale a última; **DESCARTAR** marca um trecho a jogar fora, e **SEGUNDA PESSOA** o trecho gravado na conta de quem comenta ou manda mensagem.
- **Uma conexão por setor:** grave a sequência de login uma vez em cada setor, como um trecho próprio. Na edição, ela é colada no início do vídeo de cada permissão daquele setor, porque todo vídeo precisa mostrar a permissão sendo concedida antes de ser usada.
- **Trechos que servem a duas permissões:** o que um trecho cria fica para o seguinte. A publicação no Instagram é reusada em `instagram_manage_contents`, e o comentário da segunda pessoa na Página serve a `pages_read_user_content`, `pages_manage_engagement` e `pages_manage_metadata`.
- **Esperas:** onde o roteiro depende da segunda pessoa ou de um prazo da plataforma (a resposta do Threads leva até 5 minutos), a gravação continua e a espera é cortada.

### O que a execução de 30/11/2026 mostrou

Os roteiros da etapa 1 foram executados em produção, no workspace Seven Click, até `read_insights`. Funcionaram: conexão da Página, seletor de contas, publicação com imagem, status **Published**, **View on Facebook**, **Edit text** (o texto mudou no Facebook), importação de 20 posts e a gaveta do post. O que precisa de atenção antes da gravação final:

- **Métricas zeradas logo depois de conectar.** Os cards de Relatórios e os números de Performance só enchem na sincronização seguinte, e os posts importados chegam sem imagem e sem métricas ("Their metrics arrive on the next sync"). Grave `pages_read_engagement` e `read_insights` depois de a conta estar conectada há tempo suficiente para a sincronização rodar, não logo em seguida.
- **Post duplicado na importação.** O post publicado pelo Connekt Flow minutos antes apareceu duas vezes em **All posts** depois do **Import**: a importação o trouxe de novo como se tivesse sido publicado fora. É um defeito do código, a corrigir; até lá, importe antes de publicar o post da gravação.
- **Diálogos da Meta em português.** As janelas do Facebook e do Embedded Signup seguem o idioma do perfil do Facebook, não o do Connekt Flow. Para gravar em inglês, troque o idioma do Facebook antes.
- **O seletor de contas lista todas as Páginas do usuário**, inclusive as de outros clientes. Num vídeo para a Meta, grave com um usuário que só administre a Página da gravação, ou cubra a lista na edição.
- **A tela se chama Analytics**, embora o item da barra lateral seja **Reports**.
- **Setores do Facebook e do Messenger executados até o fim** (30/11/2026): o comentário chegou no Inbox em tempo real, a resposta pública saiu como a Página, a mensagem do Messenger chegou e foi respondida, um segundo comentário apareceu no Inbox sem recarregar, o post foi excluído do Connekt Flow e do Facebook, e a Página foi desconectada.
- **Quem comenta e manda mensagem pode ser o próprio dono**, com o perfil pessoal (não como a Página). Antes da aprovação a Meta só entrega ao app a atividade de quem tem papel nele, então um perfil sem papel no app nem chegaria ao Inbox.
- **O remetente do Messenger aparecia como um número** (o PSID) na lista do Inbox, em vez do nome. Eram duas causas. O código nunca perguntava o nome: o webhook de mensagens só traz o id. Desde 01/12/2026 uma tarefa lê `GET /{psid}?fields=name,profile_pic` (no Instagram, também `username`) logo depois de a mensagem chegar e grava o nome nas mensagens e no contato. E a Meta só responde a essa leitura para apps com o recurso Business Asset User Profile Access (seção 6) ou para pessoas com papel no app: o recurso continua fora do rascunho e precisa entrar, com o vídeo de `pages_messaging` mostrando o nome.
- **"Reply window open until" mostra o horário em UTC**, três horas à frente das mensagens da mesma tela. Defeito de exibição, a corrigir.
- **O Inbox agrupa por pessoa**: um segundo comentário do mesmo perfil não cria outra linha; a linha existente passa a mostrar o texto novo e um contador.
- **`pages_manage_metadata` é a última do setor**, porque o roteiro termina em **Disconnect**, que apaga do workspace o post, as mensagens e as métricas da Página. A ordem executada foi: conexão, `pages_manage_posts` (publicar e editar), `pages_read_engagement`, `read_insights`, `pages_read_user_content`, `pages_manage_engagement`, `pages_messaging`, `pages_manage_metadata` (comentário ao vivo), exclusão do post, **Disconnect**.
- **Instagram, executado em 30/11/2026:** o card conectou `@sevenclickdigital` com **Messages active**, e a tela de permissões listou as nove, incluindo a de excluir posts (`instagram_manage_contents`), o que confirma que a versão que a pede está em produção. A primeira publicação falhou com "O usuário foi restringido: A conta do Instagram foi restringida": era um bloqueio de acesso da própria conta no Instagram, que o dono liberou; a segunda tentativa publicou. Se esse erro aparecer, a causa está na conta, não no app. Relatórios mostrou dados reais logo depois de conectar (Reach e Views), e o Radar leu o perfil `@instagram` pelo Business Discovery (seguidores, posts e mídias recentes).
- **Setor do Instagram executado até o fim** (30/11/2026): comentário de outra conta chegou no Inbox, a resposta pública apareceu no instagram.com como a conta, o Direct chegou e foi respondido, e **Delete** com **Also delete it from Instagram** apagou o post do Instagram (a URL do post passou a dar "Página não encontrada"). O remetente do Direct aparece como número na lista do Inbox, como no Messenger.
- **Estado em que a execução parou:** setores 1 (Páginas), 2 (Messenger) e 3 (Instagram) gravados; faltam 4 (Threads), 5 (WhatsApp) e 6 (Meta Ads). O workspace Seven Click está com o Instagram conectado e a Página do Facebook desconectada, e tem no calendário um post do Instagram com falha (18:50), da tentativa feita enquanto a conta estava bloqueada.
- **O caminho do Radar** é barra lateral → **Radar** → **Open** no card do Instagram → **Instagram research**, que já abre em **Watched profiles** com o campo **Instagram username** e o botão **Watch**.
- **A exclusão do post fica para o fim do setor.** Os trechos de importação, métricas e comentários precisam de um post no ar, então o passo de excluir de `pages_manage_posts` é gravado por último e colado no vídeo dela na edição.

### A sequência de login que abre toda gravação de Facebook e Instagram

1. Entre em `https://app.connektflow.com.br/accounts/login/`.
2. Barra lateral → **Social Accounts** (Contas sociais).
3. No card do **Facebook** (ou **Instagram**), clique em **Connect** (Conectar) e depois em **Continue** (Continuar) na janela do guia.
4. Na janela do Facebook, faça login, pare na tela que lista as permissões e confirme. Se a pessoa já autorizou o app antes, o Facebook mostra só "Continuar como…": clique em **Editar configurações** (Edit settings), mantenha as opções de Páginas e de Empresas como estão, e a tela seguinte lista todas as permissões; **Salvar** e **Entendi** concluem. Assim a lista aparece sem remover o app.
5. Em **Select Accounts** (Selecionar contas), marque a Página (ou a conta do Instagram) e clique em **Connect Selected** (Conectar selecionadas).
6. Mostre o card da conta com o selo **Connected** (Conectada), o nome, o usuário e o número de seguidores.

As seções abaixo chamam isso de "a sequência de login".

## 4. Instruções para o revisor (campo "como testar")

Texto para enviar:

```
Connekt Flow is a social media management platform for businesses and agencies.
A business connects its own Facebook Pages, Instagram professional accounts,
Threads profiles, WhatsApp numbers and Meta ad accounts, and then schedules and
publishes posts, answers comments and messages in one inbox, reads performance
reports and manages ad campaigns.

There is no "Log in with Facebook". Users sign in to Connekt Flow with email
and password; Meta login is used only to connect business assets.

1. Go to https://app.connektflow.com.br/accounts/login/
2. Sign in with: <reviewer email> / <reviewer password>
3. Switch the interface to English with the language picker in the sidebar.
4. Open "Social Accounts" in the sidebar. Click "Connect" on Facebook,
   Instagram, Threads, WhatsApp or Meta Ads to grant the permissions.
5. Each permission's notes say which screen uses it.

Privacy policy: https://connektflow.com.br/privacidade/
Data deletion instructions: https://app.connektflow.com.br/data-deletion/
```

Crie um workspace e um login dedicados para o revisor e preencha os dois campos entre `< >`.

## 5. Permissões

Cada item traz as chamadas que o código faz, o texto para enviar e o roteiro da gravação. Os caminhos são relativos a `https://graph.facebook.com/v25.0`, salvo indicação em contrário.

### Etapas da gravação, por setor

Os setores são os casos de uso do painel da Meta, na ordem em que convém gravar: uma conexão por setor, e dentro dele as permissões na ordem abaixo, para o que uma gravação cria servir à seguinte. Salve cada vídeo em `~/Desktop/videos/meta/` com o nome da permissão.

| Etapa | Setor (caso de uso no painel) | Conexão no Connekt Flow | Permissões, na ordem de gravação | Precisa de |
|---|---|---|---|---|
| 0 | Preparação | — | — | Workspace de gravação, interface em inglês, segunda pessoa a postos (seção 3) |
| 1 | Gerenciar tudo na sua Página | Card **Facebook** | `pages_show_list`, `pages_manage_posts`, `pages_read_engagement`, `read_insights`, `pages_read_user_content`, `pages_manage_engagement`, `pages_manage_metadata` | Página; a segunda pessoa comenta num post |
| 2 | Interagir com os clientes no Messenger | A mesma do Facebook | `pages_messaging` | A segunda pessoa manda mensagem à Página |
| 3 | Gerenciar mensagens e conteúdo no Instagram | Card **Instagram** | `instagram_basic`, `instagram_content_publish`, `instagram_manage_insights`, `instagram_manage_comments`, `instagram_manage_messages`, `instagram_manage_contents` | Conta profissional vinculada à Página; a segunda pessoa comenta e manda Direct |
| 4 | Acessar a API do Threads | Card **Threads** | `threads_basic`, `threads_content_publish`, `threads_manage_insights`, `threads_manage_replies`, `threads_read_replies`, `threads_delete` | Perfil testador do Threads; outra conta responde a um post |
| 5 | Conectar-se com clientes pelo WhatsApp | Card **WhatsApp** | `whatsapp_business_management`, `whatsapp_business_messaging` | Número na conta do WhatsApp Business; um celular pessoal |
| 6 | Criar e gerenciar anúncios com a API de Marketing | Card **Meta Ads** | `business_management`, `ads_read`, `ads_management`, `pages_manage_ads` | Conta de anúncios, Pixel e Página |

São 26 vídeos (7 + 1 + 6 + 6 + 2 + 4). Não pedem gravação: `public_profile` e o Marketing API Access Tier. `business_management` aparece em cinco casos de uso no painel e é gravada uma vez, no fluxo do Meta Ads. `instagram_manage_contents` fica por último no Instagram porque exclui o post que `instagram_content_publish` publicou; `threads_delete` fica por último no Threads pelo mesmo motivo.

### 5.0 Conferência: o que o código pede × o que está no rascunho

Conferido em 30/11/2026. A coluna do código é a lista de escopos que cada login envia (`required_scopes` / `oauth_scopes` do provedor, `ADS_SCOPES` no Meta Ads). Resultado: **toda permissão que o código pede está no rascunho, e nenhuma permissão do rascunho está sem uso no código.** Refaça esta conferência sempre que um escopo mudar no código.

| Conexão | Onde o código define | O que o login pede | No rascunho |
|---|---|---|---|
| Página do Facebook (inclui Messenger) | `providers/facebook.py` | `business_management`, `pages_show_list`, `pages_manage_engagement`, `pages_manage_posts`, `pages_read_engagement`, `pages_read_user_content`, `pages_manage_metadata`, `pages_messaging`, `read_insights` | Todas |
| Instagram (Login do Facebook) | `providers/instagram.py` | `instagram_basic`, `instagram_content_publish`, `instagram_manage_comments`, `instagram_manage_insights`, `instagram_manage_messages`, `instagram_manage_contents`, `pages_show_list`, `pages_read_engagement`, `pages_manage_metadata` | Todas |
| Threads | `providers/threads.py` | `threads_basic`, `threads_content_publish`, `threads_manage_insights`, `threads_manage_replies`, `threads_read_replies`, `threads_delete` | Todas |
| WhatsApp | `providers/whatsapp.py` (Embedded Signup) | `whatsapp_business_management`, `whatsapp_business_messaging` | Todas |
| Meta Ads | `providers/meta_ads.py` | `ads_management`, `ads_read`, `business_management`, `pages_show_list`, `pages_manage_ads` | Todas, mais o Marketing API Access Tier |

Fora das cinco linhas:

- `public_profile` está no rascunho e nenhum login a pede: a Meta a concede a todo app e a exige em todo caso de uso.
- `email` não é pedida pelo código e não está no rascunho.
- O Threads não pede `threads_keyword_search`, `threads_manage_mentions` nem `threads_location_tagging`: o código não usa busca, menções nem local.
- `providers/instagram_login.py` (login direto do Instagram) pede as permissões `instagram_business_*`. Nenhuma está no rascunho, e está certo: esse login fica desligado enquanto `PLATFORM_INSTAGRAM_APP_ID` estiver vazio. Ligá-lo exige um pedido à parte.
- Os quatro recursos da seção 6 são usados pelo código e não estão no rascunho.
- **A confirmar:** o login do Instagram não pede `business_management`. A Meta só lista em `/me/accounts` uma Página cujo acesso foi dado pelo portfólio empresarial quando o token tem essa permissão; se um cliente nessa situação não vir a conta ao conectar o Instagram sozinho, a causa provável é essa.
- **A confirmar:** a Página assina o campo de webhook `mention`. O caso de uso de Páginas tem o recurso opcional *Page Mentions*, que a Meta descreve como o de mencionar Páginas ao publicar (o código não faz isso); não foi confirmado se receber o campo `mention` depende dele.

### 5.1 Páginas do Facebook — caso de uso *Gerenciar tudo na sua Página*

#### `public_profile`

- **Para que serve:** identificar a pessoa que faz login, para nomear a conexão (`GET /me?fields=id,name,picture`).
- **Gravação:** não é exigida. A Meta concede automaticamente; valem apenas as perguntas de tratamento de dados.
- **Texto para enviar:**

```
Connekt Flow reads the id, name and profile picture of the person who signs in
with Facebook to record who connected a Page or ad account to a workspace. The
data is shown only to that workspace's members and is never used for marketing.
```

#### `pages_show_list`

- **Para que serve:** o seletor de contas depois do login (`GET /me/accounts`, `providers/meta_accounts.py`) e a lista de Páginas de uma conta de anúncios (`GET /{ad-account}/promote_pages`).
- **Texto para enviar:**

```
After Facebook login, Connekt Flow lists the Pages the person manages so they can
choose which ones to connect to their workspace. We show each Page's name,
picture, category and follower count on the "Select Accounts" screen, and only
the Pages the person ticks are connected. This permission is also a dependency
of pages_read_engagement, pages_manage_posts, pages_manage_engagement,
pages_read_user_content, pages_manage_metadata and pages_manage_ads.
```

- **Gravação:**
  1. Faça a sequência de login.
  2. Em **Select Accounts**, pare na lista de Páginas, mostrando nome, categoria e seguidores.
  3. Marque uma Página, clique em **Connect Selected** e mostre o card da Página em **Connected accounts** (Contas conectadas).

#### `business_management`

- **Para que serve:** Páginas e contas de anúncios que pertencem a um portfólio empresarial. Sem ela, `GET /me/accounts` omite as Páginas de uma empresa, e `GET /me/adaccounts?fields=...,business{id,name}` e `GET /{ad-account}/adspixels` não leem os ativos do portfólio.
- **Texto para enviar:**

```
Most of our customers are businesses and agencies whose Pages and ad accounts
belong to a Meta business portfolio. Connekt Flow needs business_management so
the Meta Ads settings screen can list the portfolio's ad accounts, with the
business that owns each one, their Pixels and the Pages each ad account can
advertise for, for the customer to choose from. After the choice is saved, the
Ads screen shows that account's results. We do not create, claim or change
business assets. It is requested as a dependency of pages_show_list,
pages_messaging, instagram_manage_messages, ads_management and ads_read.
```

- **Gravação:** a exigência da Meta para esta permissão é a de anúncios, então use o fluxo do Meta Ads.
  1. Barra lateral → **Social Accounts** → card **Meta Ads** → **Connect** → **Continue**, e mostre a tela de permissões do diálogo de login.
  2. Na tela de configurações do Meta Ads, mostre a lista **Ad account** (Conta de anúncios) com o nome da empresa ao lado de cada conta, a lista **Pixel** e a lista **Facebook Page** (Página do Facebook). Escolha um de cada e clique em **Save** (Salvar).
  3. Barra lateral → **Ads** (Anúncios). Mostre os totais: valor gasto, impressões, cliques no link, alcance.

#### `pages_read_engagement`

- **Para que serve:** ler o conteúdo e os metadados da própria Página: `GET /{page}?fields=followers_count`, `GET /{page}/feed` (importação de histórico, `providers/meta_history.py`), `GET /{post}?fields=message,full_picture,permalink_url,shares,comments.summary,reactions.summary`, `GET /{video}?fields=post_id,permalink_url`.
- **Texto para enviar:**

```
Connekt Flow reads the posts a Page has published, with their text, date, link
to the post on Facebook and reaction, comment and share counts, so the Page's
managers can see their content and its engagement in the Reports screen,
including posts that were published outside Connekt Flow and imported by the
user. We also read the Page's follower count to show it on the account card and
in Reports.
```

- **Gravação:**
  1. Faça a sequência de login.
  2. Barra lateral → **Reports** (Relatórios) → escolha a Página.
  3. No aviso sobre publicações que ainda não estão aqui, clique em **Import** (Importar).
  4. Em **All posts** (Todas as publicações), troque o filtro para **All time** (os importados costumam ter mais de 30 dias), mostre os posts importados e clique em um: a gaveta mostra o texto, a imagem e os números do post.

#### `pages_read_user_content`

- **Para que serve:** os comentários que as pessoas deixam nos posts da Página: `GET /{page}/feed?fields=...comments{id,message,created_time,from,parent,permalink_url}`, `GET /{post}/comments` e os campos de webhook `feed` e `mention`.
- **Texto para enviar:**

```
Connekt Flow brings the comments that people write on a Page's posts into a
shared inbox, so the business's team can read them without opening Facebook. We
read the comment text, time, author name and the post it belongs to. Comments
are shown only to the members of the workspace that connected the Page.
```

- **Gravação:**
  1. Faça a sequência de login.
  2. Em outra aba, como uma segunda pessoa, comente em um post da Página.
  3. No Connekt Flow, barra lateral → **Inbox** → filtro **Comments** (Comentários).
  4. Abra o comentário: mostre o texto, o autor e a prévia do post.

#### `pages_manage_posts`

- **Para que serve:** publicar, editar e excluir conteúdo da Página: `POST /{page}/feed`, `/photos`, `/videos`, `/video_reels`, `/video_stories`, `/photo_stories`, `POST /{post}` com `message` (trocar o texto) e `DELETE /{post}`.
- **Texto para enviar:**

```
Connekt Flow's main feature is composing and publishing posts. With
pages_manage_posts our users publish their content to the Pages they manage.
From the post's card in the calendar they can also correct the text of a post
they published and delete a published post from the Page.
```

- **Gravação:**
  1. Faça a sequência de login.
  2. Barra lateral → **Add new** (Adicionar novo) → **New post** (Novo post).
  3. Em **Where to publish** (Onde publicar), selecione a Página com o formato **Feed**. Digite o texto e anexe uma imagem: **Add** (Adicionar) abre a **Gallery** (Galeria), e **Upload** (Enviar) nela já põe a imagem no post; feche a galeria com **Cancel**. Clique em **Publish now** (Publicar agora). O app volta sozinho para o calendário.
  4. Barra lateral → **Calendar** (Calendário). Abra o post e mostre o status **Published** (Publicado).
  5. Abra a Página no facebook.com em outra aba e mostre o post.
  6. De volta ao calendário, abra o post → **Edit text** (Editar texto), mude o texto e clique em **Save** (Salvar). Clique em **View on Facebook** (Ver em Facebook) e mostre o texto novo no post.
  7. De volta ao calendário, abra o post → **Delete** (Excluir). Mantenha marcado **Also delete it from Facebook** (Excluir também do Facebook) e confirme. Recarregue a Página no facebook.com e mostre que o post sumiu.
- **Limite:** o Facebook só deixa um app editar os posts que ele mesmo publicou, e o app edita o texto de posts de feed. Posts importados da Página, Stories e Reels não têm **Edit text**.

#### `pages_manage_engagement`

- **Para que serve:** escrever comentários como a Página: `POST /{post}/comments` (o primeiro comentário do composer) e `POST /{comment}/comments` (respostas do inbox e das automações).
- **Texto para enviar:**

```
Connekt Flow lets a Page's team answer the comments on their posts from a shared
inbox. Businesses also set up rules that reply to comments containing a keyword
they choose, and can add a first comment to a post at publishing time. All
comments are published as the Page, by the Page's own managers.
```

- **Gravação:**
  1. Faça a sequência de login.
  2. Barra lateral → **Inbox** → **Comments**. Abra um comentário que um cliente deixou em um post da Página.
  3. Na aba **Public reply** (Resposta pública), digite a resposta e clique em **Reply to comment** (Responder ao comentário).
  4. Abra o post no facebook.com e mostre a resposta abaixo do comentário do cliente.
  5. Automação (o texto enviado cita as regras por palavra-chave, então o vídeo precisa mostrá-las): barra lateral → **Automation** → **New rule** → a Página → **Public reply + DM** → o post. No canvas, escreva a palavra-chave no gatilho, o texto em **Reply to comment** e o texto em **Send a DM** → salve e ative.
  6. Como a segunda pessoa, comente no post usando a palavra-chave. Mostre a resposta automática abaixo do comentário, no facebook.com.
- **Uma regra, dois vídeos:** a mesma regra e o mesmo comentário servem a `pages_manage_engagement` (a resposta pública) e a `pages_messaging` (a mensagem privada). A regra responde uma vez por pessoa em cada post: um segundo comentário da mesma pessoa no mesmo post não dispara nada. Para repetir a tomada, use outro post ou outro perfil.

#### `pages_manage_metadata`

- **Para que serve:** inscrever a Página nos webhooks do app: `POST`, `GET` e `DELETE /{page}/subscribed_apps` com `feed`, `mention`, `messages`. A conexão do Instagram usa a mesma chamada para acrescentar `messages` à Página vinculada.
- **Também usada para editar os dados da Página:** `GET` e `POST /{page}` com `about`, `website`, `phone`, `emails`, `hours`, `price_range` e `temporary_status` (menu da conta → **Editar dados da Página**, `apps/social_accounts/facebook_page_profile.py`). A Meta só aceita a alteração de quem tem controle total da Página.
- **A conferir:** o texto abaixo termina em "We do not change any other Page setting", o que deixou de ser verdade com a edição dos dados da Página. Num próximo envio da análise, a frase precisa sair ou descrever a edição, com uma tomada dela no vídeo.
- **Texto para enviar:**

```
When a user connects a Page, Connekt Flow subscribes that Page to our webhooks
(feed, mention and messages) so activity on the Page reaches the user's inbox:
in the recording, a comment written on a Page post appears there. We remove the
subscription when the user disconnects the Page, which the recording also shows.
We do not change any other Page setting.
```

- **Gravação:**
  1. Faça a sequência de login. A inscrição acontece quando a Página é conectada, então adicione a legenda "Connecting the Page subscribes it to Connekt Flow webhooks".
  2. Mostre o card da Página com **Messages active** (Mensagens ativas).
  3. Como uma segunda pessoa, comente em um post da Página. Sem recarregar, mostre o comentário chegando no **Inbox**.
  4. De volta a **Social Accounts**, abra **More actions** (Mais ações) no card → **Disconnect** (Desconectar), com a legenda "Disconnecting removes the webhook subscription".

#### `read_insights`

- **Para que serve:** métricas da Página e dos posts: `GET /{page}/insights` (`page_media_view`, `page_total_media_view_unique`, `page_daily_follows_unique`, `page_follows`, `page_post_engagements`) e `GET /{post}/insights` (`post_media_view`, `post_total_media_view_unique`, `post_clicks`, `post_reactions_by_type_total`).
- **Texto para enviar:**

```
Connekt Flow's Reports screen shows each connected Page's performance: views,
reach, reactions, comments, shares, link clicks, new followers and engagement
rate, with a chart, for the period the user picks (7, 30 or 90 days in the
recording). The posts of the period are listed below with each post's own
numbers. Our users use it to decide what to publish next and to report results
to their own clients.
```

- **Gravação:**
  1. Faça a sequência de login.
  2. Barra lateral → **Reports** → escolha a Página.
  3. Mostre os cards de métricas e o gráfico, depois troque o período de **30D** para **7D**.
  4. Em **All posts**, clique em um post e mostre os números de **Performance** (Desempenho).

### 5.2 Messenger — caso de uso *Interagir com os clientes no Messenger from Meta*

O Messenger usa a mesma conexão da Página: não há card próprio. A gravação começa com a sequência de login no card do **Facebook**.

#### `pages_messaging`

- **Para que serve:** conversas do Messenger: `GET /{page}/conversations`, `GET /{conversation}/messages`, `POST /{page}/messages`, `GET /{psid}` para o nome do cliente, e o campo de webhook `messages`.
- **Uso novo no código, ainda fora do texto de envio (03/12/2026):** os fluxos de mensagem respondem automaticamente, em privado, a quem escreveu para a conta (mensagem no direct), sempre dentro da janela de 24 horas e pelo mesmo `POST /{page}/messages`. Não pede permissão nem campo de webhook novo: tudo chega pelo campo `messages` já assinado. Um fluxo também pode enviar um áudio (etapa "Enviar áudio": anexo `audio` em M4A, pela mesma chamada e na mesma janela), o que também não pede permissão nova. O texto abaixo só cita a resposta automática a comentários; falta decidir com o dono do projeto se a frase sobre mensagens entra no texto e no vídeo.
- **Texto para enviar:**

```
Connekt Flow gives a business one inbox for its customer conversations. With
pages_messaging the Page's team reads the Messenger messages customers send to
the Page and replies to them from Connekt Flow, within the 24-hour window.
Businesses can also send an automatic private reply to a person who commented on
a post with a keyword the business chose; it is sent as a private reply to that
comment. Connekt Flow only messages people who wrote to the Page first or who
commented on one of its posts, and it is not used for promotional broadcasts.
```

- **Gravação:**
  1. Faça a sequência de login.
  2. Como uma segunda pessoa, envie uma mensagem para a Página no Messenger.
  3. No Connekt Flow, barra lateral → **Inbox** → filtro de tipo **Inbox**. Abra a mensagem.
  4. Na aba **Reply** (Resposta), digite a resposta e clique em **Send message** (Enviar mensagem).
  5. Na mesma gravação, mostre o Messenger do lado da segunda pessoa recebendo a resposta.
  6. Automação: mostre a regra criada em `pages_manage_engagement` (ou crie outra, com **Direct message only**), o comentário da segunda pessoa com a palavra-chave e o Messenger dela recebendo a mensagem privada automática.
- **Instruções para reproduzir** (o painel pede neste item, além do texto):

```
1. Sign in at https://app.connektflow.com.br/accounts/login/ with the reviewer
   login given in the review instructions.
2. Sidebar > "Social Accounts" > "Connect" on the Facebook card > "Continue".
   Complete the Facebook login, grant the permissions, tick the Page in
   "Select Accounts" and click "Connect Selected".
3. From another Facebook profile, open the Page on facebook.com and send it a
   message in Messenger.
4. In Connekt Flow, sidebar > "Inbox". Open the new entry labelled
   "Direct Message".
5. Type a reply in the "Reply" tab and click "Send message".
6. Back in Messenger, the reply appears in the same conversation.
7. Automatic private reply: sidebar > "Calendar" > open a published Facebook
   post > "Open" > "Set up flow". Type a keyword in the trigger, write the
   direct message, click "Save" and then "Turn on". From the other profile,
   comment on that post with the keyword: the private reply arrives in that
   profile's Messenger.
```

### 5.3 Instagram — caso de uso *Gerenciar mensagens e conteúdo no Instagram*

Toda gravação de Instagram começa com a sequência de login no card do **Instagram**, para o diálogo mostrar a conta do Instagram sendo selecionada.

#### `instagram_basic`

- **Para que serve:** o perfil e as mídias da conta: `GET /me/accounts?fields=id,instagram_business_account`, `GET /{ig-user}?fields=id,username,name,profile_picture_url,followers_count,media_count`, `GET /{ig-user}/media`, `GET /{media}`, `GET /{ig-user}/tags`.
- **Texto para enviar:**

```
Connekt Flow reads the username, name, profile picture and follower count of the
Instagram professional account the user connects, and shows them on the "Select
Accounts" screen and on the account card in "Social Accounts".
```

- **Gravação:**
  1. Faça a sequência de login no card do Instagram, parando na etapa do diálogo que seleciona a conta do Instagram.
  2. Em **Select Accounts**, mostre a foto, o usuário e os seguidores da conta. Conecte.
  3. Mostre o card da conta com nome, usuário e número de seguidores.

#### `instagram_content_publish`

- **Para que serve:** `POST /{ig-user}/media` (imagem, item de carrossel, Reel, Story), `GET /{container}?fields=status_code,status`, `POST /{ig-user}/media_publish`. O Reel de teste usa a mesma chamada, com `trial_params` no contêiner do Reel; não pede permissão nova.
- **Texto para enviar:**

```
Connekt Flow's users compose and publish their content to the Instagram
professional accounts they manage from Connekt Flow's composer. In the
recording, a photo post is published to the feed and then opened on Instagram.
```

- **Gravação:**
  1. Faça a sequência de login no card do Instagram.
  2. Barra lateral → **Add new** → **New post**. Selecione a conta do Instagram com **Feed**, anexe uma foto, digite a legenda e clique em **Publish now**.
  3. Barra lateral → **Calendar**. Abra o post e mostre o status **Published**.
  4. Abra o perfil no instagram.com e mostre o novo post.

#### `instagram_manage_comments`

- **Para que serve:** `GET /{media}/comments`, `POST /{media}/comments` (primeiro comentário), `POST /{comment}/replies`, `POST /{ig-user}/mentions`, `GET /{ig-user}?fields=mentioned_comment...` e `mentioned_media...`, `GET /{ig-user}/tags`, e `POST /{ig-user}/subscribed_apps` para `comments` e `mentions`.
- **Texto para enviar:**

```
Connekt Flow brings the comments on an Instagram professional account's posts
into a shared inbox. The account's team reads them and replies from Connekt
Flow. Businesses can also set up rules that reply to comments containing a
keyword they chose.
```

- **Gravação:**
  1. Faça a sequência de login no card do Instagram.
  2. Como uma segunda pessoa, comente em um post da conta.
  3. Barra lateral → **Inbox** → **Comments**. Abra o comentário, digite em **Public reply** e clique em **Reply to comment**.
  4. Abra o post no instagram.com e mostre a resposta.
  5. Automação: barra lateral → **Automation** → **New rule** → a conta do Instagram → **Public reply + DM** → o post. No canvas, escreva a palavra-chave no gatilho, o texto em **Reply to comment** e o texto em **Send a DM** → salve e ative.
  6. Como a segunda pessoa, comente no post usando a palavra-chave. Mostre a resposta automática abaixo do comentário, no instagram.com. A mesma regra e o mesmo comentário servem ao vídeo de `instagram_manage_messages`; ela responde uma vez por pessoa em cada post.
- **Observação:** o texto de exigência da própria Meta para esta permissão é uma cópia do de publicação. Gravar o fluxo de comentário acima junto com a etapa de publicação de `instagram_content_publish` atende às duas leituras.

#### `instagram_manage_insights`

- **Para que serve:** `GET /{ig-user}/insights` (`reach`, `views`, `accounts_engaged`, `total_interactions`), `GET /{media}/insights` (`reach`, `views`, `likes`, `comments`, `saved`, `shares`, `total_interactions`) e Business Discovery (`GET /{ig-user}?fields=business_discovery.username(...)`) no Radar.
- **Texto para enviar:**

```
Connekt Flow's Reports screen shows the performance of each connected Instagram
professional account: reach, views, likes, comments, saves, shares, followers
and engagement rate for the selected period (the last 30 days in the recording),
and the same numbers for each post. In the Radar screen the user can also follow
other professional accounts, such as competitors, and see their public follower
count, post count and recent posts with likes and comments, read through
Business Discovery on behalf of the user's own account.
```

- **Gravação:** a Meta pede as duas partes.
  1. Faça a sequência de login no card do Instagram.
  2. Barra lateral → **Reports** → escolha a conta do Instagram. Mostre os cards e o gráfico, depois clique em um post em **All posts** e mostre os números de **Performance**.
  3. Barra lateral → **Radar** → **Instagram research** (Pesquisa no Instagram) → **Watched profiles** (Perfis acompanhados).
  4. Digite o usuário de outra conta profissional e clique em **Watch** (Acompanhar). Mostre os seguidores, as publicações e as mídias recentes.

#### `instagram_manage_messages`

- **Para que serve:** `GET /{page}/conversations?platform=instagram`, `GET /{conversation}/messages`, `POST /{page}/messages`, `GET /{igsid}` para o nome e o usuário do cliente, e o campo de webhook `messages`.
- **Uso novo no código, ainda fora do texto de envio (03/12/2026):** os fluxos de mensagem respondem automaticamente, em privado, a quem escreveu para a conta (mensagem no direct; no Instagram também resposta a story, menção em story, publicação compartilhada e clique em anúncio que abre a conversa), sempre dentro da janela de 24 horas e pelo mesmo `POST /{page}/messages`. Não pede permissão nem campo de webhook novo: tudo chega pelo campo `messages` já assinado. Um fluxo também pode enviar um áudio (etapa "Enviar áudio": anexo `audio` em M4A, pela mesma chamada e na mesma janela), o que também não pede permissão nova. O texto abaixo só cita a resposta automática a comentários; falta decidir com o dono do projeto se a frase sobre mensagens entra no texto e no vídeo.
- **Texto para enviar:**

```
Connekt Flow gives a business one inbox for its customer conversations. With
instagram_manage_messages the account's team reads the Direct messages customers
send and replies from Connekt Flow within the 24-hour window. Businesses can
also send an automatic private reply to a person who commented on a post with a
keyword the business chose; it is sent as a private reply to that comment.
Connekt Flow only messages people who wrote to the account first or who
commented on one of its posts, and it is not used for promotional broadcasts.
When a customer unsends a message on Instagram, Connekt Flow erases its text and
attachments and shows "This message was deleted by its sender." in its place. A
team member can also delete a message from the inbox, a received one or a reply
the team sent, with the "Delete message" option on that message, which erases
its content from Connekt Flow.
To test: send a Direct message to the connected account and open it in Inbox;
unsend it on Instagram and the inbox shows the notice within seconds; send
another one and use "Delete message" on it.
```

- **Gravação:**
  1. Faça a sequência de login no card do Instagram.
  2. Como uma segunda pessoa, envie uma mensagem no Direct para a conta.
  3. Barra lateral → **Inbox** → filtro de tipo **Inbox**. Abra a mensagem.
  4. Digite a resposta em **Reply** e clique em **Send message**.
  5. Na mesma gravação, mostre o Instagram do lado da segunda pessoa recebendo a resposta.
  6. Automação: mostre a regra criada em `instagram_manage_comments`, o comentário da segunda pessoa com a palavra-chave e o Direct dela recebendo a mensagem privada automática.
  7. Mensagem cancelada: como a segunda pessoa, envie um Direct, mostre-o chegando na conversa aberta no Inbox, cancele o envio no Instagram (segurar a mensagem → **Cancelar envio**) e mostre o Inbox trocando o texto por **This message was deleted by its sender.**, sem recarregar.
  8. Exclusão: a segunda pessoa envia outro Direct; no Inbox, passe o mouse na mensagem, abra o menu dela (a seta no canto do balão), clique em **Delete message**, confirme, e mostre **This message was deleted from the inbox by the team.** no lugar. Depois faça o mesmo numa resposta enviada pela equipe. Os passos 7 e 8 foram gravados em 02/12/2026 e estão no fim do vídeo (de 02:43 em diante).
- **Antes de gravar:** no app do Instagram, ative Configurações → Mensagens e respostas ao story → Controles de mensagens → Ferramentas conectadas → Permitir acesso às mensagens.

#### `instagram_manage_contents`

- **Para que serve:** `DELETE /{media}` quando o usuário exclui um post publicado e mantém marcada a opção de excluir também do Instagram.
- **Texto para enviar:**

```
When a user deletes a post in Connekt Flow that was already published to
Instagram, they can choose to delete it from Instagram as well, so a post
published by mistake is removed in one step instead of leaving a copy online.
```

- **Gravação:**
  1. Faça a sequência de login no card do Instagram, mostrando `instagram_manage_contents` no diálogo.
  2. Publique uma foto como em `instagram_content_publish` e mostre no instagram.com.
  3. Barra lateral → **Calendar** → abra o post → **Delete**. Mantenha marcado **Also delete it from Instagram** (Excluir também do Instagram) e confirme.
  4. Recarregue o perfil no instagram.com e mostre que o post sumiu.
- **Como funciona no código:** `providers/instagram.py` pede a permissão em todo login do Instagram (`required_scopes`), então o app da Meta precisa tê-la: o Login do Facebook recusa o diálogo inteiro por um escopo que o app não tem. `SocialAccount.can_delete_post` esconde a opção de excluir do Instagram quando a conta foi reconectada e a pessoa não concedeu a permissão (`missing_scopes`). Sem a permissão, excluir um post no Connekt Flow deixa a cópia no ar no Instagram.
- **Antes de gravar:** item 2 da seção 2 (versão publicada em produção e conta reconectada).

### 5.4 Threads — caso de uso *Acessar a API do Threads*

O Threads tem login próprio (`https://www.threads.com/oauth/authorize`) e host de API próprio, `https://graph.threads.net/v1.0`. Toda gravação de Threads começa no card do **Threads**: **Connect** → **Continue** → login do Threads → tela de permissões → card da conta. Não há seletor de contas.

#### `threads_basic`

- **Para que serve:** `GET /me?fields=id,username,name,threads_profile_picture_url,threads_biography`, `GET /me/threads` (os posts do próprio perfil, na importação de histórico de Relatórios), `GET /{post}?fields=...,permalink` (o link de **View on Threads**) e `GET /{container}?fields=status,error_message` durante a publicação.
- **Texto para enviar:**

```
Connekt Flow reads the id, username, name and profile picture of the Threads
profile the user connects, to show it on the account card. In the Reports screen
the user can import the posts already on their own Threads profile; these, and
the posts published through Connekt Flow, are listed with their text and media,
visible only to the members of that user's workspace.
```

- **Gravação:**
  1. Conecte o perfil do Threads, mostrando a tela de permissões.
  2. Mostre o card da conta com nome, usuário e foto.
  3. Barra lateral → **Reports** → escolha a conta do Threads. No aviso sobre publicações que ainda não estão aqui, clique em **Import** (Importar).
  4. Em **All posts**, mostre os posts do perfil, clique em um e mostre o texto e a mídia. Clique em **View on Threads** (Ver em Threads) e mostre o mesmo post no threads.com.

#### `threads_content_publish`

- **Para que serve:** `POST /{user}/threads` (texto, imagem, vídeo, itens de carrossel e o contêiner do carrossel) e `POST /{user}/threads_publish`.
- **Texto para enviar:**

```
Connekt Flow's users compose and publish posts to their Threads profile from
Connekt Flow's composer. In the recording, a post with an image is published and
then opened on threads.com.
```

- **Gravação:**
  1. Conecte o perfil do Threads, mostrando a tela de permissões.
  2. Barra lateral → **Add new** → **New post**. Selecione o perfil do Threads, digite o texto, anexe uma imagem e clique em **Publish now**.
  3. Barra lateral → **Calendar**. Abra o post e mostre o status **Published**.
  4. Abra o perfil no threads.com e mostre o post.

#### `threads_manage_insights`

- **Para que serve:** `GET /me/threads_insights` (do perfil: `views`, `likes`, `replies`, `reposts`, `quotes`, `followers_count`) e `GET /{post}/insights?metric=views,likes,replies,reposts,quotes`.
- **Texto para enviar:**

```
Connekt Flow's Reports screen shows how a connected Threads profile performs:
the profile's views, likes, replies, reposts and follower count, and the views,
likes, replies and reposts of each post.
```

- **Gravação:**
  1. Conecte o perfil do Threads, mostrando a tela de permissões.
  2. Barra lateral → **Reports** → escolha a conta do Threads. Mostre os cards do período, que são as métricas do perfil, com os seguidores.
  3. Em **All posts**, clique em um post e mostre os números de **Performance**.

#### `threads_manage_replies`

- **Para que serve:** publicar respostas em nome do usuário: o primeiro comentário do composer, como resposta ao próprio post; a resposta dada pela Caixa de entrada a quem respondeu um post; e a resposta pública de uma automação, quando a resposta de alguém bate com as palavras-chave que o usuário definiu. Nos três casos, `POST /{user}/threads` com `reply_to_id`, a espera pelo estado `FINISHED` do contêiner (`GET /{container}?fields=status`) e depois `POST /{user}/threads_publish`.
- **Texto para enviar:**

```
Connekt Flow publishes replies on the user's behalf in three ways. First, in
the inbox, the user can answer a reply that someone left on one of their posts;
the answer is published as a reply under it. Second, the user can set up an
automation for a post: when a reply to it contains a keyword the user chose,
Connekt Flow publishes the reply text the user wrote. Third, when publishing to
Threads, the user can write a first comment that is posted as a reply to their
own new post, for example to add a link or extra context. We do not hide replies
or change reply controls.
```

- **Gravação:**
  1. Conecte o perfil do Threads, mostrando a tela de permissões.
  2. Barra lateral → **Add new** → **New post**. Selecione o perfil do Threads e digite o texto.
  3. Preencha **First Comment** (Primeiro comentário) e clique em **Publish now**.
  4. Abra o post no threads.com e mostre a resposta abaixo dele.
  5. Automação: barra lateral → **Automation** → **New rule** → escolha o perfil do Threads (o passo "o que a regra faz" é pulado: no Threads só há resposta pública) → escolha o post. No canvas, escreva a palavra-chave no gatilho e o texto em **Reply to comment** → salve e ative.
  6. Com outra conta, responda ao post no threads.com usando a palavra-chave. Mostre a resposta automática aparecendo abaixo dela.
- **Limite:** o Threads não tem mensagem privada na API. O fluxo de um post do Threads só oferece **Reply to comment**; os passos de DM, card e condição não aparecem e, se vierem de um modelo de fluxo, são salvos mas não rodam.

#### `threads_read_replies`

- **Para que serve:** trazer para a Caixa de entrada as respostas que outras pessoas deixam nos posts do perfil. Chegam na hora pelo webhook `replies` do Threads (`/webhooks/threads/`); como reserva, pela leitura a cada 5 minutos: `GET /me/threads` (posts recentes) e `GET /{post}/conversation` (respostas de cada um).
- **Texto para enviar:**

```
Connekt Flow brings the replies that other people leave on a connected Threads
profile's posts into its inbox, so the team can read and answer them in one
place. We read the replies under the user's own recent posts only, and show the
author's username, the reply text, its time and the post it belongs to. We do
not read replies on other people's posts.
```

- **Gravação:**
  1. Conecte o perfil do Threads, mostrando `threads_read_replies` na tela de permissões.
  2. Com outra conta, responda a um post do perfil no threads.com.
  3. Barra lateral → **Inbox** → filtro **Threads**. A resposta aparece em segundos (pelo webhook); abra a entrada, mostrando o post e a resposta. Uma resposta escrita pelo próprio perfil conectado não entra no Inbox: use outra conta.
  4. Responda pela caixa de resposta (isso também demonstra `threads_manage_replies`) e mostre a resposta publicada no threads.com.
- **Estado em 01/12/2026:** `threads_read_replies` está no caso de uso e no rascunho, e o subcaso de webhooks do Threads está criado com o campo `replies` assinado. A Meta já entrega o webhook em produção, antes da aprovação, para o perfil de quem tem papel no app; o corpo traz `values` como lista de `{field, value}`, não como o objeto único do exemplo da documentação. Perfis conectados antes precisam reconectar.

#### `threads_delete`

- **Para que serve:** `DELETE /{post}` quando o usuário exclui um post publicado e mantém marcada a opção de excluir também do Threads. A Meta limita a 100 exclusões por dia por perfil.
- **Texto para enviar:**

```
When a user deletes a post in Connekt Flow that was already published to
Threads, they can choose to delete it from Threads as well, so a post
published by mistake is removed in one step instead of leaving a copy online.
In the recording, the post had been published through Connekt Flow shortly
before; after the deletion the profile on threads.com no longer shows it.
```

- **Gravação:**
  1. Conecte o perfil do Threads, mostrando `threads_delete` na tela de permissões.
  2. Publique um post como em `threads_content_publish` e mostre no threads.com.
  3. Barra lateral → **Calendar** → abra o post → **Delete**. Mantenha marcado **Also delete it from Threads** (Excluir também do Threads) e confirme.
  4. Recarregue o perfil no threads.com e mostre que o post sumiu.
- **Como funciona no código:** `providers/threads.py` pede a permissão em todo login do Threads (`required_scopes`), então o app da Meta precisa tê-la: o Threads recusa a conexão por um escopo que o app não tem. O Threads não informa quais permissões um perfil concedeu, então um perfil conectado antes mostra a opção de excluir, a Meta recusa a exclusão (o usuário vê o motivo e o registro fica) e o perfil precisa ser reconectado.
- **Antes de gravar:** item 1 da seção 2 (versão publicada em produção e perfil reconectado).

### 5.5 WhatsApp — caso de uso *Conectar-se com clientes pelo WhatsApp*

O WhatsApp conecta pelo Embedded Signup: **Social Accounts** → card **WhatsApp** → **Connect** → **Continue** abre a janela da Meta, onde a pessoa escolhe a conta do WhatsApp Business e o número.

**Conexão testada em produção em 30/11/2026**, no workspace Seven Click, com o número de gravação **+1 (555) 836-0127** (indicado pelo dono do projeto): o card ficou **Connected**, com **Messages active**, conta "7Click Soluções Corporativas". O que a janela da Meta mostra, na ordem:

1. Tela de abertura ("Conecte sua conta facilmente a 7Click Soluções Corporativas", que é o nome do portfólio) → **Continuar**.
2. **Número de telefone:** a lista traz os números de todos os portfólios que o usuário do Facebook administra, inclusive os de outras empresas, já registrados em outras integrações; não escolha um desses. Para digitar um número, deixe "Insira um novo número de telefone", troque o país na lista ao lado (ela tem busca; digite o nome do país) e só então digite o número, senão o campo o formata como brasileiro. Com o número acima a Meta não pediu código de verificação.
3. **Ativos de negócios:** portfólio e conta do WhatsApp "7Click Soluções Corporativas", já preenchidos e travados.
4. **Revisão:** o acesso pedido (empresa, conta do WhatsApp, conta de mensagens) e três permissões → **Confirmar**.
5. Tela final, com duas caixas já marcadas (identificar eventos de pedidos e leads; compartilhar eventos da API de Nuvem) → **Continuar para a configuração de recursos**. A janela fecha, a Meta abre o Gerenciador do WhatsApp em outra aba e o card aparece no Connekt Flow.

- A janela da Meta segue o idioma do perfil do Facebook, não o do Connekt Flow: para gravar em inglês, troque o idioma do Facebook antes.
- **A conferir antes de enviar:** a tela de revisão lista uma terceira permissão, "Registre eventos em nome da sua conta comercial do WhatsApp e envie esses eventos para a Meta" (`whatsapp_business_manage_events`). Ela vem da configuração do Embedded Signup (`PLATFORM_WHATSAPP_CONFIG_ID`), o código não a usa e ela não está no rascunho da análise. Ou sai da configuração, ou entra no rascunho com gravação.
- **Não testado:** se esse número recebe mensagem de um celular comum. O vídeo de `whatsapp_business_messaging` depende disso.

#### `whatsapp_business_management`

- **Para que serve:** trocar o código do cadastro por um token da empresa (`GET /oauth/access_token`), `GET /{waba}/phone_numbers`, `POST`, `GET` e `DELETE /{waba}/subscribed_apps`, e `GET` e `POST /{waba}/message_templates` (listar e criar modelos de mensagem).
- **Também usada para editar o perfil da empresa:** `GET` e `POST /{phone-number-id}/whatsapp_business_profile` com `about`, `description`, `vertical`, `address`, `email` e `websites` (menu da conta → **Editar perfil da empresa**, `apps/social_accounts/whatsapp_business_profile.py`). O texto abaixo não cita esse uso: num próximo envio da análise, acrescentar.
- **Texto para enviar:**

```
A business connects its WhatsApp Business Account to Connekt Flow through
Embedded Signup. With whatsapp_business_management the business sees the message
templates of its WhatsApp Business Account, with their review status, and
creates new text templates from Connekt Flow; in the recording a template is
created, listed as "In review" and then shown in WhatsApp Manager. During the
connection, in steps that happen on our server and are not visible on screen, we
also use this permission to confirm that the phone number the business chose
belongs to that WhatsApp Business Account and to subscribe the account to our
webhooks, so the customer messages it receives reach the business's inbox. We
remove that subscription when the business disconnects.
```

- **Gravação:**
  1. Barra lateral → **Social Accounts** → **WhatsApp** → **Connect** → **Continue**. Percorra a janela do Embedded Signup, escolhendo a conta e o número.
  2. Mostre a mensagem de sucesso e o card do WhatsApp com o número.
  3. No card do WhatsApp, abra **More actions** (Mais ações) → **Message templates** (Modelos de mensagem). Mostre a lista de modelos da conta com o status de cada um.
  4. Em **New template** (Novo modelo), preencha nome, categoria, idioma e mensagem e clique em **Send for review** (Enviar para revisão). Mostre o aviso de envio e o modelo novo na lista, em análise.
- **Limite:** o app cria modelos só de texto, sem variáveis. O envio de um modelo aprovado é feito pelo Inbox e pertence a `whatsapp_business_messaging`.

#### `whatsapp_business_messaging`

- **Para que serve:** `POST /{phone-number}/messages` (texto dentro da janela de 24 horas, e modelo aprovado com `type: template` a qualquer momento), `POST /{phone-number}/register`, `GET /{phone-number}?fields=id,display_phone_number,verified_name,platform_type,quality_rating`, `GET /{phone-number}/whatsapp_business_profile`, `GET /{media}` para baixar anexos recebidos, e o campo de webhook `messages`.
- **Texto para enviar:**

```
Connekt Flow gives a business one inbox for its customer conversations. With
whatsapp_business_messaging the business's team receives the WhatsApp messages
customers send to its number and replies to them from Connekt Flow within the
24-hour customer service window. In the same conversation, the team member can
also pick one of the business's approved message templates and send it to that
one customer. The account card shows the number's display name and number. When
the number is connected we also register it on the Cloud API, a step that
happens on our server and is not visible on screen. Connekt Flow does not send
bulk messages: every message is sent by a person, to one customer, from that
customer's conversation.
```

- **Gravação:**
  1. Conecte o número como acima.
  2. De um celular pessoal, envie uma mensagem de WhatsApp para o número da empresa.
  3. Barra lateral → **Inbox** → canal **WhatsApp**. Abra a mensagem.
  4. Digite a resposta em **Reply** e clique em **Send message**.
  5. Na mesma gravação, mostre o WhatsApp do celular pessoal (ou o WhatsApp Web) recebendo a resposta.
  6. Na caixa de resposta, clique em **Send a template** (ao lado das abas da caixa de resposta), na janela que abre, clique em **Send** no modelo aprovado (preencha as variáveis se houver). Mostre a bolha "Template: nome" na conversa e o celular recebendo o modelo. Só aparecem modelos aprovados sem cabeçalho de mídia e sem variável no cabeçalho ou em botão; as variáveis do texto são preenchidas na janela.

### 5.6 Meta Ads — caso de uso *Criar e gerenciar anúncios com a API de Marketing*

O Meta Ads conecta no seu próprio card: **Social Accounts** → **Meta Ads** → **Connect** → **Continue** → login do Facebook. Ele pede `ads_management`, `ads_read`, `business_management`, `pages_show_list` e `pages_manage_ads`. Depois do login, a tela de configurações pede a conta de anúncios, o Pixel e a Página.

#### `ads_read`

- **Para que serve:** `GET /{campanha ou conta de anúncios}/insights`, com detalhamento por idade e sexo e por posicionamento.
- **Texto para enviar:**

```
Connekt Flow shows a business the results of its Meta ad campaigns. With
ads_read we read the insights of the ad account the user selected (spend,
impressions, reach, link clicks, CTR, cost per click, purchases, leads and
ROAS), for the account, per campaign and per ad.
```

- **Gravação:**
  1. Conecte o Meta Ads, mostrando a tela de permissões, e escolha a conta de anúncios.
  2. Barra lateral → **Ads**. Mostre os totais e a tabela de campanhas.
  3. Abra o menu de uma campanha → **See campaign details** (Ver detalhes da campanha). Mostre os detalhamentos por anúncios, idade e sexo, e posicionamentos.

#### `ads_management`

- **Para que serve:** `GET /me/adaccounts`, `GET /{ad-account}/campaigns`, `/{campaign}/adsets`, `/{campaign}/ads`; para o formulário de nova campanha, `GET /{ad-account}/customaudiences`, `/{ad-account}/instagram_accounts`, `/{ad-account}?fields=min_daily_budget` e `GET /search` (`adinterest`, `adlocale`, `adgeolocation`); `POST /{ad-account}/campaigns`, `/adsets`, `/adimages`, `/adcreatives`, `/ads`; `POST /{objeto}` para renomear, pausar, ativar, arquivar e mudar o orçamento; `DELETE /{objeto}` apenas para desfazer uma criação que falhou no meio.
- **Texto para enviar:**

```
Connekt Flow lets a business create and manage simple Meta ad campaigns without
leaving the tool it uses for its organic posts. The user picks an objective,
daily budget, period, audience (countries, age, gender, languages, interests),
image, text and destination link, and we create the campaign, ad set, creative
and ad, always paused so the user reviews it before spending. The campaign's
Edit screen then lets the user change it after it is created: in the recording
we change the ad set's end date and save it.
```

- **Gravação:**
  1. Conecte o Meta Ads, mostrando a tela de permissões, e escolha a conta de anúncios e a Página.
  2. Barra lateral → **Ads** → **New campaign** (Nova campanha). Percorra as cinco etapas (Campaign, Audience, Where it appears, Budget and launch, Review) com **Next**, mostrando a prévia do anúncio ao lado, e clique em **Create paused campaign** (Criar campanha pausada).
  3. Mostre a nova campanha na tabela e depois a tela de resultados dela.
  4. Abra **Edit campaign** (Editar campanha): renomeie, mude o orçamento diário e clique em **Save**.
  5. Abra o menu da campanha → **Open in Meta Ads Manager** (Abrir no Gerenciador de Anúncios da Meta) e mostre a mesma campanha lá.

#### `pages_manage_ads`

- **Para que serve:** publicar o anúncio como a Página: o `object_story_spec.page_id` do criativo em `POST /{ad-account}/adcreatives`.
- **Texto para enviar:**

```
An ad created in Connekt Flow is published as the business's Facebook Page. With
pages_manage_ads we create the ad creative on behalf of the Page the user
selected in the Meta Ads settings screen; in the recording, Meta's own ad
preview shows that Page as the advertiser.
```

- **Gravação:** a gravação de `ads_management`, com a legenda "The ad is created as the Facebook Page selected in settings" no passo 2, e a **Preview** (Prévia) do anúncio mostrada no final, com o nome da Página.

#### Marketing API Access Tier

- **Para que serve:** os limites de requisições e o número de contas de anúncios que o app pode atender. Antes se chamava "Ads Management Standard Access".
- **Exigência:** 500 chamadas bem-sucedidas à API de Marketing nos últimos 15 dias, com taxa de erro abaixo de 15% nas últimas 500. Usar as telas de Anúncios todos os dias com uma conta de anúncios real chega lá: cada visita à lista de campanhas e aos detalhes de uma campanha faz várias chamadas.
- **Texto para enviar:**

```
Connekt Flow manages ad accounts on behalf of many businesses, each with its own
campaigns and reports. We request full access to the Marketing API so those
businesses can read their results and manage their campaigns without hitting the
development rate limits.
```

- **Gravação:** não é pedida; o painel lista apenas o caso de uso, as chamadas de teste e as perguntas de tratamento de dados.

## 6. Recursos que o código usa

Um recurso é solicitado separadamente das permissões. Nenhum destes está no rascunho (30/11/2026). Para os três primeiros da tabela, o painel oferece **Adicionar à análise do app** na aba Permissões e recursos do caso de uso; a ferramenta de desenvolvedor da Meta recusa o mesmo pedido ("Standard access is not set up"), então é pelo painel. Ao adicionar Business Asset User Profile Access, o painel avisa que ele entra também nos outros casos de uso que o listam (Páginas, Messenger, Marketing).

| Recurso | Tela que depende dele | Estado no app | O que fazer |
|---|---|---|---|
| **Instagram Public Content Access** | Radar → Pesquisa no Instagram → **Hashtags** (`GET /ig_hashtag_search`, `/{hashtag}/top_media`, `/recent_media`) | Não configurado. Item opcional do caso de uso do Instagram | Adicionar no caso de uso do Instagram e solicitar, ou aceitar que a aba Hashtags fique desligada para os clientes |
| **Page Public Metadata Access** | Seletor de local do composer para Facebook e Instagram (`GET /pages/search`) | Não está em nenhum caso de uso que o app tem ou pode adicionar | Perguntar ao suporte da Meta como solicitar para este tipo de app, ou deixar o seletor desligado: ele já avisa o usuário de que a busca não está liberada |
| **Human Agent** | Responder a uma mensagem do Messenger ou do Instagram entre 24 horas e 7 dias depois de o cliente escrever | Não configurado. Item opcional dos casos de uso do Messenger e do Instagram. A configuração do app está desligada | Solicitar só quando a resposta em 7 dias for desejada, e então ligar `PLATFORM_FACEBOOK_HUMAN_AGENT_ENABLED` |
| **Business Asset User Profile Access** | O nome do cliente no inbox e nas automações (`GET /{psid}` e `GET /{igsid}`) | Não configurado. Item opcional dos casos de uso de Páginas, Messenger, Instagram e Marketing | A referência de perfil do Messenger da Meta lista este recurso como exigido para `name`. Solicitar junto com as permissões de mensagens |

### Texto e gravação de cada um

**Instagram Public Content Access**

Texto para enviar:

```
In Connekt Flow's Radar screen, a business searches a hashtag to see the top and
recent public posts that use it. Our users do this to follow their own campaign
hashtags, find the entrants of their contests and understand what their audience
is posting about before planning their content. We show the caption, media,
date, like and comment counts and a link to the post on Instagram.
```

Gravação: barra lateral → **Radar** → **Instagram research** → aba **Hashtags**. Digite uma hashtag, escolha **Most popular** (Mais populares), clique em **Search** (Buscar), mostre a grade e abra um resultado no Instagram.

**Page Public Metadata Access**

Texto para enviar:

```
When composing a post, a Connekt Flow user can add a location. We use the Pages
Search API to find the place by name and show its name and address so the user
picks the right one. The chosen place is attached to the Facebook or Instagram
post being published.
```

Gravação: no composer, selecione uma Página, abra **Customization** (Personalização) → **Location** (Localização), digite o nome de um local, escolha um resultado, publique e mostre o post no Facebook com o local.

**Human Agent**

Texto para enviar:

```
Some customer questions cannot be answered within 24 hours, for example when
they arrive on a weekend or need a check with another team. With Human Agent, a
person on the business's team can answer from the Connekt Flow inbox up to 7
days after the customer's message. Automated replies in Connekt Flow never use
this tag.
```

Gravação: abra no inbox uma mensagem do Messenger ou do Instagram com mais de 24 horas, mostre o aviso sobre a resposta de atendimento humano, digite e envie a resposta e mostre-a chegando do lado do cliente.

**Business Asset User Profile Access**

Texto para enviar:

```
Connekt Flow shows the name of the person who sent a message to the business in
the inbox, so the team knows who they are talking to, and lets the business use
the person's first name in its automatic replies.
```

Gravação: a gravação de `pages_messaging`, parando no cabeçalho da conversa, onde aparece o nome do cliente.

## 7. Ordem do trabalho

1. Publicar em produção a versão que pede `threads_delete` e reconectar o perfil do Threads.
2. Publicar em produção a versão que pede `instagram_manage_contents` e reconectar a conta do Instagram.
3. Preparar o que as gravações usam (seção 3): Página de teste com Instagram profissional, perfil do Threads como testador, número de WhatsApp, conta de anúncios, e a conta de uma segunda pessoa para comentar e mandar mensagens.
4. Gravar, um arquivo por permissão. Usar as telas de Anúncios nas gravações também soma chamadas para o Marketing API Access Tier.
5. No painel, preencher cada item de *Uso permitido*, o Tratamento de dados e as Instruções da análise (seção 2).
6. Quando o Marketing API Access Tier chegar a 500 chamadas, enviar. O app está ao vivo: até a aprovação, as permissões só funcionam para quem tem papel no app.

## 8. Como mexer no app da Meta

O que cada caminho consegue fazer, para não repetir tentativas que não funcionam.

### Ferramentas de desenvolvedor da Meta (MCP `meta_developer_tools`)

- **Lê:** configurações básicas e avançadas do app, casos de uso configurados, assinaturas de webhook de Página, Instagram e WhatsApp, conformidade, estado e requisitos da análise, e o detalhe de uma permissão (`devtools_app_review`, ação `privileges`, com `permission`).
- **Não lê:** o webhook e o redirecionamento do Threads (não há tópico do Threads), a URL de exclusão de dados (volta vazia; vale o painel) e o motivo de um erro no teste de API (só devolve `ERROR`).
- **Altera pouco:** só adiciona um item ao rascunho (`devtools_app_review_manage`), adiciona caso de uso e assina webhooks. Não remove item do rascunho, não liga acesso padrão, não adiciona recursos (seção 6) e não envia a análise.
- **Confirmação:** as ações que alteram pedem uma confirmação ao usuário pela própria ferramenta. Numa sessão em que essa pergunta não chega à pessoa, a chamada volta como recusada e nada é feito; faça pelo painel.
- **Respostas grandes:** `privileges` e `requirements` devolvem a lista inteira de permissões a cada chamada. Consulte uma permissão de cada vez só quando precisar.

### Painel do app, pelo navegador

O navegador controlado pelo agente (Chrome DevTools MCP) abre sem sessão do Facebook. O dono do projeto faz o login na janela; o agente nunca digita credenciais. Para ler uma tela grande, salve o snapshot em `test_media/` (ignorado pelo git; o navegador só grava dentro do repositório) e procure nele o `uid` do botão. Clicar por JavaScript não aciona os botões do painel; use o clique da ferramenta com o `uid`.

Endereços, todos com `?business_id=1575031336120607`:

| Tela | Endereço |
|---|---|
| Casos de uso | `https://developers.facebook.com/apps/4547728542177947/use_cases/` |
| Permissões e recursos de um caso de uso | `.../use_cases/customize/permissions/?use_case_enum=<CASO>&selected_tab=permissions&product_route=use_cases` |
| Webhooks do Threads | `.../use_cases/customize/settings/?use_case_enum=THREADS_WEBHOOKS&selected_tab=settings&product_route=threads-webhooks` |
| Rascunho da análise | `.../app-review/submissions/` (o link **Avançar** abre a tela de envio, com as cinco etapas) |
| Chamadas de teste por permissão | `.../test/` |

Valores de `<CASO>`: `PAGES_API`, `FACEBOOK_MESSAGING`, `INSTAGRAM_BUSINESS`, `THREADS_API`, `MARKETING_API_ADS_MANAGEMENT`, `WHATSAPP_BUSINESS_MESSAGING`.

Como fazer cada coisa:

- **Tirar um item do rascunho, mantendo a permissão no app:** Análise do app → **remover** na linha do item → **Sim, remover**. O aviso de confirmação não diz o nome da permissão: confira a linha antes de clicar e a lista depois.
- **Pôr um item no rascunho:** na aba Permissões e recursos do caso de uso, **Adicionar à análise do app** (direto na linha, se a permissão ainda não tem acesso padrão; no menu **Ações** da linha, se já tem).
- **Cuidado com o menu Ações:** nele, **Remover** tira a permissão do app inteiro, não só da análise. Para tirar só da análise, use a tela do rascunho.
- **Conferir uso:** a mesma aba mostra as chamadas de API de cada permissão e o status **Pronto para teste**.

### Servidor

As variáveis da Meta ficam no Dokploy; `.env.dokploy` é a cópia local delas (ignorada pelo git) e mudar o arquivo não muda o servidor. Para conferir se o servidor usa os mesmos valores sem entrar nele: peça o desafio de verificação a cada webhook (`GET /webhooks/<rede>/?hub.mode=subscribe&hub.challenge=x&hub.verify_token=<token>` devolve `x` com o token certo e 403 com outro) e valide o par do app com `GET https://graph.facebook.com/<versão>/<app-id>?access_token=<app-id>|<app-secret>`. Nunca imprima os segredos ao ler o arquivo.
