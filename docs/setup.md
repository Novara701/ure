# U-R-E setup

Start with the [local installation](../README.md#run-locally). To change settings, copy [`.env.example`](../.env.example) to `.env` if you don’t already have one. Restart the server after editing it. Environment variables set in your shell take precedence.

## Hosted writer

For narrative reports, use a provider that supports Chat Completions. Set these values on the server and keep the key private.

```dotenv
URE_LLM_BASE_URL=https://your-provider.example/v1
URE_LLM_MODEL=your-model-id
URE_LLM_KEY=your-private-key
URE_LLM_LABEL="Name shown to readers"
```

U-R-E appends `/chat/completions` to the base URL. The public label is optional. Test the connection with `python tools/check_writer.py`. This sends one sample request and may incur a charge.

The writer receives the question, selected passages, source details and relevant data. U-R-E checks citations and literal numbers against those records. A source can still be misinterpreted, so inspect the cited evidence before relying on a conclusion.

## Search providers

U-R-E selects providers by subject. The defaults include OpenAlex, Crossref and Europe PMC for research, Wikisource for primary texts, GDELT and publisher feeds for news, and the World Bank for annual indicators.

| Setting | Purpose |
| --- | --- |
| `URE_BRAVE_API_KEY` | Add Brave Search. |
| `URE_SEARXNG_URL` | Add a trusted SearXNG instance with JSON enabled. Use the base URL without `/search`. |
| `URE_OPENALEX_API_KEY` | Supply an OpenAlex key. |
| `URE_DISABLE_PROVIDERS` | Disable providers by name, separated by commas. |

Run `python tools/live_check.py` to send sample searches to the enabled providers. This script reads settings from your shell, so export any optional provider settings first. See the [research method](https://u-r-e.vercel.app/method) for source labels and coverage limits.

## Deploy on Vercel

Local runs use SQLite. The Vercel entry point is `app.py`. It streams progress while the request runs and saves finished reports and activity logs in private Blob storage.

1. Connect a **private** Vercel Blob store using OIDC with `BLOB_STORE_ID` or a server-only `BLOB_READ_WRITE_TOKEN`.
2. Generate separate random values for `URE_SECRET` and `CRON_SECRET`. Keep `URE_SECRET` stable across deployments so browsers retain access to their reports.
3. Set `URE_BASE_URL` to your public HTTPS address. Set `URE_OPERATOR_NAME` and `URE_CONTACT_EMAIL` for the Terms and Privacy pages. Match `URE_LOG_RETENTION_DAYS` to your server’s log policy.
4. Add the optional writer settings in the production environment. Public visitors can consume your provider quota. Rate limits and search caches apply per running instance.
5. Run `vercel deploy --prod` from the linked project. Check `/healthz`, run a question, reopen the saved report and export a PDF.

Keep the research tab open until the report appears. The five-minute function limit includes up to 95 seconds for search and a writer read timeout of up to 165 seconds. Slow providers can still cause a timeout.

Saved reports depend on a browser cookie for the current domain. Clearing it or switching domains can prevent access. Reports expire after 90 days by default. Set `URE_RETENTION_DAYS` to change the retention period. The scheduled cleanup runs daily.

## Tests

Run the suite from the repository root with the virtual environment active.

```sh
python -m unittest discover -s tests -t .
```
