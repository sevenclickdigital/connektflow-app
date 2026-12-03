# Plataformas: apps de desenvolvedor, permissões e aprovações

Tudo o que diz respeito às plataformas externas fora do código: o app registrado em cada uma, o que ele pede, o que já foi aprovado e o que falta. Uma pasta por empresa.

Um agente que receba um pedido sobre uma plataforma lê a pasta dela antes de agir e a atualiza na mesma sessão quando o estado mudar. Como configurar um app do zero (para quem instala o projeto) está no `README.md` da raiz, seção *Platform Credentials*; aqui fica o estado dos apps do Connekt Flow.

| Pasta | Empresa | O que cobre | Arquivos |
|---|---|---|---|
| [`meta/`](meta/) | Meta | Páginas do Facebook, Messenger, Instagram, Threads, WhatsApp, Meta Ads | [`app-review.md`](meta/app-review.md): estado do app, cada permissão e recurso, pendências e como mexer no painel. [`analytics-manual-tests.md`](meta/analytics-manual-tests.md): testes manuais das métricas |
| [`google/`](google/) | Google | YouTube, Google Business Profile | [`README.md`](google/README.md): estado e escopos. [`oauth-verification.md`](google/oauth-verification.md): verificação do OAuth, auditoria do YouTube e roteiro de gravação. [`youtube-compliance-rollout.md`](google/youtube-compliance-rollout.md): políticas de retenção do YouTube |
| [`tiktok/`](tiktok/) | TikTok | Publicação, comentários e anúncios | [`README.md`](tiktok/README.md) |
| [`linkedin/`](linkedin/) | LinkedIn | Perfil pessoal e página da empresa | [`README.md`](linkedin/README.md) |
| [`pinterest/`](pinterest/) | Pinterest | Pins e Pinterest Ads | [`README.md`](pinterest/README.md) |
| [`x/`](x/) | X | Publicação e métricas | [`README.md`](x/README.md) |
| [`unsplash/`](unsplash/) | Unsplash | Busca de fotos no composer | [`README.md`](unsplash/README.md) |

Sem pasta, porque não têm app de desenvolvedor nem análise: **Bluesky** (o usuário informa o handle e uma senha de app), **Mastodon** (o sistema registra o app OAuth em cada instância ao conectar) e **DEV.to** (o usuário cola uma chave de API). As três funcionam em produção.

[`api-approvals.md`](api-approvals.md) é outra coisa: a lista de caixas que o dono do projeto marca para acompanhar todas as aprovações. Ela leva só linhas de caixa, nunca explicação; a explicação fica na pasta da empresa.

## Regras para estes arquivos

- Cada fato de estado leva a data em que foi lido e onde (painel, ferramenta, código). O que não foi conferido é dito como não conferido.
- Item resolvido sai da lista de pendências e vira estado.
- Segredos nunca entram aqui: só o nome da variável de ambiente.
- Vídeos de análise ficam em `~/Desktop/videos/<plataforma>/`, só a versão final de cada um.
- Antes de remover qualquer coisa de um pedido de análise no painel de uma plataforma, confirme com o dono do projeto.
