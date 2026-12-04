"""Parser tests on small excerpts that mirror the real source formats."""

import pytest

from llmprices.collectors import anthropic, azure, bedrock, openai

ANTHROPIC_MD = """
## Model pricing

| Model | Base input tokens | 5m cache writes | 1h cache writes | Cache hits and refreshes | Output tokens |
| :---- | :---- | :---- | :---- | :---- | :---- |
| Claude Opus 4.5 | $5 / MTok | $6.25 / MTok | $10 / MTok | $0.50 / MTok | $25 / MTok |
| Claude Opus 4.1 ([retired, except on Claude Models on Google Cloud (Google managed) and Bedrock](https://x)) | $15 / MTok | $18.75 / MTok | $30 / MTok | $1.50 / MTok | $75 / MTok |
| Claude Mythos 5 ([limited availability](https://x)) | $10 / MTok | $12.50 / MTok | $20 / MTok | $1 / MTok | $50 / MTok |
| Claude Haiku 5.5 (for prompts up to 100,000 tokens) | $0.10 / MTok | $0.125 / MTok | $0.20 / MTok | $0.01 / MTok<sup>1</sup> | $0.50 / MTok |
| Claude Haiku 5.5 (for prompts over 100,000 tokens) | $0.50 / MTok | $0.625 / MTok | $1 / MTok | $0.05 / MTok | $2.50 / MTok |

### Batch processing

| Model | Batch input | Batch output |
| :---- | :---- | :---- |
| Claude Opus 4.5 | $2.50 / MTok | $12.50 / MTok |
"""


def test_anthropic_parse():
    obs, warnings = anthropic.parse(ANTHROPIC_MD)
    by = {(o.model, o.key.tier, o.key.context): o for o in obs}
    opus = by[("claude-opus-4.5", "standard", "all")]
    assert opus.prices == {"input": 5, "cache_write": 6.25, "cache_write_long": 10, "cache_read": 0.5, "output": 25}
    assert by[("claude-opus-4.5", "batch", "all")].prices == {"input": 2.5, "output": 12.5}
    assert by[("claude-opus-4.1", "standard", "all")].status == "retired"  # nested parentheses
    assert by[("claude-mythos-5", "standard", "all")].status == "limited"
    short = by[("claude-haiku-5.5", "standard", "short")]
    assert short.context_threshold == 100_000 and short.prices["cache_read"] == 0.01  # footnote stripped
    assert by[("claude-haiku-5.5", "standard", "long")].prices["input"] == 0.5
    assert warnings == []


def test_anthropic_layout_change_is_an_error():
    with pytest.raises(RuntimeError):
        anthropic.parse("# Pricing\n\nNo tables here.")


OPENAI_MD = """
### Standard pricing data

| Model | Short context input | Short context output | Short context cached input | Short context 30m write | Short context 12h write | Long context input | Long context output | Long context cached input | Long context 30m write | Long context 12h write |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| gpt-5.5 (<272K context length) | $5.00 | $30.00 | $0.50 | - | - | $10.00 | $45.00 | $1.00 | - | - |

| Model | Input | Output | Cached input |
| --- | --- | --- | --- |
| gpt-4o | $2.50 | $10.00 | $1.25 |
| o3-pro | $20.00 | $80.00 | - |

### Batch pricing data

| Model | Input | Output | Cached input |
| --- | --- | --- | --- |
| gpt-4o | $1.25 | $5.00 | - |

### Ultrafast list pricing data

| Model | Input | Output | Cached input |
| --- | --- | --- | --- |
| gpt-4o | $99.00 | $99.00 | - |

### Grouped Pricing Table data

| Model | Input | Output | Cached input |
| --- | --- | --- | --- |
| gpt-realtime | $4.00 | $16.00 | $0.40 |

Short context: ≤272K input tokens. Long context: >272K input tokens.
"""


