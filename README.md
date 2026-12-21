# U-R-E, the Universal Research Engine

Ask a question, get a report where every passage links to the source it was copied from, and every source carries a label that says what could be confirmed about it.

This build searches OpenAlex, Crossref and Wikipedia. It needs no API key and uses no language model. A model can be added later through one slot (see below).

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

`live_check.py` matters. It was not possible to reach the real APIs while this was built, so the providers were tested against responses written from their documented formats. If any line says FAIL, send me the output.

## Before it goes public

1. **Set your details.** The Terms and Privacy pages read these settings. Without them, the pages say no contact address has been set.

       URE_OPERATOR_NAME="Your name or organisation"
       URE_CONTACT_EMAIL=you@example.com
       URE_GOVERNING_LAW="the country or state whose law applies"   # optional

2. **Have the legal pages reviewed.** They describe what the app really does (one cookie, saved research kept for 90 days, search terms sent to the three providers, nothing else). A lawyer should still read them for your jurisdiction.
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
    ure/providers.py        OpenAlex, Crossref, Wikipedia
    ure/net.py              guarded fetching: public addresses only, robots.txt, size limits
    ure/verify.py           labels and the rules behind them
    ure/analyze.py          clustering, independence, possible disagreements
    ure/report.py           report structure and exports
    ure/templates, static   the interface
    design-system/MASTER.md every colour, size and timing
    tools/live_check.py     checks the real APIs from your connection

## Not done yet

Following reference lists inside papers, other languages, accounts, sharing, collaboration, the Brave search provider, and a model-written analysis beyond the short summary. Retrieved sources that sit behind paywalls or logins are not read; their abstracts are used when a provider supplies one.
