# Open LLM Prices

**The open, automatically tracked history of LLM API prices: every provider, every change, a source for every number.**

**🌐 [vaggeliskls.github.io/open-llm-prices](https://vaggeliskls.github.io/open-llm-prices/)** · [Compare providers](https://vaggeliskls.github.io/open-llm-prices/#/compare) · [Changes](https://vaggeliskls.github.io/open-llm-prices/#/changes) · [API](https://vaggeliskls.github.io/open-llm-prices/#/api)

Other tools that list LLM prices keep a price table for their own use. It is updated by hand, it holds only today's number, and nobody is told when something changes. This project tracks prices as its main job:

- **History.** Every price is a dated period, so you can answer "what did this model cost on 2026-03-01?"
- **A source for every price.** Each price links to where it came from, and each change keeps a snapshot of the source as evidence.
- **Automatic collection.** GitHub Actions checks the providers every 6 hours. Changes arrive as pull requests that a person reviews.
- **Cross-provider comparison.** The same model on OpenAI, Azure, Anthropic and Bedrock side by side, with differences from the model maker's own price highlighted.
- **Change alerts.** An Atom feed, a change log in JSON, and a website changes page.
- **No server.** A static JSON API and website on GitHub Pages. No API key, no sign-up, CORS open.

| | |
|---|---|
| 🌐 **Website** | [https://vaggeliskls.github.io/open-llm-prices](https://vaggeliskls.github.io/open-llm-prices/): searchable table, cost estimator, history charts, provider comparison |
| 🔌 **API** | [https://vaggeliskls.github.io/open-llm-prices/api/v1/](https://vaggeliskls.github.io/open-llm-prices/api/v1/index.json): [endpoints](#api) |
| 📰 **Feed** | [https://vaggeliskls.github.io/open-llm-prices/feed.xml](https://vaggeliskls.github.io/open-llm-prices/feed.xml) |

## Coverage

| Provider | Source | How |
|---|---|---|
| OpenAI | [docs pricing page](https://developers.openai.com/api/docs/pricing) (markdown version) | page parser |
| Anthropic | [docs pricing page](https://platform.claude.com/docs/en/about-claude/pricing) (markdown version) | page parser |
| Google Gemini | [Gemini API pricing page](https://ai.google.dev/gemini-api/docs/pricing) (markdown version) | page parser |
| xAI | [models docs page](https://docs.x.ai/docs/models) (markdown version) | page parser |
| Azure OpenAI | [Azure Retail Prices API](https://learn.microsoft.com/rest/api/cost-management/retail-prices/azure-retail-prices) | official API, no auth |
| Amazon Bedrock | [AWS Price List bulk files](https://docs.aws.amazon.com/awsaccountbilling/latest/aboutv2/using-ppslong.html) | official files, no auth |
| Groq | [supported models page](https://console.groq.com/docs/models) (markdown version) | page parser |
| OpenRouter | [models API](https://openrouter.ai/api/v1/models) | official API, no auth |

The project tracks **text-token prices**: input, output, cache read, cache write (short and long TTL), across service tiers (standard, batch, flex, priority, fast, ultrafast), endpoints (global, data zone, regional), regions and context lengths. Not yet covered: image, audio, realtime, fine-tuning, provisioned throughput, tool fees.

## API

All files are static JSON (plus two CSV files for spreadsheets). Prices are **USD per 1M tokens**.

| Endpoint | Contents |
|---|---|
| `api/v1/models.json` | One row per provider/model with its headline price |
| `api/v1/prices.json` | Every current price point, flat |
| `api/v1/prices.csv` | The same current prices as CSV |
| `api/v1/history.csv` | Every price period ever recorded, as CSV |
| `api/v1/models/{provider}/{model}.json` | Full history of one model, all variants |
| `api/v1/compare.json` | Models sold by 2+ providers, price ranges, where they differ |
| `api/v1/compare/{family}.json` | One model across providers, every variant, ratio to the maker's own price |
| `api/v1/differences.json` | Same model on a global endpoint priced differently from the maker's API |
| `api/v1/changes.json` | Change events (change / added / removed), newest first |
| `api/v1/providers.json` | Providers, sources, tracking start dates |
| `api/v1/all.json` | Everything in one file |
| `feed.xml` | Atom feed of changes |

```js
// What did GPT-5.4 cost on a given day?
const doc = await (await fetch("https://vaggeliskls.github.io/open-llm-prices/api/v1/models/openai/gpt-5.4.json")).json();
const offer = doc.offers.find(o => o.tier === "standard" && o.context === "short");
const on = day => offer.history.find(p => p.from <= day && (p.to === null || day < p.to));
on("2026-12-01").prices; // { input: 2.5, output: 15, cache_read: 0.25 }
```

## Data model

One YAML file per provider and model in [`data/models/`](data/models). A **model** has **offers** (tier × endpoint × region × context), and each offer has a **history** of half-open periods `[from, to)`:

```yaml
provider: bedrock
model: claude-opus-4.5
name: Claude Opus 4.5
vendor: anthropic
family: claude-opus-4.5      # links the same model across providers
status: active
offers:
  - tier: standard
    endpoint: global
    region: us-east-1
    context: all
    history:
      - from: '2026-12-04'
        to: null             # null = current price
        precision: first_seen
        observed: '2026-12-04'
        source: https://aws.amazon.com/bedrock/pricing/
        prices: {input: 5.0, output: 25.0, cache_read: 0.5, cache_write: 6.25, cache_write_long: 10.0}
```

`precision` says how the start date is known. Start dates are never made up:

| precision | meaning |
|---|---|
| `official` | the provider states the date (e.g. Azure `effectiveStartDate`) |
| `observed` | first seen by the collector; the change happened since the previous check (at most 6 hours earlier) |
| `first_seen` | the price was already in effect when tracking began; the true start date is unknown |
| `backfill` | reconstructed from archived sources |

## How it works

```
collect (every 6h, GitHub Actions)
  fetch → parse → merge into history → validate → open PR with diff + evidence snapshot
review: a maintainer merges the PR
publish: on merge, build static JSON + feed + site → GitHub Pages
```

Safety rails:
- If a source suddenly **loses more than 30% of its live offers**, the collector refuses to write and opens a `collector-failure` issue. A sudden drop like that usually means the page layout changed, not that prices did.
- Price moves larger than **5×** are flagged in the PR for a careful look.
- A raw **snapshot** of the source is stored with every change in [`snapshots/`](snapshots).
- Parsers never guess: meters or rows they can't decode are skipped and reported.

## History before tracking began

Live tracking started in December 2026. Older history is reconstructed with `uv run llmprices backfill [provider]` from archived copies of the same official sources:

| Provider | Archive | Reaches back to |
|---|---|---|
| Anthropic | Internet Archive copies of the pricing docs | late 2024 |
| OpenAI | Internet Archive copies of the pricing docs | mid 2026 |
| Amazon Bedrock | Every published version of the AWS Price List | 2023 |
| Azure OpenAI | Not needed: the API states effective dates | n/a |

Backfilled periods have `precision: backfill` (or `first_seen` for the oldest one) and no `observed` field. Their start date is the date of the first archive copy that shows the price, so the real change happened on or before that day. The command is safe to re-run: it rebuilds only the reconstructed periods and never touches what the live collector recorded.

## Run locally

Requires [uv](https://docs.astral.sh/uv/).

```sh
uv run llmprices collect            # all providers (or: collect anthropic azure)
uv run llmprices validate
uv run llmprices build --out dist
python3 -m http.server -d dist 8000 # open http://localhost:8000
uv run pytest
```

## Setting up the repository

1. Site URL and repo are set in [`config.yaml`](config.yaml) (change them if you fork).
2. **Settings → Pages → Source: GitHub Actions.**
3. **Settings → Actions → General → Workflow permissions:** turn on "Allow GitHub Actions to create and approve pull requests".
4. Run the **Collect prices** workflow once by hand to check it works.

## Contributing

Found a wrong price, or want to add a provider? See [CONTRIBUTING.md](CONTRIBUTING.md).

## License

Code: [MIT](LICENSE). Data (`data/`, `snapshots/` excluded): [CC-BY-4.0](DATA_LICENSE.md). Use it anywhere, commercial use included, with credit.

Prices are public list prices collected from provider websites and APIs. They may be wrong or out of date. Check with the provider before you rely on a number. Not affiliated with any provider.
