"""Fill the blog with placeholder articles, for building the site against the API.

    manage.py seed_blog_placeholders            # create the ones that are missing
    manage.py seed_blog_placeholders --remove   # take them away again

The placeholders are recognised by their addresses (``PLACEHOLDERS``), so
running it twice creates nothing twice and ``--remove`` touches nothing the
team wrote.
"""

from datetime import timedelta
from io import BytesIO

from django.contrib.auth import get_user_model
from django.core.files.base import ContentFile
from django.core.management.base import BaseCommand
from django.db import transaction
from django.utils import timezone
from PIL import Image, ImageDraw

from apps.blog import services
from apps.blog.models import Article, ArticleImage

_COVER_SIZE = (1200, 630)
_INLINE_SIZE = (1000, 560)

#: slug, title, category, tags, the cover's two colours, short description, text.
PLACEHOLDERS = [
    (
        "exemplo-como-agendar-publicacoes-da-semana",
        "Como agendar as publicações da semana em uma tarde",
        "Planejamento",
        "Agendamento, Instagram, Produtividade",
        ((124, 58, 237), (59, 130, 246)),
        "Um passo a passo para sair da correria diária e deixar a semana inteira programada.",
        """Publicar todo dia sem planejamento cansa e derruba a qualidade. Reservar uma tarde para programar a semana resolve os dois problemas.

## 1. Comece pelos pilares de conteúdo

Escolha de três a cinco assuntos que a marca domina. Cada publicação da semana deve caber em um deles.

- **Educar:** dicas e tutoriais curtos
- **Mostrar:** bastidores e produto em uso
- **Vender:** ofertas e prova social

## 2. Distribua os formatos

{image}

Alterne carrossel, Reels e Stories ao longo da semana. Um formato só cansa o público e limita o alcance.

## 3. Agende e revise

Com tudo no calendário, revise as legendas uma última vez e deixe a aprovação do cliente para o dia seguinte.

> Planejar não tira a espontaneidade: abre espaço para ela.
""",
    ),
    (
        "exemplo-melhores-horarios-para-postar",
        "Melhores horários para postar: o que os seus números dizem",
        "Análise",
        "Métricas, Instagram, Alcance",
        ((14, 165, 233), (16, 185, 129)),
        "Tabelas prontas de horário ajudam pouco. Veja como encontrar o horário do seu público.",
        """Toda lista de "melhores horários" parte de uma média. O seu público pode ser bem diferente dela.

## Olhe para os seus dados

Compare o alcance das publicações por dia da semana e por faixa de horário nos últimos 90 dias. Três meses bastam para ver um padrão.

## Teste antes de concluir

1. Escolha dois horários candidatos
2. Publique formatos parecidos em cada um por quatro semanas
3. Compare o alcance nas primeiras 24 horas

## O que costuma mudar o resultado

| Fator | Efeito |
|---|---|
| Formato | Reels alcançam mais fora do horário de pico |
| Dia da semana | Fins de semana variam muito por segmento |
| Frequência | Publicar demais divide a atenção |
""",
    ),
    (
        "exemplo-aprovacao-de-conteudo-com-clientes",
        "Aprovação de conteúdo com clientes sem troca infinita de mensagens",
        "Agências",
        "Aprovação, Clientes, Produtividade",
        ((244, 63, 94), (249, 115, 22)),
        "Um fluxo simples de aprovação evita retrabalho e publicações paradas à espera de resposta.",
        """O conteúdo fica pronto na segunda e só vai ao ar na sexta, porque a aprovação se perdeu em uma conversa. Esse atraso tem solução.

## Um lugar só para aprovar

O cliente precisa ver a publicação como ela vai ficar, comentar e aprovar no mesmo lugar. Arquivos soltos em aplicativos de mensagem se perdem.

## Combine prazos

- Envio para aprovação até quarta-feira
- Resposta do cliente em até dois dias úteis
- Sem resposta, vale o combinado em contrato

## Registre os pedidos de ajuste

Cada pedido de alteração deve ficar junto da publicação. Assim a equipe não depende da memória de ninguém.
""",
    ),
    (
        "exemplo-responder-comentarios-mais-rapido",
        "Como responder comentários e mensagens mais rápido",
        "Atendimento",
        "Caixa de entrada, Automação, Atendimento",
        ((34, 197, 94), (132, 204, 22)),
        "Reunir as conversas em uma caixa de entrada e automatizar o repetitivo reduz o tempo de resposta.",
        """Quem pergunta o preço nos comentários quer comprar agora. Uma resposta no dia seguinte costuma chegar tarde.

## Reúna tudo em um lugar

Comentários, mensagens diretas e avaliações espalhados por vários aplicativos são a principal causa de conversa esquecida.

## Automatize o que se repete

Respostas para perguntas frequentes, como preço, horário e endereço, podem sair sozinhas. A equipe fica com as conversas que pedem atenção de verdade.

## Defina um tempo de resposta

Um prazo combinado, por exemplo **duas horas em horário comercial**, transforma boa intenção em rotina.
""",
    ),
    (
        "exemplo-link-na-bio-que-converte",
        "Link na bio: o que colocar para transformar visita em cliente",
        "Vendas",
        "Link na bio, Instagram, Conversão",
        ((168, 85, 247), (236, 72, 153)),
        "A página do link na bio é a vitrine de quem chega pelo perfil. Veja o que não pode faltar.",
        """O perfil tem um único link. A página que ele abre decide se a visita vira conversa, cadastro ou venda.

## Menos botões, mais clareza

Três a cinco botões bastam. O primeiro deve ser a ação mais importante do momento.

## O que colocar

- Contato direto, de preferência por WhatsApp
- A oferta ou o lançamento atual
- Um conteúdo gratuito em troca do contato

## Acompanhe os cliques

Sem medir, não há como saber qual botão funciona. Revise a ordem todo mês com base nos números.
""",
    ),
    (
        "exemplo-calendario-de-datas-comemorativas",
        "Datas comemorativas: como montar o calendário do ano",
        "Planejamento",
        "Calendário, Datas comemorativas, Planejamento",
        ((234, 179, 8), (249, 115, 22)),
        "Nem toda data combina com a sua marca. Aprenda a escolher as que valem uma campanha.",
        """Publicar em toda data comemorativa enche o perfil e esvazia a mensagem. Escolher bem dá mais resultado.

## Separe as datas em três grupos

1. **Comerciais:** Dia das Mães, Black Friday, Natal
2. **Do segmento:** o dia do profissional ou do produto que você vende
3. **Da marca:** aniversário da empresa e marcos próprios

## Planeje com antecedência

Campanhas grandes pedem pelo menos 30 dias de preparo. Datas menores cabem em uma publicação feita na semana.

## Reaproveite o que funcionou

Guarde os resultados de cada data. No ano seguinte, o planejamento começa do que já deu certo.
""",
    ),
]


