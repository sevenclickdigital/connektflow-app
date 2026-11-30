# TikTok

Estado registrado em 30 de novembro de 2026. O estado do app vem do que o dono do projeto fez nos portais do TikTok nessa data; o do código foi conferido em `main`.

## Situação

Há dois caminhos, e o projeto está **no meio da troca do primeiro pelo segundo**:

| | App de conteúdo (portal de desenvolvedores) | API for Business |
|---|---|---|
| Portal | developers.tiktok.com | ads.tiktok.com/marketing_api/apps |
| Host da API | `open.tiktokapis.com` | `business-api.tiktok.com` |
| O que faz | Login Kit + Content Posting API: publicar vídeo e ler estatísticas | Accounts API: publicar, **comentários** (listar e responder), insights; e anúncios no mesmo app |
| App "Connekt Flow" | Criado, em Sandbox, com as chaves do Sandbox no `.env` e no Dokploy | Criado e enviado para aprovação em 30/11/2026; status "Pending", sem App ID nem Secret até aprovar |
| Código | `providers/tiktok.py` fala com este | Nada escrito ainda |

A decisão de 30/11/2026 foi mudar para a API for Business, porque só ela tem comentários ao lado de publicação e insights, e pedir anúncios no mesmo app. O app de conteúdo fica abandonado depois da troca.

## Já concluído

- Cadastro de desenvolvedor na API for Business: nome legal 36.582.545 Robison Felipe Borges da Veiga, site connektflow.com.br, região LATAM, serviços Accounts e Reporting.
- App "Connekt Flow" criado e enviado para aprovação na API for Business (30/11/2026).
- Escopos pedidos nesse app: contas do TikTok (usuário da conta, mídia da conta, comentários, publicar conteúdo); gerenciamento de conta de anúncios (informações, termos, Business Center); gerenciamento de anúncios (campanha, grupo de anúncios, anúncio); relatórios (consolidado, insights de anúncios); criativos (imagem, vídeo, relatório de criativos).
- Redirecionamentos cadastrados: titular da conta `https://app.connektflow.com.br/social-accounts/callback/social1/`; anunciante `https://app.connektflow.com.br/ads/social1/callback/` (**esta rota ainda não existe no código**).
- App de conteúdo em Sandbox: Login Kit e Content Posting API com Direct Post, usuário-alvo `sevenclickdigital`, e dois vídeos de demonstração gravados em `~/Desktop/videos/tiktok/` (`parte-1-conectar-publicar.mp4`, `video-completo.mp4`).
- No código: publicação de vídeos acima de 64 MB em partes (`providers/tiktok.py`).

## Pendente

1. **Formulário de acesso à Accounts API** (exigido desde 20/03/2026): não confirmado como enviado.
2. Aprovação do app na API for Business.
3. Depois de aprovado: `PLATFORM_TIKTOK_CLIENT_KEY` / `PLATFORM_TIKTOK_CLIENT_SECRET` com o App ID e o Secret novos, no `.env` e no Dokploy.
4. Verificar no TikTok o domínio que serve os vídeos (registro DNS TXT). Falta decidir qual domínio serve a mídia em produção.
5. Reescrever a integração para a API for Business e criar a rota `/ads/social1/callback/`.
6. Testar com conta Business e com conta pessoal.
7. Esconder o TikTok em produção (`/staff/` → Plataformas) enquanto o app de Sandbox estiver abandonado: ele foi deixado visível para a gravação.

## O que o código pede hoje

`providers/tiktok.py`, contra `open.tiktokapis.com/v2`: `user.info.basic`, `video.publish`, `video.upload`, e `video.list` só quando as métricas do TikTok estão ligadas. O redirecionamento usa `social1` em vez de `tiktok`, porque o TikTok recusa URIs com o nome da marca. O TikTok chama o identificador do app de **Client Key**.

## O que muda na reescrita

Pela referência oficial da API for Business:

- Vídeo só por URL pública de um domínio verificado; não há envio de arquivo.
- Não há nível de privacidade: o post é público.
- 15 vídeos por dia por conta.
- Token de acesso vale 1 dia; o de renovação, 1 ano.
- Toda chamada leva `business_id`, que é o `open_id` do token.
- Os insights chegam com 24 a 48 horas de atraso.

A documentação oficial só carrega por JavaScript; o conteúdo vem em JSON de `https://business-api.tiktok.com/gateway/api/doc/client/node/get/v2/?language=ENGLISH&doc_id=<id>&version=1.3`.
