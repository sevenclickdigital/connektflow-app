# Blog API — instructions for the front-end agent

You are building the blog of the public site (`connektflow-site`, Astro, static build, `trailingSlash: 'always'`). The articles are written by the team inside the app and you read them over HTTP. This file is everything you need from the back-end; the implementation is in `apps/blog/` of this repository (`api.py`, `seo.py`, `services.py`) if you need to check a detail.

## The contract in one paragraph

Read-only JSON API, **no key, no cookie, GET only**. It returns only articles that are published and whose date has come: drafts and scheduled articles do not exist for you. Every answer carries `Access-Control-Allow-Origin: *`, so you may call it at build time and from the visitor's browser. Texts are in Brazilian Portuguese. Dates are ISO 8601 in UTC.

| | |
|---|---|
| Production base | `https://app.connektflow.com.br/api/blog/v1` |
| Local base | `http://localhost:8000/api/blog/v1` (six example articles, slugs starting with `exemplo-`) |
| Interactive docs | `<base>/docs` (OpenAPI: `<base>/openapi.json`) |

Keep the base in one place (an environment variable such as `BLOG_API_URL`, defaulting to production), never spread through the pages.

Production may have no articles yet. The example articles exist only where `manage.py seed_blog_placeholders` was run; ask the owner before expecting them in production. Build every page so that an empty blog renders (an empty state, no build failure).

## Endpoints

### `GET /posts/` — the list, newest first

Query: `page` (default 1), `page_size` (default 12, **capped at 50** whatever you send), `category` and `tag` (slugs).

```json
{
  "count": 6,
  "page": 1,
  "page_size": 12,
  "pages": 1,
  "next_page": null,
  "previous_page": null,
  "results": [
    {
      "slug": "exemplo-como-agendar-publicacoes-da-semana",
      "title": "Como agendar as publicações da semana em uma tarde",
      "excerpt": "Um passo a passo para sair da correria diária e deixar a semana inteira programada.",
      "url": "https://connektflow.com.br/blog/exemplo-como-agendar-publicacoes-da-semana/",
      "cover": { "url": "https://app.connektflow.com.br/media/blog/covers/….webp", "alt": "…" },
      "published_at": "2026-12-09T15:01:50.442Z",
      "updated_at": "2026-12-10T15:01:50.523Z",
      "reading_minutes": 1,
      "category": { "name": "Planejamento", "slug": "planejamento" },
      "tags": [{ "name": "Agendamento", "slug": "agendamento" }],
      "author": { "name": "Robison Borges", "avatar_url": null }
    }
  ]
}
```

`cover`, `category`, `author` and `author.avatar_url` can be `null`; `tags` can be empty. A page past the end answers 200 with empty `results`. To read the whole blog at build time, follow `next_page` until it is `null`.

### `GET /posts/latest/` — the newest few

Query: `limit` (default 3, capped at 20), `category`, `tag`, `exclude` (a slug to leave out). Answers `{ "results": [ … ] }` with the same article shape, no paging. Use it for the home page block and for "read next" on an article (`exclude=<current slug>`, optionally `category=<its category>`).

### `GET /posts/search/?q=` — search

Same paging and filters as the list, plus `q` (2 to 100 characters; shorter gives an empty page, not an error). It searches title, short description and text, in Portuguese, closest match first. This is the one endpoint meant for the browser: the site is static, so the search box calls it from the client. Debounce the input (300 ms or more) and do not search below 2 characters.

### `GET /posts/{slug}/` — one article

The list shape plus:

