"""The one closed answer form as JSON schema, cut down to what each provider supports.

A provider may ignore or refuse a keyword that it does not know, so only keywords from its
own documentation are sent. The answer is checked again with `Classified` in any case.
"""

from typing import Any, Final

from app.ai.types import Classified

# Gemini generateContent, structured output guide. Titles are supported too, but only cost tokens.
_GEMINI_KEYWORDS: Final = frozenset(
    {"type", "enum", "properties", "required", "additionalProperties"}
)
# Groq strict mode: every field required, every object closed. Its guide shows no other limits.
_GROQ_KEYWORDS: Final = frozenset(
    {"type", "enum", "properties", "required", "additionalProperties"}
)


def _subset(
    node: dict[str, Any], known: dict[str, Any], keywords: frozenset[str]
) -> dict[str, Any]:
    if "$ref" in node:
        node = known[node["$ref"].rsplit("/", 1)[-1]]
    kept = {keyword: value for keyword, value in node.items() if keyword in keywords}
    if "properties" in kept:
        kept["properties"] = {
            name: _subset(child, known, keywords) for name, child in kept["properties"].items()
        }
    return kept


def _for_provider(keywords: frozenset[str]) -> dict[str, Any]:
    full = Classified.model_json_schema()
    return _subset(full, full.get("$defs", {}), keywords)


GEMINI_SCHEMA: Final = _for_provider(_GEMINI_KEYWORDS)
GROQ_SCHEMA: Final = _for_provider(_GROQ_KEYWORDS)
