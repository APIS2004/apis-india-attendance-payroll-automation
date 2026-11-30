"""HR Assistant: one streaming gateway over two providers (Groq for quick answers, Google Gemini for deeper work).

    ai/redact.py     masks personal identifiers before anything leaves APIS
    ai/prompts.py    the system instruction (APIS India HR Virtual Assistant, no guessing about people)
    ai/context.py    non-personal reference material (holiday calendar, HR policy files); the place to plug in RAG later
    ai/providers/    Groq and Gemini over plain HTTPS (httpx, already a dependency), both yielding the same chunks
    ai/gateway.py    order of providers, failover before the first word, one SSE event format for the browser
"""
