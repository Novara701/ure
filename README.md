# U-R-E, the Universal Research Engine

Ask a question and read a cited answer, with the original evidence and verification details one click away.

U-R-E chooses from ten default providers for each question. You can start without an API key. Configure a hosted writer for full narrative reports. Without one, you get an evidence brief and automatic analysis of annual data.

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

For ranking questions, U-R-E searches for evidence of the requested quality. For supported roles such as athletes, military leaders and inventors, it can discover names in encyclopedia results and look for independent accounts while broader searches finish. A name or search preview alone cannot support a citation. The writer is asked to give a qualified judgment, illustrate it with an episode and weigh an alternative.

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
    export URE_CONTACT_EMAIL=you@example.com
    python tools/live_check.py # checks the real APIs from your connection
    python run.py

Open http://127.0.0.1:8000 in the phone's browser.

The live check sends sample queries to the enabled providers. It returns a nonzero status if any check fails. A timeout or rate limit can affect a single service while other providers still work.

## Deploy on Vercel

The Flask entrypoint is `app.py`. Local development with `python run.py` continues to use SQLite. On Vercel, a research request streams progress while it runs. Keep the page open until the report appears. The app saves the completed report and its activity log in private Vercel Blob storage. Local reports and environment files are excluded from uploads.

1. Link the Vercel project to a **private** Blob store. Use the default OIDC connection with `BLOB_STORE_ID` or a server-only `BLOB_READ_WRITE_TOKEN`.
2. Set separate, random production secrets for `URE_SECRET` and `CRON_SECRET`. Keep `URE_SECRET` stable across deployments because it determines the private browser namespace. The daily cleanup job removes expired objects.
3. Set the hosted writer variables described below in the production environment. Keep the API key sensitive. Every visitor who runs a report can consume the configured provider's quota. Rate limits and the search cache are local to each running instance.
4. Deploy with `vercel deploy --prod`. Check `/healthz`, run a question, reopen it in Saved research and try a PDF export.

The hosted configuration reserves part of the five-minute request window for writing and storage. The maximum search budget is 95 seconds and the hosted writer read timeout is capped at 165 seconds. Slow services or long queues can still exceed the request limit.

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

## Configure the hosted report writer

Install the requirements and edit the private `.env` file next to `run.py`. If it is missing, copy `.env.example` to `.env`. Enter the values from a provider that supports Chat Completions.

    URE_LLM_BASE_URL=https://your-provider.example/v1
    URE_LLM_MODEL=your-model-id
    URE_LLM_KEY=your-private-key
    URE_LLM_LABEL="Display name for readers"

Use the provider's HTTPS base URL. U-R-E adds `/chat/completions`. The label is optional and public. Keep the key in the server environment or the ignored `.env` file. Restart `python run.py` after changes. Values exported by your shell take precedence. Run `python tools/check_writer.py` to test the connection with a short synthetic question. This sends one request and may incur provider charges.

The writer receives the question, selected passages with nearby context, source metadata and annual observations. It can produce explanations, comparisons and factual narratives. Quick mode targets 100 to 180 words and Extensive targets 900 to 1,400 when the evidence supports that depth. Longer reports send more context and can cost more. The writing request has a separate read timeout of 180 seconds. Set `URE_LLM_TIMEOUT` to adjust it. No hosted request is made without readable evidence.

Each sentence needs a citation to a record supplied to the writer. The checker filters unknown references, uncited sentences, unsupported literal numbers and long verbatim copies. These are mechanical checks. An actual source can still be misinterpreted. Click its label to see the original material. If the writer fails or the evidence is insufficient, the report explains the limitation. Earlier saved reports retain their original content. A repeat search still retrieves and checks sources. For up to one hour, the same visitor can reuse a recent answer if the question, mode, writer label, source links and evidence are identical. Current events and follow-up runs always bypass reuse. Deleting the report removes it from consideration. The Method section shows research and writing time separately.

For model-written reports, the PDF presents the short answer, analysis and clickable references. Open the web report or export Markdown or plain text for the full passages, provider coverage and verification notes.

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
    ure/comparison.py       ranking criteria, candidate discovery and biographical passages
    ure/pdf.py              typeset articles and linked sources
    ure/search.py           provider selection, search limits and source ranking
    ure/net.py              guarded fetching: public addresses only, robots.txt, size limits
    ure/verify.py           labels and the rules behind them
    ure/analyze.py          clustering, independence, possible disagreements
    ure/writing.py          evidence selection, trend calculations and fallback briefs
    ure/llm.py              hosted writing and citation validation
    ure/report.py           report structure and exports
    ure/templates, static   the interface
    design-system/MASTER.md every colour, size and timing
    tools/live_check.py     checks the real APIs from your connection

## Not done yet

Following reference lists inside papers, other languages, accounts, sharing and collaboration. Retrieved sources that sit behind paywalls or logins are not read; their abstracts are used when a provider supplies one.