- `content_html`: the text as sanitised HTML (`h1`–`h6`, `p`, `strong`, `em`, `ul`, `ol`, `li`, `a`, `blockquote`, `code`, `pre`, `hr`, tables and `img`). Print it as it is, inside your own typography wrapper. Images already have absolute addresses and `loading="lazy"`; links open in a new tab. The article's title is **not** inside it: print `title` as the page's `h1` (the team writes the text's headings from `##` down).
- `content_markdown`: the source, if you prefer to render it yourself. Prefer `content_html`.
- `seo`: the page's `<head>`, described below.

An unknown, draft or scheduled slug answers **404** `{ "detail": … }`.

### `GET /categories/` and `GET /tags/`

`[{ "name": "Planejamento", "slug": "planejamento", "article_count": 2 }]`, ordered by name, only those with at least one visible article. Use them for the filter menus and for the category and tag pages.

### `GET /llms.txt` and `GET /llms-full.txt` — plain text

- `/llms.txt` is the blog as an llms.txt section: a `## Blog` heading and one `- [title](address): description` per article. The site already builds its own file in `src/pages/llms.txt.ts`: fetch this text at build time and append it there as it is.
- `/llms-full.txt` is the 30 newest articles in full Markdown. Serve it from the site at `/llms-full.txt` (fetch at build, write as it is).

Both leave out articles the team marked to stay out of search engines.

## The `seo` object: print it, decide nothing

The team fills SEO per article in the editor; whatever they leave empty already falls back to the article's title, short description and cover on the back-end. So the page prints these values and adds no logic of its own.

```json
{
  "title": "…",
  "description": "…",
  "canonical_url": "https://connektflow.com.br/blog/<slug>/",
  "robots": "index, follow, max-image-preview:large",
  "keywords": ["link na bio", "Conversão"],
  "image": { "url": "https://…", "alt": "…" },
  "open_graph": {
    "type": "article", "title": "…", "description": "…", "url": "…",
    "site_name": "Connekt Flow", "locale": "pt_BR", "image": { "url": "…", "alt": "…" },
    "published_time": "…", "modified_time": "…",
    "author": "…", "section": "…", "tags": ["…"]
  },
  "twitter": { "card": "summary_large_image", "title": "…", "description": "…", "image": { "url": "…", "alt": "…" } },
  "json_ld": [ { "@type": "BlogPosting", "…": "…" }, { "@type": "BreadcrumbList", "…": "…" } ]
}
```

What goes where:

| Value | Tag |
|---|---|
| `seo.title` | `<title>` (add the site's suffix only if the site's other pages do) |
| `seo.description` | `<meta name="description">` |
| `seo.canonical_url` | `<link rel="canonical">` |
| `seo.robots` | `<meta name="robots">` |
| `seo.keywords` | `<meta name="keywords">`, joined with `, ` (skip when empty) |
| `seo.open_graph.*` | `og:type`, `og:title`, `og:description`, `og:url`, `og:site_name`, `og:locale`, `og:image` + `og:image:alt`, and `article:published_time`, `article:modified_time`, `article:author`, `article:section`, one `article:tag` per tag |
| `seo.twitter.*` | `twitter:card`, `twitter:title`, `twitter:description`, `twitter:image` + `twitter:image:alt` |
| each item of `seo.json_ld` | its own `<script type="application/ld+json">` |

Rules:

- `image`, `author` and `section` can be `null`: leave the tag out, never print an empty one.
- When printing JSON-LD, serialise with `JSON.stringify` and replace every `<` with `\u003c` before putting it in the script tag (in Astro, `set:html` with that string). The texts come from the team's editor.
- When `seo.robots` starts with `noindex`, also keep that article out of the site's sitemap.
- `canonical_url` is normally the article's address on the site, but the team can point it elsewhere. Print what comes.

## The article's address on the site

The back-end assumes an article lives at **`https://connektflow.com.br/blog/<slug>/`**, and the canonical address, the `url` of every article, the breadcrumbs and the llms.txt links are built from that. Build the routes to match: `src/pages/blog/index.astro` and `src/pages/blog/[slug].astro`. If the site needs another path, do not work around it in the front-end: tell the owner, who changes `BLOG_SITE_URL` on the back-end.

Suggested pages, all static:

- `/blog/` (and `/blog/pagina/<n>/` if you page it): `GET /posts/`.
- `/blog/<slug>/`: `getStaticPaths` from every page of `GET /posts/`, then `GET /posts/{slug}/` for each.
- `/blog/categoria/<slug>/` and `/blog/tag/<slug>/`: from `/categories/` and `/tags/`, listing with `?category=` / `?tag=`.
- Search: a client-side box on `/blog/` calling `/posts/search/`.

## Limits and behaviour to respect

- **Rate limit:** 120 calls per minute per address. Beyond it the API answers **429** with `Retry-After: 60`. A build reads a handful of list pages plus one call per article, so fetch sequentially or with small concurrency (4 at a time is plenty), and on 429 wait for `Retry-After` and retry instead of failing the build.
- **Cache:** answers carry `Cache-Control: public, max-age=60`. Do not add cache-busting parameters.
- **The site is static:** a new or edited article appears on the site only after the next build. The search runs live and may list an article whose page was not built yet, so link search results only to slugs you built, or accept the 404 until the next deploy (ask the owner which they prefer; a deploy hook on publish does not exist yet).
- **Images** are served by the app (`…/media/blog/…`), as JPEG, PNG or WebP of up to 5 MB, in whatever size the team uploaded. Width and height are not in the API: give covers a fixed aspect ratio in CSS (`aspect-ratio: 1200 / 630`, `object-fit: cover`) to avoid layout shift, and always print the `alt`.
- **Never** show an author's e-mail or invent fields: the API returns only a name and an optional avatar. An author without a name comes as "Connekt Flow".
- **Dates:** format `published_at` in `America/Sao_Paulo` (`pt-BR`), and put the ISO value in `<time datetime>`.

## Quick check

```bash
curl -s "http://localhost:8000/api/blog/v1/posts/?page_size=2"
curl -s "http://localhost:8000/api/blog/v1/posts/latest/?limit=3"
curl -s "http://localhost:8000/api/blog/v1/posts/search/?q=agendar"
curl -s "http://localhost:8000/api/blog/v1/posts/exemplo-link-na-bio-que-converte/"
curl -s "http://localhost:8000/api/blog/v1/llms.txt"
```

Done means: the list, an article page, a category page and the search work against the local API; the article page's `<head>` holds every tag of the table above (check the built HTML, and the JSON-LD in a rich results validator); `llms.txt` carries the blog section; and the build passes with an empty blog too.
