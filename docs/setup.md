# U-R-E setup

Start with the [local installation](../README.md#run-locally). To change settings, copy [`.env.example`](../.env.example) to `.env` if you don’t already have one. Restart the server after editing it. Environment variables set in your shell take precedence.

## Hosted writer

For narrative reports, use a provider that supports Chat Completions. Set these values on the server and keep the key private.

```dotenv
URE_LLM_BASE_URL=https://your-provider.example/v1
URE_LLM_MODEL=your-model-id
URE_LLM_KEY=your-private-key
URE_LLM_LABEL="Internal writer label"
```

U-R-E appends `/chat/completions` to the base URL. The optional label is private and used for matching cached reports. Readers do not see the provider or model name. Test the connection with `python tools/check_writer.py`. This sends one sample request and may incur a charge.

The writer receives the question, selected passages, source details and relevant data. U-R-E checks citations and literal numbers against those records. A source can still be misinterpreted, so inspect the cited evidence before relying on a conclusion.

With enough evidence, Standard can draft up to three chapters, Deep up to four and Extensive up to six. At most four chapters run concurrently. Year reviews check elapsed months against the dated records. When an annual index has gaps, U-R-E can query the corresponding monthly archives and follow their publisher links. Each chapter is independently checked. These extra calls can increase provider usage. Finished, cited text survives an interrupted stream on NVIDIA.

`URE_LLM_FALLBACK_MODEL` sets a backup model on the same endpoint. The default `auto` pairs `qwen/qwen4-35b-a3b` on NVIDIA with `nvidia/nemotron-3.5-lightning-30b-a3b`. Other endpoints and primary models require an explicit backup ID. An empty value disables retries. When enabled, a stalled or unusable draft can be retried once with fewer passages within the original time budget. Authentication and rate limit errors do not trigger retries.

## Search providers

U-R-E selects providers by subject. The defaults include OpenAlex, Crossref and Europe PMC for research, Wikisource for primary texts, GDELT and publisher feeds for news, and the World Bank for annual indicators.

| Setting | Purpose |
| --- | --- |
| `URE_BRAVE_API_KEY` | Add Brave Search. |
| `URE_TAVILY_API_KEY` | Add Tavily web search. Each question can use up to two searches. |
| `URE_SEARXNG_URL` | Add a trusted SearXNG instance with JSON enabled. Use the base URL without `/search`. |
| `URE_OPENALEX_API_KEY` | Supply an OpenAlex key. |
| `URE_REDDIT_ACCESS_TOKEN` | Enable Reddit with an authorized OAuth access token for public search. Replace it when it expires. |
| `URE_X_BEARER_TOKEN` | Enable recent public post searches with an X API bearer token. Your account needs search access and usage may incur charges. |
| `URE_DISABLE_PROVIDERS` | Disable providers by name, separated by commas. |

Topic-specific sources include TechCrunch, The Verge, DEV Community, TechCabal, Nairametrics, Punch, Premium Times, BellaNaija, ESPN, Religion News Service and Science News. RSS and Atom feeds cover recent entries. Several publications also support keyword searches of their archives, including TechCrunch, Nairametrics, Premium Times, BellaNaija, NASA and Billboard. You can limit the search to an enabled publication with “Latest news from Linda Ikeji” or “What did Channels Television report about inflation?” Headlines and previews only help find original articles.

Mastodon (public hashtags visible on mastodon.social), Lemmy (lemmy.world) and Hacker News (Algolia) can surface shared links. Ask “What are people saying about Python on Hacker News?” to get attributed reactions. A named platform limits the discussion search to that service. Social searches bypass the shared response cache. Selected posts can be saved in a report and sent to the configured writer. They never count toward independent corroboration.

Creator coverage uses Apple Podcasts episode listings. Try “What did Dylan Page cover this week?” or “Podcasts about clean energy”. Named shows use a catalog ID to exclude namesakes. Episode notes support attributed summaries only. An episode's catalog date does not date the events discussed. Public TikTok and YouTube video links use the platform's oEmbed service for listing details. Neither service provides a keyword index or a transcript to this integration. You can disable these tools with `URE_DISABLE_PROVIDERS=Apple Podcasts,TikTok,YouTube`.

Quick, Standard, Deep and Extensive modes shortlist up to 6, 10, 14 and 18 topical publisher feeds per research run, alongside other relevant indexes. Reading limits default to 6, 16, 28 and 44 sources. Longer reports depend on evidence quality, writer capacity and time limits.

Run `python tools/live_check.py` to send sample searches to the enabled providers. This script reads settings from your shell, so export any optional provider settings first. See the [research method](https://u-r-e.vercel.app/method) for source labels and coverage limits.

The Internet Archive and Stack Overflow provide topic-specific results. Year reviews use Wikipedia timelines and On This Day. News searches include BBC News, Al Jazeera, The Guardian, France 24 and UN News. U-R-E can also follow links from Wikipedia references to their original publishers.

## Research limits

Running `python run.py` directly on localhost has no browser quota by default. Concurrent work is still bounded by `URE_MAX_CONCURRENT_RUNS`. Hosted servers default to 12 starts per browser and 36 per network address in five minutes per instance. Set `URE_RATE_RUNS` and `URE_RATE_WINDOW_SECONDS` to adjust the browser limit and window. The address limit is three times the browser limit. Set `URE_RATE_RUNS=0` only for private use. If you proxy a local process, enable `URE_TRUST_PROXY=1` only behind a trusted proxy or set an explicit nonzero limit.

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