def test_openai_parse():
    obs, _ = openai.parse(OPENAI_MD)
    by = {(o.model, o.key.tier, o.key.context): o for o in obs}
    assert by[("gpt-5.5", "standard", "short")].prices == {"input": 5, "output": 30, "cache_read": 0.5}
    assert by[("gpt-5.5", "standard", "long")].prices["output"] == 45
    assert by[("gpt-5.5", "standard", "short")].context_threshold == 272_000
    assert by[("gpt-4o", "standard", "all")].prices == {"input": 2.5, "output": 10, "cache_read": 1.25}
    assert "cache_read" not in by[("o3-pro", "standard", "all")].prices  # '-' means not offered
    assert by[("gpt-4o", "batch", "all")].prices == {"input": 1.25, "output": 5}
    assert not any(o.prices.get("input") == 99 for o in obs)  # list prices skipped
    assert "gpt-realtime" not in {o.model for o in obs}  # non-tier sections skipped


@pytest.mark.parametrize(
    "meter, expected",
    [
        ("5.6 luna ShortCo Cd Inp Std DZ 1M Tokens", ("gpt-5.6-luna", "cache_read", "standard", "datazone", "short")),
        ("56luna LoCo CdWr12h Dz 1M Tokens", ("gpt-5.6-luna", "cache_write_long", "standard", "datazone", "long")),
        ("56sol ShCo Opt Fl Gl 1M Tokens", ("gpt-5.6-sol", "output", "flex", "global", "short")),
        ("54 pro inp Flex Gl 1M Tokens", ("gpt-5.4-pro", "input", "flex", "global", "all")),
        ("5.4 mini pp cd Inp Gl 1M Tokens", ("gpt-5.4-mini", "cache_read", "priority", "global", "all")),
        ("6.2-astra ShCo Inp Flex Gl 1M Tokens", ("gpt-6.2-astra", "input", "flex", "global", "short")),
        ("6astra LoCo Cd Wr 12hr Gl 1M Tokens", ("gpt-6-astra", "cache_write_long", "standard", "global", "long")),
        ("gpt 4o 1120 cached Inp regnl Tokens", ("gpt-4o-1120", "cache_read", "standard", "regional", "all")),
        ("gpt 4.1 mini Batch Inp DZone Tokens", ("gpt-4.1-mini", "input", "batch", "datazone", "all")),
        ("gpt 4.1 cached Inp Data Zone Tokens", ("gpt-4.1", "cache_read", "standard", "datazone", "all")),
        ("o3 mini 0131 output Data Zone Tokens", ("o3-mini-0131", "output", "standard", "datazone", "all")),
        ("gpt-4o-mini-0718-Inp-glbl Tokens", ("gpt-4o-mini-0718", "input", "standard", "global", "all")),
    ],
)
def test_azure_decode(meter, expected):
    d = azure.decode_meter(meter)
    assert d is not None
    assert (d.model, d.field, d.key_tier, d.endpoint, d.context) == expected


@pytest.mark.parametrize(
    "meter",
    ["gpt-4o-aud-0603 Inp glbl Tokens", "gpt-4.1 FT Training regional Tokens", "gpt-image-1-inp-img-glbl Tokens",
     "gpt4o realtime prvw text inp glbl Tokens", "gpt-4o-mini-tts-txt-inp-glbl Tokens"],
)
def test_azure_out_of_scope(meter):
    assert azure.decode_meter(meter) is None


def test_azure_parse_groups_and_scales():
    def item(meter, price, unit="1M", eff="2026-03-01T00:00:00Z"):
        return {"productName": "Azure OpenAI GPT5", "currencyCode": "USD", "unitOfMeasure": unit,
                "meterName": meter, "retailPrice": price, "effectiveStartDate": eff, "armRegionName": "eastus2",
                "meterId": meter}

    items = [item("5.4 inp Gl 1M Tokens", 2.5), item("5.4 opt Gl 1M Tokens", 15.0),
             item("5.4 cd inp Gl 1M Tokens", 0.25, eff="2026-04-01T00:00:00Z"),
             item("gpt 4.1 Inp glbl Tokens", 0.002, unit="1K")]
    obs, _, _ = azure.parse(items)
    by = {o.model: o for o in obs}
    assert by["gpt-5.4"].prices == {"input": 2.5, "output": 15.0, "cache_read": 0.25}
    assert by["gpt-5.4"].effective_from.isoformat() == "2026-04-01"  # latest component date
    assert by["gpt-4.1"].prices == {"input": 2.0}  # per-1K scaled to per-1M


