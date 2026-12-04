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
    ])
    obs, _, _ = bedrock.parse([("AmazonBedrockFoundationModels", "us-east-1", doc)])
    by = {(o.model, o.key.tier, o.key.endpoint, o.key.context): o for o in obs}
    assert by[("claude-opus-4.5", "standard", "global", "all")].prices == {
        "input": 5, "output": 25, "cache_write": 6.25, "cache_write_long": 10}
    assert by[("claude-opus-4.5", "standard", "regional", "all")].prices == {"input": 5.5}
    assert by[("claude-opus-4.5", "batch", "regional", "all")].prices == {"input": 2.75}
    assert by[("llama-3-8b", "standard", "regional", "all")].prices == {"input": 0.3}
    assert by[("gpt-5.4", "standard", "global", "short")].prices == {"input": 2.5}  # vendor prefix stripped
    assert by[("gpt-5.4", "standard", "global", "long")].prices == {"input": 5}
    assert all(o.key.tier != "provisioned" for o in obs)
