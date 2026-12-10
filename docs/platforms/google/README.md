# Google: YouTube e Google Business Profile

Estado registrado em 30 de novembro de 2026. Os escopos foram conferidos no código em `main`; **o estado do projeto no Google Cloud não foi lido por nenhum agente**: o que está abaixo vem do checklist do dono do projeto, onde nenhuma etapa do Google está marcada.

As duas redes usam as mesmas credenciais do Google Cloud: `PLATFORM_GOOGLE_CLIENT_ID` / `PLATFORM_GOOGLE_CLIENT_SECRET` (projeto número `968399284490`, lido das credenciais em 2 de dezembro de 2026).

O que o Google analisa, o que conferir no console, o texto de cada escopo e o roteiro de gravação estão em [`oauth-verification.md`](oauth-verification.md).

## Já concluído

- No código: publicação e métricas nativas do YouTube, e as regras de retenção de dados do YouTube (`apps/social_accounts/youtube_compliance.py`). O passo a passo para ligar a aplicação automática dessas regras está em [`youtube-compliance-rollout.md`](youtube-compliance-rollout.md); ela nasce desligada (`YOUTUBE_COMPLIANCE_ENFORCEMENT=false`).
- Nenhuma etapa de aprovação do Google está registrada como concluída.

## Pendente

**YouTube**

1. Confirmar a configuração da API (projeto, APIs ligadas, redirecionamento `/social-accounts/callback/youtube/`, chaves no `.env` e no Dokploy).
2. Conferir as permissões contra as políticas do YouTube.
3. Gravar o vídeo da verificação do OAuth.
4. Enviar a verificação do OAuth e a auditoria de cota.
5. Publicar o site com os termos que citam os Termos de Serviço do YouTube: o trecho foi escrito em 2 de dezembro de 2026 no repositório `connektflow-site` (`src/pages/termos.astro`, seção 4), ainda sem commit nem deploy.

**Google Business Profile**

1. Confirmar a configuração da API (redirecionamento `/social-accounts/callback/google_business/`).
2. Conferir as permissões.
3. Gravar o vídeo da verificação do OAuth.
4. Confirmar no console se o acesso à API já foi concedido (cota de 300 por minuto): a cópia local do banco de produção, de dezembro de 2026, tem contas `google_business` conectadas, o que só acontece com o acesso liberado. Se não, enviar o pedido.

## O que o código pede

| Conexão | Arquivo | Escopos |
|---|---|---|
| YouTube | `providers/youtube.py` | `youtube.upload`, `youtube.readonly`, `youtube.force-ssl` (comentários e, pelo menu da conta, os dados do canal: `channels.update` com `part=brandingSettings`, descrição, palavras-chave e país, 50 unidades de cota por salvamento), e `yt-analytics.readonly` quando as métricas estão ligadas |
| Google Business Profile | `providers/google_business.py` | `business.manage`: locais, publicações, fotos e métricas; ler e responder avaliações (API v4, `reviews.list` e `reviews.updateReply`); ler e alterar o perfil (Business Information API, `locations.patch`: descrição, telefones, site, aberto ou fechado temporariamente, horário e horários especiais) |

Todos com o prefixo `https://www.googleapis.com/auth/`. APIs a ligar no projeto: YouTube Data API v3, YouTube Analytics API, My Business Account Management API, My Business Business Information API e Google My Business API.
