# LinkedIn

Estado registrado em 27 de novembro de 2026 (portal do LinkedIn, pelo dono do projeto); o código foi conferido em `main` em 30/11/2026.

O LinkedIn exige **dois apps separados**: os produtos "Sign In with LinkedIn using OpenID Connect" / "Share on LinkedIn" e o "Community Management API" não podem estar no mesmo app.

## Caminho A: perfil pessoal — concluído, em produção

- App "Connekt Flow", criado em 25/11/2026, ligado à Company Page "Connekt Flow".
- Produtos: Share on LinkedIn e Sign In with LinkedIn using OpenID Connect (aprovação automática, sem vídeo nem análise).
- Escopos: `openid`, `profile`, `email`, `w_member_social`.
- Redirecionamentos de `linkedin_personal` cadastrados para produção e `localhost:8000`.
- `PLATFORM_LINKEDIN_PERSONAL_CLIENT_ID` / `_SECRET` no `.env` e no Dokploy.
- Conectar e publicar num perfil pessoal foi confirmado em produção.
- Limites deste caminho: o token dura cerca de 60 dias e não há token de renovação (o usuário reconecta); não há inbox nem leitura de comentários.

## Caminho B: página da empresa — aguardando o LinkedIn

- Segundo app "Connekt Flow" (client id `77rw4cy9tmqqov`), mesma página verificada, e-mail `contato@connektflow.com.br`.
- Redirecionamentos só de `linkedin_company`, produção e localhost.
- Formulário do nível **Development** do Community Management API enviado em 25/11/2026 (plataforma; gerenciamento e análise de página; nome legal 36.582.545 Robison Felipe Borges da Veiga, CNPJ 36.582.545/0001-09).
- Em 27/11/2026 a aba Products ainda mostrava "Review in progress". Até virar "Added", o app não tem os escopos de organização, e conectar a página cai na tela "Ocorreu um erro" do próprio LinkedIn.

Quando o Development for liberado:

1. Conferir os escopos na aba Auth.
2. Pôr `PLATFORM_LINKEDIN_COMPANY_CLIENT_ID` / `_SECRET` no `.env` e no Dokploy (ainda não estão).
3. Testar a conexão da página.
4. Gravar o vídeo do nível **Standard** (só dá para gravar depois do Development) e enviar.

## O que o código pede

| Conexão | Arquivo | Escopos |
|---|---|---|
| Perfil pessoal, app do caminho A | `providers/linkedin_personal.py` | `openid`, `profile`, `email`, `w_member_social` |
| Perfil pessoal, app do caminho B | `providers/linkedin_personal.py` | `r_basicprofile`, `w_member_social`, `r_member_social` |
| Página da empresa | `providers/linkedin_company.py` | `r_basicprofile`, `w_member_social`, `w_organization_social`, `r_organization_social`, `rw_organization_admin` |

Se só as variáveis do caminho B estiverem definidas, o sistema as reusa para o perfil pessoal.

## Pontos a cuidar

- `r_member_social` está fechado para novos apps: manter as variáveis `PLATFORM_LINKEDIN_PERSONAL_*` do caminho A, e rever os escopos pessoais do modo Community Management e o trecho do `README.md` quando o caminho B for liberado.
- As páginas são listadas por `/v2/organizationalEntityAcls` (`providers/linkedin_company.py`), endpoint antigo; a documentação atual aponta `/rest/organizationAcls`. Conferir no primeiro teste real.
- **Comentários da página na caixa de entrada:** `LinkedInCompanyProvider` herda `get_messages` do perfil pessoal, que busca as publicações de `urn:li:person:{membro}`. Para uma página, o autor tem que ser `urn:li:organization:{id}`; do jeito que está, a caixa de entrada leria os comentários das publicações do membro que conectou, não os da página. Corrigir e testar no primeiro teste real, quando o Development for liberado.
- `LinkedIn-Version: 202604` em `providers/linkedin.py`: o LinkedIn encerra cada versão cerca de um ano depois, então esta sai por volta de abril de 2027. Planejar a troca antes.