def _bedrock_doc(products):
    doc = {"products": {}, "terms": {"OnDemand": {}}}
    for i, (attrs, unit, usd) in enumerate(products):
        sku = f"SKU{i}"
        doc["products"][sku] = {"sku": sku, "attributes": {"regionCode": "us-east-1", **attrs}}
        doc["terms"]["OnDemand"][sku] = {f"{sku}.T": {"priceDimensions": {f"{sku}.T.D": {
            "unit": unit, "pricePerUnit": {"USD": usd}}}}}
    return doc


def test_bedrock_parse():
    m = {"model": "Claude Opus 4.5", "provider": "Anthropic", "feature": "On-demand Inference"}
    doc = _bedrock_doc([
        ({**m, "usagetype": "USE1-MP:USE1_InputTokenCount_Global-Units", "inferenceType": "Input tokens"}, "1M tokens", "5"),
        ({**m, "usagetype": "USE1-MP:USE1_OutputTokenCount_Global-Units", "inferenceType": "Output tokens"}, "1M tokens", "25"),
        ({**m, "usagetype": "USE1-MP:USE1_CacheWriteInputTokenCount_Global-Units", "inferenceType": "Prompt cache write input tokens"}, "1M tokens", "6.25"),
        ({**m, "usagetype": "USE1-MP:USE1_CacheWrite1hInputTokenCount_Global-Units", "inferenceType": "Prompt cache write input tokens"}, "1M tokens", "10"),
        ({**m, "usagetype": "USE1-MP:USE1_InputTokenCount-Units", "inferenceType": "Input tokens"}, "1M tokens", "5.5"),
        ({**m, "usagetype": "USE1-MP:USE1_MillionBatchInputTokens-Units", "inferenceType": "Input tokens", "feature": "Batch Inference"}, "1M tokens", "2.75"),
        ({**m, "usagetype": "USE1-MP:USE1_ProvisionedThroughput_NoCommit_ModelUnits_Usage-Units", "inferenceType": "Model units"}, "hour", "70"),
        ({"model": "Llama 3 8B", "provider": "Meta", "usagetype": "USE1-Llama3-8B-input-tokens", "inferenceType": "Input tokens"}, "1K tokens", "0.0003"),
        ({"model": "OpenAI GPT 5.4", "provider": "OpenAI", "usagetype": "USE1-gpt-5.4-input_tokens_long_ctx_global_standard", "inferenceType": "Input tokens"}, "1M tokens", "5"),
        ({"model": "OpenAI GPT 5.4", "provider": "OpenAI", "usagetype": "USE1-gpt-5.4-input_tokens_global_standard", "inferenceType": "Input tokens"}, "1M tokens", "2.5"),
        ({**m, "usagetype": "USE1-MP:USE1_OutputTokenCount-Units", "inferenceType": "Output tokens"}, "1M tokens", "27.5"),
        ({"model": "Llama 3 8B", "provider": "Meta", "usagetype": "USE1-Llama3-8B-output-tokens", "inferenceType": "Output tokens"}, "1K tokens", "0.0006"),
        ({"model": "OpenAI GPT 5.4", "provider": "OpenAI", "usagetype": "USE1-gpt-5.4-output_tokens_long_ctx_global_standard", "inferenceType": "Output tokens"}, "1M tokens", "22.5"),
        ({"model": "OpenAI GPT 5.4", "provider": "OpenAI", "usagetype": "USE1-gpt-5.4-output_tokens_global_standard", "inferenceType": "Output tokens"}, "1M tokens", "15"),
        ({"model": "Old One", "provider": "Meta", "usagetype": "USE1-MP:USE1_InputTokenCount-Units", "inferenceType": "Input tokens"}, "1M tokens", "1"),
        ({"model": "Old One", "provider": "Meta", "usagetype": "USE1-MP:USE1_OutputTokenCount-Units", "inferenceType": "Output tokens"}, "1M tokens", "2"),
        ({"model": "Old One", "provider": "Meta", "usagetype": "USE1-MP:USE1_OutputTokenCount-Units", "inferenceType": "Output tokens"}, "1M tokens", "9"),
    ])
    obs, warnings, _ = bedrock.parse([("AmazonBedrockFoundationModels", "us-east-1", doc)])
    by = {(o.model, o.key.tier, o.key.endpoint, o.key.context): o for o in obs}
    assert by[("claude-opus-4.5", "standard", "global", "all")].prices == {
        "input": 5, "output": 25, "cache_write": 6.25, "cache_write_long": 10}
    assert by[("claude-opus-4.5", "standard", "regional", "all")].prices == {"input": 5.5, "output": 27.5}
    assert ("claude-opus-4.5", "batch", "regional", "all") not in by  # input only: incomplete, skipped
    assert by[("llama-3-8b", "standard", "regional", "all")].prices == {"input": 0.3, "output": 0.6}
    assert by[("gpt-5.4", "standard", "global", "short")].prices == {"input": 2.5, "output": 15}  # vendor prefix stripped
    assert by[("gpt-5.4", "standard", "global", "long")].prices == {"input": 5, "output": 22.5}
    assert not any(k[0] == "old-one" for k in by) and any("conflicting" in w for w in warnings)  # never pick one
    assert all(o.key.tier != "provisioned" for o in obs)


