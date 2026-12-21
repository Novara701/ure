# U-R-E, the Universal Research Engine

Ask a question, get a report where every passage links to the source it was copied from, and every source carries a label that says what could be confirmed about it.

U-R-E chooses from ten default providers for each question. You can start without an API key. An optional language model can summarize retrieved passages.

## What it searches

| Question | Sources |
| --- | --- |
| General web and background | Mwmbl and Wikipedia, plus Brave Search and SearXNG when configured |
| Academic research | OpenAlex and Crossref, plus Europe PMC for science and health |
| Religion, law and history | Wikisource for primary texts alongside general and scholarly results |
| News and sports | GDELT, BBC News world, business and sports feeds, and Al Jazeera |
| Economic indicators | World Bank annual GDP, GDP growth, GDP per capita, inflation, unemployment and population series |

For example, try “What does the Bible say about church leadership?”, “Latest football news” or “Compare inflation in Nigeria and Ghana from 2018 to 2023”. The World Bank lookup supports up to four named countries and two indicators. Without a year it requests five recent nonempty annual values. Open the source or export the report to see longer series.

Search planning uses English keywords. The engine merges duplicate links and DOIs and favors relevant, diverse sources. Deep and Extensive modes can follow up on recurring phrases and topics. Search previews help choose pages and plan searches. Findings come from retrieved text, provider abstracts or direct data records. The Scope section lists result counts, selected sources and failures by provider.

Coverage depends on the indexes, access rules and time budget. Reports are snapshots. They cannot guarantee complete web coverage, live scores or real-time market prices.

## Optional search services

Set environment variables before starting the server, then restart it when they change. Keep credentials server-side.

- Set `URE_BRAVE_API_KEY` for [Brave Search](https://api-dashboard.search.brave.com/documentation/services/web-search).
- Set `URE_SEARXNG_URL` to the base URL of a trusted [SearXNG instance](https://docs.searxng.org/dev/search_api) with JSON output enabled. Omit the final `/search`. This service may forward search terms to its configured engines.
- Set `URE_OPENALEX_API_KEY` if you have an OpenAlex key.
- Use `URE_DISABLE_PROVIDERS` for a comma-separated list of names as shown on the home page. For example, `URE_DISABLE_PROVIDERS="GDELT,BBC News"` turns off both providers. Names are case-insensitive.

## Run it on your phone (Termux)

    pkg update && pkg install python git
    cd ure
    pip install -r requirements.txt
    pip install pypdf          # optional: lets it read PDFs
    pip install reportlab      # optional: enables the PDF export button
    export URE_CONTACT_EMAIL=you@example.com
    python tools/live_check.py # checks the real APIs from your connection
    python run.py

Open http://127.0.0.1:8000 in the phone's browser.

The live check sends sample queries to the enabled providers. It returns a nonzero status if any check fails. A timeout or rate limit can affect a single service while other providers still work.

## Before it goes public

1. **Set your details.** The Terms and Privacy pages read these settings. Without them, the pages say no contact address has been set.

       URE_OPERATOR_NAME="Your name or organisation"
       URE_CONTACT_EMAIL=you@example.com
       URE_GOVERNING_LAW="the country or state whose law applies"   # optional

2. **Have the legal pages reviewed.** They describe what the app really does (one cookie, saved research kept for 90 days by default, search terms sent to selected services). A lawyer should still read them for your jurisdiction.
3. **Make the log claim true.** The Privacy page says server access logs are kept for `URE_LOG_RETENTION_DAYS` (default 30). Configure your web server's log rotation to match.
4. **Custom domain.** Buy a domain, point its A record at your server, and put a reverse proxy in front. With Caddy, which gets the HTTPS certificate for you:

       research.example.com {
           reverse_proxy 127.0.0.1:8000 {
               flush_interval -1
           }
       }

   `flush_interval -1` keeps the live progress stream flowing. Then set `URE_BASE_URL=https://research.example.com` and `URE_TRUST_PROXY=1`, and run one worker with several threads:

       pip install gunicorn
       gunicorn -w 1 -k gthread --threads 12 -b 127.0.0.1:8000 run:app

   A phone is fine for building. For a public site use a small server.
5. **Reports are private to the browser that made them.** There are no accounts yet. Clearing the cookie loses access to saved research.

## Typography and appearance

The interface uses locally hosted Inter and Inter Display. The report text, report titles and italic heading accent use Literata. The four variable Literata files (roman and italic, Latin and extended Latin) are served through `/fonts.css`. The browser uses system fonts if a face is unavailable. The header switch stores the selected theme in local storage. The animated sky uses local canvas graphics and CSS, and stays still under reduced motion.

## Adding a language model later

Any OpenAI-style chat completions endpoint works (Groq, OpenRouter, Cerebras, Mistral and others offer one). Set:

    URE_LLM_BASE_URL=https://example.com/v1
    URE_LLM_MODEL=model-name
    URE_LLM_KEY=your-key
    URE_LLM_LABEL="Name shown to readers"

The model only writes a short summary from passages already retrieved. Any sentence that does not cite a retrieved source is dropped, the summary is labelled as model-written, and the Privacy page changes to say a model service is used.

## How it decides

Open `/method` in the running app. It lists the exact rules for each label, which are also in `ure/verify.py`.

## Settings

All optional. See `.env.example`. Useful ones: `URE_RETENTION_DAYS`, `URE_RATE_RUNS` (research starts per browser per 10 minutes), `URE_MAX_CONCURRENT_RUNS`, `URE_FETCH_STANDARD` and `URE_BUDGET_STANDARD` (and the same for quick, deep, extensive), `URE_DISABLE_PROVIDERS`.

## Tests

    python -m unittest discover -s tests -t .

The suite covers the pipeline, source labels, network guards, web routes, form controls and visual rules. Design checks include contrast in both themes, local assets, reduced motion, and the palette in `design-system/MASTER.md`.

## Layout

    run.py                  start the app
    ure/web.py              routes, cookies, CSRF, rate limits, live events
    ure/pipeline.py         plan, search, retrieve, verify, compare, write
    ure/providers.py        general web, news, primary texts and academic search
    ure/indicators.py       World Bank series and country matching
    ure/search.py           provider selection, search limits and source ranking
    ure/net.py              guarded fetching: public addresses only, robots.txt, size limits
    ure/verify.py           labels and the rules behind them
    ure/analyze.py          clustering, independence, possible disagreements
    ure/report.py           report structure and exports
    ure/templates, static   the interface
    design-system/MASTER.md every colour, size and timing
    tools/live_check.py     checks the real APIs from your connection

## Not done yet

Following reference lists inside papers, other languages, accounts, sharing, collaboration, and a model-written analysis beyond the short summary. Retrieved sources that sit behind paywalls or logins are not read; their abstracts are used when a provider supplies one.
