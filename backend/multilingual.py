"""Multilingual Query Detection, Unicode Normalization, Tokenization & Indian Legal Lexicon.

Fixes Critical Improvement 3 (Hindi & Telugu 16.67% Hit@5 collapse):
  - Preserves Devanagari (\u0900-\u097F) and Telugu (\u0C00-\u0C7F) scripts instead of stripping non-ASCII.
  - Normalizes Unicode NFC and regional digits (०-९ / ౦-౯ -> 0-9).
  - Applies language-specific stopword filtering for English, Hindi, and Telugu.
  - Expands Hindi & Telugu legal queries with English statutory & concept equivalents WITHOUT discarding
    the original regional-language question.
"""
from __future__ import annotations

import re
import unicodedata

# Unicode letter/digit token pattern covering Latin, Devanagari, Telugu, Tamil, Kannada, Bengali, etc.
UNICODE_TOKEN_RE = re.compile(
    r"[a-z0-9]+|[\u0900-\u097F]+|[\u0C00-\u0C7F]+|[\u0B80-\u0BFF]+|[\u0C80-\u0CFF]+|[\u0980-\u09FF]+",
    re.IGNORECASE,
)

EN_STOPWORDS = {
    "what", "which", "where", "when", "how", "the", "and", "for", "are", "is",
    "of", "in", "to", "a", "an", "my", "me", "i", "do", "does", "can", "should",
    "about", "under", "law", "laws", "legal", "india", "indian", "act", "section",
    "please", "tell", "explain", "give", "need", "help", "want", "file", "from",
    "with", "have", "been", "this", "that", "your", "their", "its", "there",
    "article", "against", "person", "persons", "anyone", "someone", "says", "say",
}

HI_STOPWORDS = {
    "क्या", "कौन", "कब", "कहाँ", "कैसे", "किस", "किसके", "के", "का", "की", "को", "में",
    "से", "पर", "और", "है", "हैं", "था", "थी", "थे", "होता", "होती", "होते", "अंतर्गत",
    "तहत", "अनुसार", "लिए", "एक", "यह", "वह", "भारत", "भारतीय", "कानून", "सकता", "सकती",
    "हूँ", "हैं", "बताएं", "बताओ", "प्राप्त", "सी", "सा",
}

TE_STOPWORDS = {
    "ఏమిటి", "ఎవరు", "ఎప్పుడు", "ఎక్కడ", "ఎలా", "ప్రకారం", "కింద", "లో", "లోని", "కు", "కి",
    "నుండి", "మరియు", "ఉంది", "ఉన్నాయి", "అంటే", "ఒక", "ఈ", "ఆ", "భారత", "భారతీయ",
    "చట్టం", "చట్టంలోని", "వివరించండి", "చెప్పండి", "ఉన్న", "గలరు", "చేయవచ్చు",
}

