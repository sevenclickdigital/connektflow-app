# Google: verificação do OAuth, auditoria do YouTube e roteiro de gravação

Escrito em 2 de dezembro de 2026. O que foi lido e onde está dito em cada item; o console do Google Cloud não foi aberto por nenhum agente.

## 1. O que o Google analisa, e em que ordem

O YouTube e o Perfil da Empresa usam o mesmo projeto do Google Cloud (número `968399284490`, lido do início do `PLATFORM_GOOGLE_CLIENT_ID` em `.env` e `.env.dokploy`). Um projeto tem **uma** verificação do OAuth, que cobre todos os escopos de uma vez. São três pedidos diferentes:

| Pedido | Onde | O que exige | Vídeo |
|---|---|---|---|
| Verificação do OAuth (3 escopos confidenciais do YouTube) | Google Cloud → Google Auth Platform → Central de verificação | Domínio verificado, política de privacidade, justificativa por escopo | Um link de vídeo para o projeto inteiro |
| Auditoria e extensão de cota do YouTube | [Formulário de auditoria](https://support.google.com/youtube/contact/yt_api_form) | Capturas da política de privacidade, da página inicial, dos termos, da tela de consentimento e da revogação; conta de demonstração; para envio de vídeo, uma gravação do fluxo completo até o vídeo publicado | O trecho do YouTube serve |
| Acesso à API do Perfil da Empresa | [Formulário do GBP](https://developers.google.com/my-business/content/prereqs), "Application for Basic API Access" | Perfil verificado e ativo há mais de 60 dias, site da empresa, número do projeto | Nenhum |

O acesso à API do Perfil da Empresa parece já concedido: a cópia local do banco de produção tem contas `google_business` conectadas, e sem o acesso a cota fica em 0 e nem a lista de locais responde. Falta confirmar no console (APIs e serviços → My Business Account Management API → Cotas: 300 por minuto quer dizer aprovado).

A auditoria do YouTube só é obrigatória para passar da cota padrão (10.000 unidades por dia e 100 envios de vídeo por dia, segundo a [página de cotas](https://developers.google.com/youtube/v3/guides/quota_and_compliance_audits), lida em 2 de dezembro de 2026). Ela pode ir depois da verificação do OAuth.

## 2. Conferir no console antes de gravar

- **Público:** "Em produção", não "Teste". Em teste só entram 100 usuários de teste e a autorização vence em 7 dias.
- **Marca:** nome do app "Connekt Flow", logotipo, e-mail de suporte, página inicial `https://connektflow.com.br`, política `https://connektflow.com.br/privacidade/`, termos `https://connektflow.com.br/termos/`. O nome e o logotipo do vídeo têm de ser os mesmos.
- **Domínios autorizados:** `connektflow.com.br`, com a propriedade verificada no Search Console pela mesma conta.
- **Acesso a dados:** os escopos da seção 4. A tela de consentimento do vídeo precisa mostrar os mesmos.
- **Cliente OAuth:** redirecionamentos de produção `/social-accounts/callback/youtube/` e `/social-accounts/callback/google_business/`.
- **APIs ligadas:** YouTube Data API v3, YouTube Analytics API, My Business Account Management API, My Business Business Information API, Google My Business API.

Páginas legais, lidas no site em 2 de dezembro de 2026:

- A política de privacidade cita os Serviços de API do YouTube, a Política de Privacidade do Google, a revogação em `myaccount.google.com/permissions` e o Uso Limitado. Está em ordem.
- **Os termos não citam os Termos de Serviço do YouTube.** As políticas de desenvolvedor do YouTube exigem que os termos do app digam que o usuário aceita os Termos de Serviço do YouTube (`https://www.youtube.com/t/terms`). O trecho foi escrito no repositório `connektflow-site` (`src/pages/termos.astro`, seção 4) em 2 de dezembro de 2026 e passa a valer quando o site for publicado; a auditoria pede a captura dele.

## 3. Regras do vídeo

Da [página do Google sobre o vídeo de demonstração](https://support.google.com/cloud/answer/13464321), lida em 2 de dezembro de 2026:

- Mostra o fluxo completo do app, incluindo a concessão do OAuth.
- Mostra o mesmo app enviado à verificação (nome e marca).
- A tela de consentimento aparece inteira, com os mesmos escopos do pedido, **em inglês**: o seletor de idioma fica no canto inferior esquerdo da tela do Google.
- Demonstra a função do app que usa cada escopo pedido.

Por prática dos revisores, não escrita nessa página: deixar a barra de endereço visível na tela de consentimento, para que o `client_id` apareça, e hospedar o vídeo no YouTube como "Não listado".

O app pode ficar em português. Só a tela do Google precisa estar em inglês. Enquanto o app não for verificado, o Google mostra antes "Google hasn't verified this app": clicar em "Advanced" e seguir é o esperado, e pode aparecer no vídeo.

## 4. Escopos e texto de justificativa

Lido na tela "Acesso a dados" do console em 2 de dezembro de 2026 (capturas do dono do projeto). Todos com o prefixo `https://www.googleapis.com/auth/`.

| Escopo | Classificação no console | Uso |
|---|---|---|
| `youtube.upload` | Confidencial | Envio do vídeo e da miniatura |
| `youtube.readonly` | Confidencial | Nome, foto e inscritos do canal; estatísticas dos vídeos |
| `youtube.force-ssl` | Confidencial | Ler e responder comentários |
| `yt-analytics.readonly` | Não confidencial | Relatórios do canal; só entra no pedido com as métricas do YouTube ligadas em `AnalyticsPlatformConfig` |
| `business.manage` | Não confidencial | Perfil da Empresa: locais, publicações, fotos, métricas |
| `userinfo.email`, `userinfo.profile` | Não confidencial | Entrar no Connekt Flow com o Google |

Só os três escopos confidenciais passam pela verificação. `business.manage` não passa, então a verificação do OAuth não exige vídeo do Perfil da Empresa.

O console tem um único campo "Como os escopos serão usados?", de 1000 caracteres, para os três. Texto (924 caracteres):

```text
Connekt Flow is a social media management platform. Users connect their own YouTube channel to publish videos, answer comments and see their results.

youtube.upload: uploads the video the user wrote and scheduled in Connekt Flow to the user's own channel (videos.insert), with the title, description, visibility and thumbnail the user chose. No narrower scope allows uploading.

youtube.readonly: reads the connected channel's name, picture and subscriber count to show which channel is connected, and the statistics of the videos published through Connekt Flow, for the user's own reports.

youtube.force-ssl: lists the comments on the user's videos in the Connekt Flow inbox and posts the reply the user writes (comments.insert). A read-only scope cannot post replies.

Data is shown only to the members of the user's workspace, is never sold or used for advertising, and is deleted when the user disconnects the channel.
```

Um revisor pode perguntar por que pedir `youtube.readonly` se `youtube.force-ssl` já permite ler. A resposta é que são telas diferentes; se ele insistir, o escopo pode sair do pedido sem perda de função, mudando `required_scopes`.

## 5. Roteiro de gravação

Em produção, janela do navegador inteira com a barra de endereço visível, uma tomada por rede. Cada tomada começa com a conta do Google **desconectada do Connekt Flow**, para a tela de consentimento aparecer. Os arquivos ficam em `~/Desktop/videos/google/`.

### Tomada 1: YouTube

1. Página inicial do Connekt Flow já com a sessão aberta. Mostrar o nome e o logotipo.
2. Contas → Conectar canal → YouTube.
3. Tela do Google: escolher a conta. Na tela de consentimento, trocar o idioma para **English (United States)** no canto inferior esquerdo. Parar 5 segundos com a lista de permissões inteira à vista (rolar se preciso) e a barra de endereço visível. Clicar em "Continue".
4. De volta ao Connekt Flow: o canal aparece conectado, com nome, foto e inscritos (`youtube.readonly`).
5. Novo post: escolher o YouTube, anexar um vídeo curto, preencher título e descrição, abrir a personalização do YouTube e escolher a visibilidade. Publicar agora (`youtube.upload`).
6. Esperar o post ficar como publicado, clicar em "Ver no YouTube" e mostrar o vídeo no ar, no canal.
7. Com outra conta do Google, comentar no vídeo. No Connekt Flow, abrir a Caixa de entrada, mostrar o comentário e responder. Voltar ao YouTube e mostrar a resposta abaixo do comentário (`youtube.force-ssl`).
8. Relatórios → YouTube: mostrar os cartões e o gráfico do canal (`yt-analytics.readonly`). Um canal sem histórico mostra traços; usar um canal que já tenha visualizações.
9. Contas → desconectar o YouTube, mostrando o aviso de que os dados do YouTube são apagados na hora. Depois abrir `myaccount.google.com/permissions` e mostrar que o Connekt Flow não está mais na lista. A auditoria do YouTube pede esse trecho.

### Tomada 2: Perfil da Empresa no Google (opcional)

A verificação do OAuth não a exige, porque `business.manage` não é confidencial. Serve se o Google pedir demonstração no pedido de acesso à API.

1. Contas → Conectar canal → Google Business Profile.
2. Tela de consentimento em inglês, 5 segundos parada, barra de endereço visível. "Continue".
3. Tela de escolha do local: escolher a empresa. Ela aparece conectada.
4. Novo post: escolher o Google Business, escrever o texto, anexar uma imagem e publicar agora.
5. Abrir o perfil na busca do Google ou em `business.google.com` e mostrar a atualização publicada. Uma atualização pode levar alguns minutos para aparecer; se demorar, cortar a espera.
6. Relatórios → Google Business: mostrar impressões e cliques.

### Depois de gravar

- A tomada do YouTube é o vídeo da verificação do OAuth e também a gravação que a auditoria de cota pede.
- Subir no YouTube como "Não listado" e colar o link na Central de verificação.
- Para a auditoria: capturas da política de privacidade, da página inicial com o link da política, dos termos (com o trecho do YouTube), da tela de consentimento e da revogação; e uma conta de demonstração do Connekt Flow com usuário e senha para o revisor.

## 6. Estado do console em 2 de dezembro de 2026

Das capturas do dono do projeto:

- Marca preenchida (logotipo, página inicial, política, termos, domínio `connektflow.com.br`); a Central de verificação diz que a marca foi verificada mas ainda não publicada. Enquanto não for publicada, "Prepare for verification" fica desligado.
- Público: "Em produção", tipo "Externo", 2 de 100 usuários do limite de app não verificado.
- Cliente "Connekt Flow Web" com os redirecionamentos de `google_business`, `youtube` e do login com o Google em `app.connektflow.com.br`.
- APIs com tráfego e sem erro nas últimas 24 horas: YouTube Data API v3, YouTube Analytics API, My Business Business Information API.
- Justificativa dos escopos ainda vazia.
