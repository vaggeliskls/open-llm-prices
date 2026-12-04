# Contributing

Thanks for helping keep LLM prices accurate and open.

## Report a wrong price

Open an issue with:
- provider, model, and variant (tier / endpoint / region / context)
- the price you expected and the **official source URL** that shows it

## Fix a price by hand

Edit the model's file in `data/models/<provider>/<model>.yaml`:

- **The price changed:** set `to` on the current period to the change date and add a new period starting that day. Never edit an old period's prices unless they were recorded wrong.
- Every period needs a `source` URL and a `precision` (`official` if the source states the date, otherwise `observed`).
- Add `observed: 'YYYY-MM-DD'` (today) to a period you add by hand. Only periods reconstructed from archives (`precision: backfill`) leave it out.
- Run `uv run llmprices validate` before opening the PR.

## Add a provider

1. Create `src/llmprices/collectors/<provider>.py` with a `collect()` function returning a `CollectResult`. Keep parsing in a separate, pure `parse()` function so it can be tested without network access.
2. Register it in `src/llmprices/collectors/__init__.py` and add the provider to `config.yaml`.
3. Add parser tests on a small excerpt of the real source in `tests/test_collectors.py`.
4. Run `uv run llmprices collect <provider>` and check the generated files.

Guidelines for collectors:
- Prefer official APIs, then structured data (markdown versions of docs, embedded JSON), then HTML.
- **Never guess.** If a row or meter can't be decoded confidently, skip it and add a warning.
- Raise an error when the expected structure is missing, so a layout change opens an issue instead of quietly emptying the data.
- Be polite: one fetch per source per run, the project User-Agent, no getting around blocks.

## Development

```sh
uv run pytest
uv run llmprices collect --report /tmp/report.md
uv run llmprices build --out dist && python3 -m http.server -d dist 8000
```