# Verified Hindi & Telugu -> Canonical English legal concept & Act mappings
REGIONAL_LEGAL_LEXICON: list[tuple[tuple[str, ...], str]] = [
    # Constitutional terms
    (("संविधान", "రాజ్యాంగం", "రాజ్యాంగంలోని"), "constitution"),
    (("अनुच्छेद", "ఆర్టికల్", "అధికరణ"), "article"),
    (("मौलिक अधिकार", "ప్రాథమిక హక్కులు"), "fundamental rights"),
    (("स्वतंत्रता", "स्वतंत्रताएँ", "స్వేచ్ఛ", "స్వేచ్ఛా హక్కులు"), "freedom speech expression"),
    (("समानता", "సమానత్వం"), "equality before law"),
    (("जीवन", "व्यक्तिगत स्वतंत्रता", "జీవించే హక్కు", "వ్యక్తిగత స్వేచ్ఛ"), "life personal liberty"),
    (("रिट", "రిట్"), "writ habeas corpus mandamus"),
    (("समान नागरिक संहिता",), "uniform civil code"),
    (("मौलिक कर्तव्य",), "fundamental duties"),
    # BNS / Penal terms
    (("भारतीय न्याय संहिता", "భారతీయ న్యాయ సంహిత"), "bharatiya nyaya sanhita bns"),
    (("धारा", "సెక్షన్"), "section"),
    (("हत्या", "హత్య", "హత్యకు"), "murder"),
    (("सजा", "दंड", "శిక్ష", "శిక్షలు"), "punishment imprisonment fine"),
    (("चोरी", "దొంగతనం"), "theft"),
    (("धोखाधड़ी", "छल", "మోసం"), "cheating fraud"),
    (("झपटना", "स्नैचिंग",), "snatching"),
    (("चोट", "గాయం"), "voluntarily causing hurt"),
    (("मानहानि", "పరువు నష్టం"), "defamation"),
    (("धमकी", "బెదిరింపు"), "criminal intimidation"),
    # BNSS / Criminal procedure terms
    (("भारतीय नागरिक सुरक्षा संहिता", "భారతీయ నాగరిక సురక్ష సంహిత"), "bnss"),
    (("गिरफ्तार", "गिरफ्तारी", "అరెస్ట్"), "arrest"),
    (("बिना वारंट", "వారెంట్ లేకుండా"), "without warrant"),
    (("पुलिस", "పోలీసులు"), "police officer cognizable offence"),
    (("अग्रिम जमानत", "ముందస్తు బెయిల్"), "anticipatory bail"),
    (("जमानत", "బెయిల్"), "bail non bailable"),
    (("भरण पोषण", "భరణం"), "maintenance wife children parents"),
    (("एफआईआर", "జీరో ఎఫ్ఐఆర్", "fir"), "fir cognizable information"),
    # BSA / Evidence
    (("भारतीय साक्ष्य अधिनियम", "భారతీయ సాక్ష్య అధినియం"), "bharatiya sakshya adhiniyam bsa"),
    (("इलेक्ट्रॉनिक साक्ष्य", "ఎలక్ట్రానిక్ సాక్ష్యం"), "electronic digital record certificate"),
    (("स्वीकारोक्ति", "कबूलनामा", "ఒప్పుకోలు"), "confession police officer"),
    # Central Acts
    (("संविदा अधिनियम", "अनुबंध", "वैध अनुबंध", "काంట్రాక్ట్ చట్టం", "ఒప్పందం", "ఒప్పందానికి", "చెల్లుబాటు"),
     "indian contract act valid contract agreement free consent consideration"),
    (("शर्तें", "निబంధనలు", "నిబంధనలు"), "conditions agreements lawful consideration"),
    (("चेक बाउंस", "चेक अनादरण", "చెక్ బౌన్స్"),
     "negotiable instruments act dishonour cheque insufficiency funds 138"),
    (("कानूनी कार्रवाई", "చట్టపరమైన చర్యలు"), "legal action prosecution"),
    (("सूचना का अधिकार", "సమాచార హక్కు"), "right to information rti cpio"),
    (("घरेलू हिंसा", "గృహ హింస"), "domestic violence aggrieved magistrate"),
    (("उपभोक्ता", "వినియోగదారుల"), "consumer protection district commission"),
    (("तलाक", "విడాకులు"), "hindu marriage divorce"),
    (("डेटा संरक्षण", "डेटा", "డేటా రక్షణ"), "digital personal data protection consent"),
    (("मध्यस्थता", "మధ్యవర్తిత్వం"), "arbitration arbitrator appointment"),
]


def normalize_text(text: str) -> str:
    """Apply NFC normalization and convert Indic digits to ASCII."""
    nfc = unicodedata.normalize("NFC", text or "")
    trans = str.maketrans("०१२३४५६७८९౦౧౨౩౪౫౬౭౮౯", "01234567890123456789")
    return nfc.translate(trans)


def detect_query_language(text: str) -> str:
    """Detect whether query is primarily Hindi ('hi'), Telugu ('te'), or English ('en')."""
    hi_cnt = len(re.findall(r"[\u0900-\u097F]", text))
    te_cnt = len(re.findall(r"[\u0C00-\u0C7F]", text))
    if te_cnt >= 3 and te_cnt >= hi_cnt:
        return "te"
    if hi_cnt >= 3:
        return "hi"
    return "en"


def extract_multilingual_expansions(text: str) -> str:
    """Match Hindi/Telugu legal terms and return normalized English statutory anchors."""
    norm = normalize_text(text)
    additions: list[str] = []
    for triggers, eng in REGIONAL_LEGAL_LEXICON:
        if any(t in norm for t in triggers):
            additions.append(eng)
    return " ".join(additions)


def tokenize_unicode(text: str, strip_stopwords: bool = True) -> list[str]:
    """Tokenize Unicode text preserving Latin, Devanagari, and Telugu words without emptying."""
    norm = normalize_text(text).lower()
    raw_tokens = UNICODE_TOKEN_RE.findall(norm)
    if not strip_stopwords:
        return raw_tokens
    all_stop = EN_STOPWORDS | HI_STOPWORDS | TE_STOPWORDS
    filtered = [tok for tok in raw_tokens if tok not in all_stop and (len(tok) > 1 or tok.isdigit())]
    return filtered


def prepare_multilingual_query(query: str) -> dict:
    """Preserve original query and generate search-enriched tokens + normalized text."""
    orig_nfc = normalize_text(query).strip()
    lang = detect_query_language(orig_nfc)
    expansions = extract_multilingual_expansions(orig_nfc)

    combined_for_search = f"{orig_nfc} {expansions}".strip() if expansions else orig_nfc
    tokens_all = tokenize_unicode(combined_for_search, strip_stopwords=False)
    tokens_keywords = tokenize_unicode(combined_for_search, strip_stopwords=True)
    if not tokens_keywords:
        tokens_keywords = tokens_all[:8]

    return {
        "original_query": orig_nfc,
        "detected_language": lang,
        "english_expansions": expansions,
        "search_query": combined_for_search,
        "tokens": tokens_all,
        "keywords": tokens_keywords[:12],
    }