def _picture(size, colours) -> ContentFile:
    """A diagonal blend of two colours, as a WebP file."""
    (width, height), (start, end) = size, colours
    image = Image.new("RGB", size)
    draw = ImageDraw.Draw(image)
    for x in range(width):
        share = x / (width - 1)
        draw.line(
            [(x, 0), (x, height)], fill=tuple(round(a + (b - a) * share) for a, b in zip(start, end, strict=True))
        )
    buffer = BytesIO()
    image.save(buffer, "WEBP", quality=80)
    return ContentFile(buffer.getvalue())


class Command(BaseCommand):
    help = "Create (or, with --remove, delete) the blog's placeholder articles."

    def add_arguments(self, parser):
        parser.add_argument("--remove", action="store_true", help="Delete the placeholder articles.")

    def handle(self, *args, **options):
        slugs = [row[0] for row in PLACEHOLDERS]
        if options["remove"]:
            articles = list(Article.objects.filter(slug__in=slugs))
            for article in articles:
                services.delete_article(article)
            self.stdout.write(self.style.SUCCESS(f"Removed {len(articles)} placeholder articles."))
            return
        existing = set(Article.objects.filter(slug__in=slugs).values_list("slug", flat=True))
        author = get_user_model().objects.filter(is_staff=True, is_active=True).order_by("-is_superuser", "id").first()
        created = 0
        for position, row in enumerate(PLACEHOLDERS):
            if row[0] not in existing:
                self._create(row, author, published_at=timezone.now() - timedelta(days=3 * position + 1))
                created += 1
        self.stdout.write(
            self.style.SUCCESS(f"Created {created} placeholder articles ({len(existing)} already there).")
        )

    @transaction.atomic
    def _create(self, row, author, *, published_at):
        slug, title, category, tags, colours, excerpt, text = row
        article = Article(
            title=title,
            slug=slug,
            excerpt=excerpt,
            cover_alt=title,
            focus_keyword=tags.split(",")[0].strip().lower(),
            status=Article.Status.PUBLISHED,
            published_at=published_at,
            author=author,
            category=services.category_named(category),
        )
        article.cover.save(f"{slug}.webp", _picture(_COVER_SIZE, colours), save=False)
        if "{image}" in text:
            image = ArticleImage(article=article, alt="Exemplo de imagem dentro do artigo")
            article.save()
            image.image.save(f"{slug}.webp", _picture(_INLINE_SIZE, colours[::-1]), save=True)
            text = text.replace("{image}", f"![{image.alt}]({image.image.url})")
        article.content_markdown = text
        article.save()
        services.set_tags(article, tags)
