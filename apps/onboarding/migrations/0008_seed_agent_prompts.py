"""The first requests customers can hand to their AI agent.

They are the operator's to edit or remove afterwards (the "Agent requests"
screen of the administrative area), so they are only written into an empty
table. Written in Portuguese, the product's default language, as the rest of
what the operator writes.
"""

from django.db import migrations

# What every request opens with: the agent works through the connection, on
# the right brand, and writes with the brand's own voice.
INTRO = (
    "Use o conector do Connekt Flow (MCP) para este trabalho. Comece com list_brands, "
    "encontre a marca {marca} e passe o brand_id dela em todas as chamadas. "
    "Leia get_brand_profile antes de escrever, para seguir o tom de voz, o público e as palavras da marca."
)

# (pages, category, title, description, body after the intro)
PROMPTS = [
    (
        ("ideas", "calendar", "dashboard"),
        "Planejamento",
        "Ideias para os próximos dias",
        "Uma lista de pautas já gravada no quadro de ideias.",
        "Crie [[Quantidade de ideias: 7 | 10 | 15 | 20]] ideias de conteúdo para [[Período: a próxima semana | os próximos 15 dias | o próximo mês]], "
        "pensadas para {redes}. Tema ou campanha em foco: [[Tema ou campanha]].\n\n"
        "Use list_accounts para ver as redes conectadas e list_ideas para não repetir o que já existe. "
        "Grave cada ideia com create_idea: um título curto, a descrição com o gancho, o formato sugerido "
        "(carrossel, reels, story ou imagem) e a rede, e o dia sugerido em target_date. "
        "No fim, me mostre a lista com os dias.",
    ),
    (
        ("calendar", "ideas"),
        "Planejamento",
        "Calendário editorial do mês",
        "Um plano de publicações distribuído pelos dias do mês.",
        "Monte um calendário editorial para {mes} com [[Publicações por semana: 3 | 5 | 7]] publicações por semana em {redes}. "
        "Equilibre conteúdo que ensina, que aproxima e que vende.\n\n"
        "Veja com list_posts o que já está agendado para não sobrepor, e grave cada pauta com create_idea, "
        "com o dia em target_date e, na descrição, a rede, o formato e o objetivo da publicação. "
        "No fim, me mostre o calendário semana a semana.",
    ),
    (
        ("dates", "calendar", "ideas"),
        "Planejamento",
        "Conteúdo para uma data especial",
        "Pautas para aproveitar uma data comemorativa.",
        "Planeje o conteúdo da marca para [[Data ou ocasião]]: uma publicação de aquecimento, uma no dia e uma depois, para {redes}.\n\n"
        "Grave cada uma com create_idea, com o dia em target_date e, na descrição, o gancho, o formato e a chamada para ação. "
        "Diga qual arte cada publicação precisa.",
    ),
    (
        ("ideas", "calendar"),
        "Textos",
        "Transformar ideias em rascunhos",
        "Escreve as legendas das ideias que já estão no quadro.",
        "Pegue as [[Quantidade: 3 | 5 | 10]] ideias mais recentes do quadro (list_ideas) e escreva a legenda de cada uma para {redes}.\n\n"
        "Use list_accounts para achar o social_account_id de cada rede e grave cada legenda com create_draft. "
        "Não agende nada: deixe como rascunho para eu revisar. No fim, liste os rascunhos criados.",
    ),
    (
        ("calendar", "ideas", "templates"),
        "Textos",
        "Legenda para uma publicação",
        "Uma legenda no formato e com o objetivo que você escolher.",
        "Escreva a legenda de uma publicação sobre [[Assunto da publicação]], no formato [[Formato: carrossel | reels | story | imagem única]], "
        "com objetivo de [[Objetivo: engajamento | vendas | autoridade | alcance]], para {redes}.\n\n"
        "A primeira linha precisa prender a atenção, o texto termina com uma chamada para ação e as hashtags vão no fim. "
        "Me mostre 3 versões. Depois que eu escolher, grave a escolhida com create_draft "
        "(o social_account_id vem de list_accounts), sem agendar.",
    ),
    (
        ("calendar", "templates"),
        "Textos",
        "Ajustar um texto",
        "Reescreve um texto seu sem perder a voz da marca.",
        "Ajuste o texto abaixo para ficar [[Ajuste: mais curto | mais direto | mais informal | mais persuasivo | sem erros de português]], "
        "mantendo a voz da marca.\n\n"
        "Texto: [[Texto a ajustar]]\n\n"
        "Me mostre 3 versões e diga o que mudou em cada uma. Não grave nada no Connekt Flow.",
    ),
    (
        ("ideas", "calendar", "templates"),
        "Textos",
        "Texto de carrossel, slide a slide",
        "O texto de cada slide e a legenda que acompanha.",
        "Escreva um carrossel de [[Número de slides: 5 | 7 | 10]] slides sobre [[Assunto do carrossel]] para {redes}.\n\n"
        "Para cada slide, entregue o título (até 8 palavras) e o texto de apoio (até 25 palavras). "
        "O primeiro slide é o gancho e o último é a chamada para ação. Escreva também a legenda. "
        "Grave tudo com create_idea, com os slides numerados na descrição.",
    ),
    (
        ("ideas", "calendar", "templates"),
        "Textos",
        "Roteiro de Reels",
        "Um roteiro falado, cena a cena, com o texto de tela.",
        "Escreva o roteiro de um Reels de [[Duração: 15 segundos | 30 segundos | 60 segundos]] sobre [[Assunto do vídeo]] para {redes}.\n\n"
        "Entregue cena a cena: o que aparece, o que é falado e o texto de tela. Os 3 primeiros segundos são o gancho. "
        "Escreva também a legenda. Grave com create_idea, com o roteiro na descrição.",
    ),
    (
        ("calendar", "analytics"),
        "Textos",
        "Adaptar uma publicação para outras redes",
        "Reaproveita uma publicação que já saiu.",
        "Veja as últimas publicações com list_posts, escolha a que fala de [[Qual publicação]] e leia com get_post. "
        "Adapte o texto para {redes}, respeitando o tamanho e o jeito de cada rede.\n\n"
        "Grave cada adaptação com create_draft (o social_account_id vem de list_accounts), sem agendar.",
    ),
    (
        ("tasks", "calendar", "media"),
        "Artes",
        "Pedir uma arte ao time",
        "Abre uma tarefa com o briefing e os formatos da arte.",
        "Abra uma tarefa pedindo uma arte para {redes}. O que a arte deve comunicar: [[O que a arte deve comunicar]]. "
        "Prazo: [[Prazo de entrega]].\n\n"
        "Consulte list_art_formats e escolha os formatos certos para essas redes "
        "(por exemplo [[Formato: feed quadrado | feed vertical | story | capa de reels | carrossel]]). "
        "Crie a tarefa com create_task: título claro, o briefing com objetivo, texto que vai na arte, referências e o que evitar, "
        "o prazo em due_date e as artes pedidas em arts. No fim, me passe o resumo da tarefa.",
    ),
    (
        ("tasks", "calendar"),
        "Artes",
        "Briefing de arte para uma publicação pronta",
        "Parte de um rascunho e pede a arte que falta.",
        "Veja os rascunhos com list_posts, ache o que fala de [[Qual publicação]] e leia com get_post. "
        "Escreva o briefing da arte dessa publicação: a ideia visual, o texto que vai na arte "
        "(título de até 8 palavras), as cores e o estilo segundo o perfil da marca, e o que evitar.\n\n"
        "Consulte list_art_formats e crie a tarefa com create_task, com o briefing e as artes em arts.",
    ),
    (
        ("media", "calendar"),
        "Artes",
        "Escolher imagens da biblioteca",
        "Procura na biblioteca os arquivos que servem para um tema.",
        "Procure na biblioteca de conteúdo, com search_media, imagens e vídeos que sirvam para uma publicação sobre [[Assunto]].\n\n"
        "Liste os melhores com o nome e o motivo da escolha. Se nenhum servir, diga que arte precisa ser criada.",
    ),
    (
        ("tasks", "dashboard"),
        "Tarefas",
        "Organizar a semana do time",
        "Transforma o que está planejado em tarefas com checklist.",
        "Veja com list_ideas e list_posts o que está planejado para [[Período: esta semana | a próxima semana]] e, com list_tasks, o que já tem tarefa.\n\n"
        "Para cada publicação sem tarefa, crie uma com create_task: o título, o prazo em due_date e uma checklist "
        "com escrever o texto, criar a arte, revisar e agendar. No fim, liste as tarefas criadas por dia.",
    ),
    (
        ("inbox", "dashboard"),
        "Atendimento",
        "Responder a caixa de entrada",
        "Deixa as respostas em rascunho para você aprovar.",
        "Leia com list_inbox_messages as mensagens e comentários ainda sem resposta de {redes} e escreva uma resposta para cada um, "
        "no tom de voz da marca, com create_reply_draft.\n\n"
        "Não envie nada (não use send_reply): deixe tudo em rascunho para eu aprovar. "
        "Separe e me avise sobre reclamações, pedidos de orçamento e qualquer assunto que precise de uma pessoa.",
    ),
    (
        ("analytics", "dashboard"),
        "Resultados",
        "O que funcionou no período",
        "Um resumo dos números com o que repetir e o que mudar.",
        "Analise os resultados de {redes} em [[Período: os últimos 7 dias | os últimos 30 dias | os últimos 90 dias]]. "
        "Use list_accounts e get_account_analytics para os números de cada conta, e list_posts com get_post_analytics para as publicações.\n\n"
        "Me entregue: as 3 publicações que mais renderam e o que elas têm em comum, as 3 que menos renderam, "
        "os melhores dias e horários, e 5 recomendações práticas para o próximo período. Use só os números que o Connekt Flow devolver.",
    ),
    (
        ("dashboard",),
        "Resultados",
        "Resumo da semana",
        "O que saiu, o que está agendado e o que está pendente.",
        "Faça o resumo da semana da marca: o que foi publicado e como foi (list_posts e get_post_analytics), "
        "o que está agendado para os próximos 7 dias, as mensagens sem resposta (list_inbox_messages) "
        "e as tarefas atrasadas (list_tasks).\n\n"
        "Termine com as 3 coisas mais importantes para eu resolver hoje.",
    ),
    (
        ("brand_profile",),
        "Perfil da marca",
        "Preencher o perfil da marca",
        "Sugestões para cada parte que ainda falta.",
        "Veja em get_brand_profile o que está faltando no perfil e sugira como preencher, "
        "com base no site da marca ([[Site da marca]]) e nas últimas publicações (list_posts).\n\n"
        "Envie uma sugestão por seção com suggest_brand_profile. Nada é gravado até eu aceitar no Connekt Flow.",
    ),
    (
        ("ideas", "calendar", "tasks"),
        "Planejamento",
        "Campanha de lançamento",
        "As publicações da campanha, do aquecimento ao pós, e as tarefas de arte.",
        "Planeje uma campanha para [[O que será lançado ou divulgado]], com início em [[Data de início]] e duração de "
        "[[Duração: 1 semana | 2 semanas | 1 mês]], em {redes}. Divida em aquecimento, lançamento e pós-lançamento.\n\n"
        "Veja com list_posts o que já está agendado no período. Grave cada publicação com create_idea, com o dia em target_date e, "
        "na descrição, a fase da campanha, o formato, o gancho e a chamada para ação. "
        "Para cada arte necessária, crie uma tarefa com create_task (os formatos vêm de list_art_formats). "
        "No fim, me mostre a linha do tempo da campanha.",
    ),
    (
        ("ideas", "calendar"),
        "Planejamento",
        "Série de conteúdo",
        "Um quadro fixo com vários episódios já planejados.",
        "Crie uma série de conteúdo com [[Número de episódios: 4 | 6 | 8]] episódios sobre [[Tema da série]], para {redes}, "
        "com uma publicação por [[Ritmo: semana | dia]].\n\n"
        "Sugira 3 nomes para a série. Grave cada episódio com create_idea: o título com o número do episódio, a descrição com o gancho, "
        "o formato e o que o episódio entrega, e o dia em target_date. No fim, me mostre a série completa.",
    ),
    (
        ("analytics", "ideas", "calendar"),
        "Planejamento",
        "Novas ideias a partir do que mais rendeu",
        "Usa as melhores publicações como ponto de partida.",
        "Veja com list_posts e get_post_analytics as publicações de {redes} em [[Período: os últimos 30 dias | os últimos 90 dias]] "
        "e escolha as 5 que mais renderam.\n\n"
        "Para cada uma, crie 2 ideias novas que aproveitem o mesmo tema, formato ou gancho sem repetir o texto, "
        "e grave com create_idea, dizendo na descrição em qual publicação a ideia se baseia. No fim, me mostre a lista.",
    ),
    (
        ("inbox", "ideas"),
        "Planejamento",
        "Ideias a partir das perguntas dos clientes",
        "Transforma as dúvidas que chegam em pautas.",
        "Leia com list_inbox_messages as mensagens e os comentários recentes de {redes} e agrupe as dúvidas e os pedidos que mais se repetem.\n\n"
        "Para cada grupo, crie uma ideia de publicação que responda a dúvida e grave com create_idea, "
        "com o formato sugerido na descrição. No fim, me mostre os grupos e quantas mensagens cada um teve.",
    ),
    (
        ("calendar",),
        "Planejamento",
        "Agendar os rascunhos prontos",
        "Propõe dia e horário para cada rascunho e agenda depois do seu ok.",
        "Veja com list_posts os rascunhos da marca e o que já está agendado, e use get_account_analytics para achar os melhores horários de {redes}.\n\n"
        "Proponha um dia e um horário para cada rascunho, sem dois no mesmo horário, e me mostre a proposta. "
        "Só depois que eu aprovar, agende cada um com schedule_draft.",
    ),
    (
        ("calendar", "ideas", "templates"),
        "Textos",
        "Sequência de stories",
        "O texto de cada story, com enquete, caixinha ou link.",
        "Escreva uma sequência de [[Número de stories: 3 | 5 | 7]] stories sobre [[Assunto dos stories]], "
        "com objetivo de [[Objetivo: engajamento | vendas | bastidores | levar para o link]].\n\n"
        "Para cada story, entregue o texto de tela (até 20 palavras), o que aparece na imagem ou no vídeo "
        "e o recurso de interação (enquete, caixinha de perguntas, quiz ou link). O último tem a chamada para ação. "
        "Grave com create_idea, com os stories numerados na descrição.",
    ),
    (
        ("calendar",),
        "Textos",
        "Revisar um rascunho antes de publicar",
        "Aponta erros e melhorias sem mexer na publicação.",
        "Veja os rascunhos com list_posts, ache o que fala de [[Qual publicação]] e leia com get_post.\n\n"
        "Revise o texto: erros de português, a primeira linha, a clareza, a chamada para ação, as hashtags "
        "e se está no tom de voz da marca e no tamanho certo para a rede. "
        "Me mostre o que mudaria e a versão revisada. Não altere a publicação.",
    ),
    (
        ("calendar", "ideas"),
        "Textos",
        "Hashtags para uma publicação",
        "Um conjunto equilibrado entre alcance e nicho.",
        "Sugira hashtags para uma publicação sobre [[Assunto da publicação]] em {redes}.\n\n"
        "Entregue [[Quantidade: 5 | 10 | 15]] hashtags, misturando as de grande alcance, as de nicho e as da marca, "
        "sem hashtags genéricas demais. Veja com list_posts as que a marca já usa, para manter as que fazem sentido. "
        "Não grave nada no Connekt Flow.",
    ),
    (
        ("ads",),
        "Textos",
        "Texto para um anúncio",
        "Títulos e textos em variações para testar.",
        "Escreva o texto de um anúncio de [[O que será anunciado]], com objetivo de "
        "[[Objetivo: vendas | mensagens | cadastros | visitas ao site]], para [[Público do anúncio]].\n\n"
        "Entregue 3 variações, cada uma com título (até 40 caracteres), texto principal (até 125 caracteres antes do “ver mais”), "
        "descrição e o botão de chamada para ação mais indicado. Cada variação usa um argumento diferente. "
        "Não grave nada no Connekt Flow.",
    ),
    (
        ("bio", "accounts", "brand_profile"),
        "Textos",
        "Bio do perfil",
        "A descrição do perfil em versões curtas.",
        "Escreva a bio do perfil da marca para [[Rede: Instagram | TikTok | LinkedIn | Facebook | Threads]].\n\n"
        "Diga o que a marca faz, para quem e por que escolher, e termine com uma chamada para o link. "
        "Entregue 3 versões dentro do limite de caracteres da rede. Não grave nada no Connekt Flow.",
    ),
    (
        ("bio",),
        "Textos",
        "Textos para a página de link da bio",
        "O título, a descrição e os botões da página.",
        "Sugira os textos da página de link da bio da marca: um título, uma descrição de até 2 linhas "
        "e os botões, do mais importante para o menos importante. O que a marca quer destacar agora: [[O que destacar]].\n\n"
        "Veja com list_posts as publicações recentes para sugerir botões que combinem com o que está sendo divulgado. "
        "Cada botão tem um texto de até 30 caracteres. Não grave nada no Connekt Flow.",
    ),
    (
        ("automations", "inbox"),
        "Atendimento",
        "Mensagens para uma automação de comentários",
        "A palavra-chave, a resposta pública e as mensagens privadas.",
        "Escreva os textos de uma automação que responde quem comentar em uma publicação sobre [[Assunto da publicação]] "
        "e entrega [[O que a pessoa recebe: um link | um material | um cupom | o contato de um vendedor]].\n\n"
        "Entregue: 3 palavras-chave para a pessoa comentar, 3 variações da resposta pública (curtas, para não parecer robô), "
        "a primeira mensagem privada com um botão, a mensagem de entrega e uma mensagem de lembrete para quem não respondeu. "
        "Não grave nada no Connekt Flow: eu monto o fluxo na tela de automações.",
    ),
    (
        ("inbox", "automations"),
        "Atendimento",
        "Respostas prontas para as dúvidas mais comuns",
        "Um conjunto de respostas padrão no tom da marca.",
        "Leia com list_inbox_messages as mensagens e os comentários recentes e liste as [[Quantidade: 5 | 10]] dúvidas que mais se repetem.\n\n"
        "Para cada uma, escreva uma resposta padrão curta, no tom de voz da marca. "
        "Marque as que dependem de uma informação que você não tem (preço, prazo, estoque) para eu completar. Não envie nada.",
    ),
    (
        ("tasks", "dashboard"),
        "Tarefas",
        "Tarefas atrasadas e o que fazer com elas",
        "Um resumo do que está parado, com novos prazos sugeridos.",
        "Veja com list_tasks as tarefas atrasadas e as que vencem nos próximos [[Período: 3 dias | 7 dias]], e leia cada uma com get_task.\n\n"
        "Me mostre por ordem de urgência: o que é, desde quando está parada e o que falta. "
        "Sugira um novo prazo para cada uma. Só altere com update_task depois que eu aprovar.",
    ),
    (
        ("tasks", "calendar"),
        "Tarefas",
        "Checklist de produção de uma publicação",
        "Cria a tarefa com os passos até a publicação sair.",
        "Crie com create_task uma tarefa para produzir a publicação sobre [[Assunto da publicação]], que sai em [[Data de publicação]].\n\n"
        "Coloque o prazo em due_date, dois dias antes da publicação, e adicione com add_task_checklist uma checklist com os passos: "
        "roteiro ou texto, arte ou gravação, revisão, aprovação e agendamento. No fim, me passe o resumo da tarefa.",
    ),
    (
        ("analytics", "calendar"),
        "Resultados",
        "Melhores dias e horários para publicar",
        "Onde a marca rende mais, rede por rede.",
        "Analise as publicações de {redes} em [[Período: os últimos 30 dias | os últimos 90 dias]], "
        "com list_posts e get_post_analytics, e os números das contas com get_account_analytics.\n\n"
        "Me diga, para cada rede, os 3 melhores dias e horários e os que devo evitar, com os números que sustentam a conclusão. "
        "Se houver poucas publicações para concluir, diga isso em vez de adivinhar.",
    ),
    (
        ("analytics", "dashboard"),
        "Resultados",
        "Relatório do mês",
        "Um texto pronto para enviar ao cliente ou ao time.",
        "Monte o relatório de {mes} da marca em {redes}. Use get_account_analytics para os números das contas "
        "e list_posts com get_post_analytics para as publicações.\n\n"
        "Escreva em linguagem simples, para quem não é da área: o resumo em 3 linhas, os números principais comparados com o mês anterior, "
        "as 3 melhores publicações e o porquê, o que não funcionou e o plano para o próximo mês. "
        "Use só os números que o Connekt Flow devolver.",
    ),
    (
        ("brand_profile",),
        "Perfil da marca",
        "Conferir se as publicações seguem o perfil",
        "Compara o que foi publicado com o tom de voz da marca.",
        "Leia o perfil da marca com get_brand_profile e as últimas [[Quantidade: 10 | 20]] publicações com list_posts e get_post.\n\n"
        "Me diga onde as publicações fogem do tom de voz, do público ou das palavras da marca, com exemplos, "
        "e o que no perfil está vago demais para orientar quem escreve. "
        "Se couber uma melhoria no perfil, envie com suggest_brand_profile: nada é gravado até eu aceitar.",
    ),
]


def seed(apps, schema_editor):
    AgentPrompt = apps.get_model("onboarding", "AgentPrompt")
    if AgentPrompt.objects.exists():
        return
    AgentPrompt.objects.bulk_create(
        AgentPrompt(
            pages=list(pages),
            category=category,
            title=title,
            description=description,
            body=f"{INTRO}\n\n{body}",
            position=position,
        )
        for position, (pages, category, title, description, body) in enumerate(PROMPTS, start=1)
    )


class Migration(migrations.Migration):
    dependencies = [
        ("onboarding", "0007_agent_prompt"),
    ]

    operations = [
        # Backwards leaves the rows: the table goes with 0007, and the operator may have edited them.
        migrations.RunPython(seed, migrations.RunPython.noop),
    ]