def test_anthropic_old_layouts_and_names():
    md = """
| Model | Base Input Tokens | Cache Writes | Cache Hits | Output Tokens |
| --- | --- | --- | --- | --- |
| Claude 3.5 Sonnet | \\\\$3 / MTok | \\\\$3.75 / MTok | \\\\$0.30 / MTok | \\\\$15 / MTok |

| Model | Base Input Tokens | Cache Writes | Cache Hits | Output Tokens |
| --- | --- | --- | --- | --- |
| Claude 3.5 Sonnet | $3 / MTok | $3.75 / MTok | $0.30 / MTok | $15 / MTok |
| Claude 3 Opus | $15 / MTok | $18.75 / MTok | $1.50 / MTok | $75 / MTok |
"""
    obs, _ = anthropic.parse(md)
    by = {o.model: o for o in obs}
    assert set(by) == {"claude-sonnet-3.5", "claude-opus-3"}  # largest table wins; tier-first ids
    assert by["claude-sonnet-3.5"].prices == {"input": 3, "cache_write": 3.75, "cache_read": 0.3, "output": 15}


def test_html_tables_are_readable():
    from llmprices.collectors.base import html_tables_to_markdown
    html = "<table><tr><th>Model</th><th>Batch input</th><th>Batch output</th></tr><tr><td>Claude 3.7 Sonnet</td><td>$1.50 / MTok</td><td>$7.50 / MTok</td></tr></table>"
    md = "| Model | Base input | Output |\n| --- | --- | --- |\n| Claude 3.7 Sonnet | $3 | $15 |\n\n" + html_tables_to_markdown(html)
    obs, _ = anthropic.parse(md)
    assert {(o.model, o.key.tier) for o in obs} == {("claude-sonnet-3.7", "standard"), ("claude-sonnet-3.7", "batch")}


def test_bedrock_ids_stay_meaningful():
    assert bedrock._model_slug("R1", "deepseek") == "deepseek-r1"
    assert bedrock._model_slug("Mistral 7B", "mistral") == "mistral-7b"
    assert bedrock._model_slug("OpenAI GPT 5.4", "openai") == "gpt-5.4"
    assert bedrock._model_slug("Nova Pro", "amazon") == "nova-pro"


def test_azure_0125_alias():
    assert azure.decode_meter("gpt-35-trb16K-Batch-125-Outp-glbl Tokens").model == azure.decode_meter(
        "gpt-35-turbo-16k-0125-Outp-regnl Tokens").model


