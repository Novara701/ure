# U-R-E · Universal Research Engine

Ask a question and get a cited report. U-R-E searches the web, academic papers, news and public datasets, then shows the evidence behind each answer.

**[Open U-R-E at u-r-e.vercel.app](https://u-r-e.vercel.app)** · [How it checks sources](https://u-r-e.vercel.app/method) · [Setup guide](docs/setup.md)

[![U-R-E search screen with Quick, Standard, Deep and Extensive research modes](docs/homepage.png)](https://u-r-e.vercel.app)

## Explore a question

Try *How did inflation in Nigeria and Ghana change from 2018 to 2023?* U-R-E can compare annual World Bank figures and link you to the underlying data. Ask *How does sleep affect memory?* and it searches scholarly indexes for relevant studies.

- Choose **Quick** for a short answer or **Standard** for a fuller explanation. **Deep** and **Extensive** can run follow-up searches.
- Open a citation to inspect the passage or data behind a claim. The report flags limited evidence and possible disagreements.
- Revisit reports in the same browser or export them as **PDF**, **Markdown** or **plain text**.

## Run locally

Use Python 3.11 or newer. These commands work on macOS and Linux.

```sh
git clone https://github.com/Novara701/ure.git
cd ure
python3 -m venv .venv
. .venv/bin/activate
python -m pip install -r requirements.txt
python run.py
```

Open [localhost:8000](http://127.0.0.1:8000). The default setup produces evidence briefs without an API key. For narrative reports, [configure a hosted writer](docs/setup.md#hosted-writer).
