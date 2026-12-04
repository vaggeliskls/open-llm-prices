from . import anthropic, azure, bedrock, openai

COLLECTORS = {
    "openai": openai.collect,
    "anthropic": anthropic.collect,
    "azure": azure.collect,
    "bedrock": bedrock.collect,
}