def test_anthropic_scheduled_price_rows():
    from llmprices.collectors.anthropic import parse
    md = ("| Model | Base Input Tokens | Output Tokens |\n| --- | --- | --- |\n"
          "| Claude Sonnet 5 through August 31, 2026 | $2 / MTok | $10 / MTok |\n"
          "| Claude Sonnet 5 starting September 1, 2026 | $3 / MTok | $15 / MTok |\n")
    obs = parse(md)[0] if isinstance(parse(md), tuple) else parse(md)
    assert [(o.model, o.prices["input"]) for o in obs] == [("claude-sonnet-5", 2.0)]


def test_openai_older_layouts():
    from llmprices.collectors.openai import parse
    md = ("### Standard pricing data\n\n| Model | Short context input | Short context output | Long context input | Long context output |\n"
          "| --- | --- | --- | --- | --- |\n| gpt-a | $1 | $2 | $2 | $3 |\n| gpt-b | $1 | $2 | - | - |\n\n"
          "### Priority pricing data\n\n| Model | Input | Output |\n| --- | --- | --- |\n| gpt-a | $2 | $4 |\n\n"
          "### Batch pricing data\n\n#### Batch\n\n| Model | Input | Output |\n| --- | --- | --- |\n| gpt-a | $0.5 | $1 |\n\n"
          "#### Flex\n\n| Model | Input | Output |\n| --- | --- | --- |\n| gpt-a | $0.6 | $1.2 |\n")
    got = {(o.model, o.key.tier, o.key.context): o.prices["input"] for o in parse(md)[0]}
    assert got == {("gpt-a", "standard", "short"): 1, ("gpt-a", "standard", "long"): 2, ("gpt-b", "standard", "all"): 1,
                   ("gpt-a", "fast", "all"): 2, ("gpt-a", "batch", "all"): 0.5, ("gpt-a", "flex", "all"): 0.6}


def test_xai_parse():
    from llmprices.collectors import xai
    md = ("| Model | Context | Input / 1M tokens | Cached input / 1M tokens | Output / 1M tokens |\n| --- | --- | --- | --- | --- |\n"
          "| grok-4.7 (< 200k prompt tokens) | 500k | $2.00 | $0.50 | $6.00 |\n"
          "| grok-4.7 (≥ 200k prompt tokens) | 500k | $4.00 | $1.00 | $12.00 |\n"
          "| grok-mini | 1M | $0.20 | - | $0.50 |\n| grok-odd (weekends only) | 1M | $1 | $1 | $1 |\n\n"
          "| Model | Cost |\n| --- | --- |\n| grok-imagine-image | $0.02 / image |\n")
    obs, warnings = xai.parse(md)
    got = {(o.model, o.key.context): (o.prices, o.context_threshold) for o in obs}
    assert got == {("grok-4.7", "short"): ({"input": 2.0, "cache_read": 0.5, "output": 6.0}, 200000),
                   ("grok-4.7", "long"): ({"input": 4.0, "cache_read": 1.0, "output": 12.0}, 200000),
                   ("grok-mini", "all"): ({"input": 0.2, "output": 0.5}, None)}
    assert len(warnings) == 1  # the row with an unknown note is skipped, not guessed


def test_groq_parse():
    from llmprices.collectors import groq
    md = ("| MODEL ID | SPEED (T/SEC) | PRICE PER 1M TOKENS | RATE LIMITS |\n| --- | --- | --- | --- |\n"
          "| [![OpenAI](https://x/logo.svg)GPT OSS 120B](/docs/model/openai/gpt-oss-120b)openai/gpt-oss-120b | 500 | $0.33 input$0.71 output | 250K |\n"
          "| [![Meta](https://x/m.png)Llama 3.1 8B](/docs/model/llama-3.1-8b-instant)Enterprisellama-3.1-8b-instant | 560 | ContactSales | x |\n"
          "| [![OpenAI](https://x/logo.svg)Whisper](/docs/model/whisper-large-v3)whisper-large-v3 | - | $0.111 per hour | x |\n")
    obs, _ = groq.parse(md)
    assert [(o.model, o.vendor, o.family, o.prices) for o in obs] == [
        ("gpt-oss-120b", "openai", "gpt-oss-120b", {"input": 0.33, "output": 0.71})]


