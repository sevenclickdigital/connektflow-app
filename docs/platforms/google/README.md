# Google: YouTube e Google Business Profile

Estado registrado em 30 de novembro de 2026. Os escopos foram conferidos no código em `main`; **o estado do projeto no Google Cloud não foi lido por nenhum agente**: o que está abaixo vem do checklist do dono do projeto, onde nenhuma etapa do Google está marcada.

As duas redes usam as mesmas credenciais do Google Cloud: `PLATFORM_GOOGLE_CLIENT_ID` / `PLATFORM_GOOGLE_CLIENT_SECRET`.

## Já concluído

- No código: publicação e métricas nativas do YouTube, e as regras de retenção de dados do YouTube (`apps/social_accounts/youtube_compliance.py`). O passo a passo para ligar a aplicação automática dessas regras está em [`youtube-compliance-rollout.md`](youtube-compliance-rollout.md); ela nasce desligada (`YOUTUBE_COMPLIANCE_ENFORCEMENT=false`).
- Nenhuma etapa de aprovação do Google está registrada como concluída.

## Pendente

**YouTube**

1. Confirmar a configuração da API (projeto, APIs ligadas, redirecionamento `/social-accounts/callback/youtube/`, chaves no `.env` e no Dokploy).
2. Conferir as permissões contra as políticas do YouTube.
3. Gravar o vídeo da verificação do OAuth.
4. Enviar a verificação do OAuth e a auditoria de cota.

**Google Business Profile**

1. Confirmar a configuração da API (redirecionamento `/social-accounts/callback/google_business/`).
2. Conferir as permissões.
3. Gravar o vídeo da verificação do OAuth.
4. Enviar o pedido de acesso à API.

## O que o código pede

| Conexão | Arquivo | Escopos |
|---|---|---|
| YouTube | `providers/youtube.py` | `youtube.upload`, `youtube.readonly`, `youtube.force-ssl`, e `yt-analytics.readonly` quando as métricas estão ligadas |
| Google Business Profile | `providers/google_business.py` | `business.manage` |

Todos com o prefixo `https://www.googleapis.com/auth/`. APIs a ligar no projeto: YouTube Data API v3, YouTube Analytics API, My Business Account Management API, My Business Business Information API e Google My Business API.
