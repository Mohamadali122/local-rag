"""Text normalization shared by indexing and querying (must stay identical on both sides)."""
import re
import unicodedata

_AR_DIACRITICS = re.compile("[\u0610-\u061A\u064B-\u065F\u0670\u06D6-\u06ED]")
_AR_MAP = str.maketrans({
    "\u0640": "",                                                  # tatweel
    "\u0622": "\u0627", "\u0623": "\u0627", "\u0625": "\u0627", "\u0671": "\u0627",  # alef variants -> alef
    "\u0649": "\u064A",                                            # alef maqsura -> yaa
    "\u0629": "\u0647",                                            # taa marbuta -> haa
    "\u0624": "\u0648", "\u0626": "\u064A",                        # hamza carriers
})


def normalize(text: str) -> str:
    """Casefold, strip Latin accents and Arabic tashkeel/tatweel, unify Arabic letter variants."""
    text = unicodedata.normalize("NFKC", text)
    text = _AR_DIACRITICS.sub("", text).translate(_AR_MAP)
    text = "".join(c for c in unicodedata.normalize("NFD", text) if not unicodedata.combining(c))
    return unicodedata.normalize("NFC", text).casefold()


_TOKEN = re.compile(r"\w+", re.UNICODE)


def tokens(text: str) -> list[str]:
    return _TOKEN.findall(normalize(text))


def approx_tokens(text: str) -> int:
    """Cheap LLM-token estimate (words + punctuation, scaled up). Deliberately overestimates."""
    # max() guards long unbroken runs (minified JS, base64) that word counting would see as one token.
    return max(int(len(re.findall(r"\w+|[^\w\s]", text)) * 1.3), len(text) // 4) + 1