def test_openrouter_parse():
    from llmprices.collectors import openrouter
    data = [{"id": f"vendor/model-{i}", "name": f"Vendor: Model {i}", "pricing": {"prompt": "0.000001", "completion": "0.000002"}} for i in range(20)]
    data += [
        {"id": "anthropic/claude-3.5-sonnet", "name": "Anthropic: Claude 3.5 Sonnet",
         "pricing": {"prompt": "0.000003", "completion": "0.000015", "input_cache_read": "0.0000003", "input_cache_write": "0.00000375", "web_search": "0.01"}},
        {"id": "vendor/free-one:free", "pricing": {"prompt": "0", "completion": "0"}},
        {"id": "vendor/zero", "pricing": {"prompt": "0", "completion": "0"}},
        {"id": "openrouter/auto", "pricing": {"prompt": "-1", "completion": "-1"}},
    ]
    obs, _ = openrouter.parse({"data": data})
    by = {o.model: o for o in obs}
    assert len(obs) == 21
    c = by["anthropic-claude-3.5-sonnet"]
    assert c.prices == {"input": 3.0, "output": 15.0, "cache_read": 0.3, "cache_write": 3.75}
    assert c.family == "claude-sonnet-3.5" and c.vendor == "anthropic" and c.name == "Claude 3.5 Sonnet"


GOOGLE_MD = """
## Gemini 9 Pro  {% id="gemini-9-pro" %}

{% tabs %}
  {% tab title="Standard" %}
  {% table %}
  * Feature
  * Free Tier
  * Paid Tier, per 1M tokens in USD

  ---

  * Input price
  * Free of charge
  * $2.00, prompts <= 200k tokens   
  $4.00, prompts > 200k tokens

  ---

  * Output price (including thinking tokens)
  * Free of charge
  * $12.00, prompts <= 200k tokens   
  $18.00, prompts > 200k

  ---

  * Context caching price
  * Not available
  * $0.20, prompts <= 200k tokens   
  $0.40, prompts > 200k   
  $4.50 / 1,000,000 tokens per hour (storage price)
  {% /table %}

  {% /tab %}

  {% tab title="Batch" %}
  {% table %}
  * Feature
  * Free Tier
  * Paid Tier, per 1M tokens in USD

  ---

  * Input price
  * Not available
  * $0.375 through December 31, 2026.   
  $0.75 starting January 1, 2027.

  ---

  * Output price
  * Not available
  * $1.875 (text) through December 31, 2026.
  {% /table %}

  {% /tab %}

{% /tabs %}

## Gemini Talk  {% id="gemini-talk" %}

{% tabs %}
  {% tab title="Standard" %}
  {% table %}
  * Feature
  * Free Tier
  * Paid Tier, per 1M tokens in USD

  ---

  * Input price
  * Not available
  * $0.50 (text)

  ---

  * Output price
  * Not available
  * $10.00 (audio)
  {% /table %}

  {% /tab %}

{% /tabs %}
"""


def test_google_parse(monkeypatch):
    from llmprices.collectors import google
    monkeypatch.setattr(google, "parse", google.parse)
    md = GOOGLE_MD + "".join(GOOGLE_MD.replace("gemini-9-pro", f"gemini-x{i}").replace("gemini-talk", f"talk-{i}") for i in range(2))
    obs, _ = google.parse(md)
    got = {(o.model, o.key.tier, o.key.context): o for o in obs if o.model in ("gemini-9-pro", "gemini-talk")}
    assert set(got) == {("gemini-9-pro", "standard", "short"), ("gemini-9-pro", "standard", "long"), ("gemini-9-pro", "batch", "all")}
    assert got[("gemini-9-pro", "standard", "long")].prices == {"input": 4.0, "output": 18.0, "cache_read": 0.4}
    assert got[("gemini-9-pro", "standard", "short")].context_threshold == 200000
    assert got[("gemini-9-pro", "batch", "all")].prices == {"input": 0.375, "output": 1.875}  # current price, not the scheduled one
