from . import anthropic, azure, bedrock, google, groq, openai, openrouter, xai

COLLECTORS = {
    "openai": openai.collect,
    "anthropic": anthropic.collect,
    "google": google.collect,
    "xai": xai.collect,
    "azure": azure.collect,
    "bedrock": bedrock.collect,
    "groq": groq.collect,
    "openrouter": openrouter.collect,
}
