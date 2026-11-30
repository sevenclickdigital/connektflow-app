# X

Estado registrado em 30 de novembro de 2026, pelo checklist do dono do projeto; os escopos foram conferidos no código em `main`.

## Já concluído

- App configurado no portal de desenvolvedores do X, num **plano pago** da API (publicar com mídia exige o nível Basic ou superior).
- `PLATFORM_X_CLIENT_ID` / `PLATFORM_X_CLIENT_SECRET` são as chaves do OAuth 2.0, não a API Key / Secret do OAuth 1.0a.
- Não passa por análise nem pede vídeo.

Nada pendente.

## O que o código pede

`providers/x.py`: `tweet.read`, `tweet.write`, `users.read`, `media.write`, `offline.access`. Redirecionamento: `/social-accounts/callback/x/`. O app é cliente confidencial ("Web App, Automated App or Bot"), com permissão de leitura e escrita.

Um post leva até 280 caracteres e até 4 fotos, ou um vídeo, ou um GIF. As métricas vêm dos números públicos de cada post e da contagem de seguidores.
