# Pinterest

Estado registrado em 27 de novembro de 2026 (portal do Pinterest, pelo dono do projeto); o código foi conferido em `main` em 30/11/2026.

## Já concluído

- App "Connekt Flow" (empresa "Connekt Flow", App ID `1644732`).
- Acesso **Trial** aprovado em 26/11/2026.
- `PLATFORM_PINTEREST_APP_ID` / `PLATFORM_PINTEREST_APP_SECRET` no `.env` e no Dokploy, com `PINTEREST_API_BASE=https://api-sandbox.pinterest.com/v5`.
- Quatro redirecionamentos cadastrados, produção e localhost: `/social-accounts/callback/pinterest/` (publicação) e `/ads/pinterest/callback/` (Pinterest Ads).
- Escopos conferidos; nenhum `*_secret` é pedido.
- No código: publicação de pins, criação de board pelo composer, importação dos pins existentes, e Pinterest Ads (campanhas com público, posicionamento e lance, prévia do anúncio, promoção de pin ou de imagem enviada).

## O que o Trial permite

- Pins e boards criados existem só no **Sandbox**, visíveis apenas para quem criou.
- O Sandbox não cria pin de vídeo e não tem os endpoints de análise do pin.
- 1.000 chamadas por dia.

Por isso o Pinterest fica escondido dos clientes em `/staff/` → Plataformas até o acesso Standard.

## Pendente: acesso Standard

1. Gravar o vídeo. O Pinterest pede o fluxo do OAuth inteiro e uma ação real pela API. No Sandbox: pin só de **imagem** e sem mostrar métricas do pin. Ligar o Pinterest em `/staff/` → Plataformas só durante a gravação.
2. Enviar o pedido de acesso Standard.
3. Depois de aprovado: tirar `PINTEREST_API_BASE` do Sandbox no Dokploy e mostrar o Pinterest para os clientes.

## O que o código pede

| Conexão | Arquivo | Escopos |
|---|---|---|
| Publicação | `providers/pinterest.py` | `user_accounts:read`, `boards:read`, `boards:write`, `pins:read`, `pins:write` |
| Pinterest Ads | `providers/pinterest_ads.py` | `user_accounts:read`, `ads:read`, `ads:write`, `pins:read`, `pins:write`, `boards:read`, `boards:write` |

O login do Ads pede os escopos de pins e boards para criar o pin que só existe no anúncio, a partir de uma imagem enviada.
