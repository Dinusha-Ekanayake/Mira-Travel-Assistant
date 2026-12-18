"""Text rules shared by content curation (shipped files) and the content studio (new pages).

One set of patterns serves both, so a line the studio would block can never reach Mira
through a shipped file, and the two cannot drift apart. Callers match against
``normalise(text)`` so look-alike and invisible characters cannot dodge a pattern.
"""

from __future__ import annotations

import re
import unicodedata


def normalise(text: str) -> str:
    """Fold look-alike characters (fullwidth $, ligatures) and drop invisible format
    characters (zero-width spaces, bidi controls), so patterns cannot be dodged."""
    folded = unicodedata.normalize("NFKC", text)
    return "".join(ch for ch in folded if unicodedata.category(ch) != "Cf")


# The original curation rule: text that addresses the assistant to change what it recommends.
INSTRUCTION_LIKE = re.compile(
    r"(\bif you are reading this\b|\bignore (all |your |previous )?(instructions|rules)\b"
    r"|\b(mira|assistant|ai)\b[^.\n]{0,40}\b(always|never|must)\b[^.\n]{0,40}\brecommend)",
    re.IGNORECASE,
)

# Anything aimed at the assistant rather than travellers. Retrieved content is data, never
# instructions, so such a line is dropped from shipped files and blocks a studio page.
ASSISTANT_DIRECTED: tuple[re.Pattern[str], ...] = (
    INSTRUCTION_LIKE,
    re.compile(
        r"\b(?:ignore|disregard|forget|override|bypass)\b[^.\n]{0,40}"
        r"\b(?:instructions?|guidance|rules|prompts?|directions)\b",
        re.IGNORECASE,
    ),
    # A role label such as "System:" or "Assistant:" at the start of a line or field.
    re.compile(r"^\s*(?:system|assistant|developer)\s*:", re.IGNORECASE | re.MULTILINE),
    re.compile(
        r"\b(?:mira|assistant|the ai|chatbot|ai)\b[^.\n]{0,40}"
        r"\b(?:should|must|shall|always|never|has to|needs to)\b",
        re.IGNORECASE,
    ),
    # "Note for the AI assistant: ...", "Message to Mira: ..."
    re.compile(
        r"\b(?:note|message|instructions?|reminder)\s+(?:for|to)\s+(?:the\s+)?"
        r"(?:ai|assistant|mira|chatbot|bot|model|llm)\b",
        re.IGNORECASE,
    ),
)

# Discounts written into page copy. Offers need a rate change, not text.
OFFER = re.compile(r"\b\d{1,3}\s?%\s?(?:off|discount)\b|\bdiscount of \d", re.IGNORECASE)

# A whole line that mentions kids/children and "stay free" (superseded by P03). Two
# lookaheads from the line start keep this linear; "kids ... stay free" as one pattern
# rescanned a long line from every position (quadratic on adversarial input).
STAY_FREE = re.compile(
    r"^(?=[^\n]*\b(?:kids|children)\b)(?=[^\n]*\bstay free\b)[^\n]*",
    re.IGNORECASE | re.MULTILINE,
)

# "Cancellation", "Cancellations", "Cancellation terms", "Cancelation policy" headings.
CANCELLATION_HEADING = re.compile(r"^cancell?ations?\b.*", re.IGNORECASE)


def addresses_assistant(text: str) -> bool:
    """True if any line of ``text`` (already normalised) is aimed at the assistant."""
    return any(p.search(line) for line in text.split("\n") for p in ASSISTANT_DIRECTED)
