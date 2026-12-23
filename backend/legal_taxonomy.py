"""Canonical Indian Legal Taxonomy, Act Alias Resolution, Reference Extraction & Transitional Crosswalk.

Fixes:
  1. Exact-reference collection hijacking (e.g., matching 'Section 10' against Constitution first).
  2. Missing routing for Central Acts (Contract Act, Arbitration Act, Limitation Act, Hindu Marriage Act, etc.).
  3. Transitional awareness for pre- vs post-July 1, 2024 criminal laws (IPC/CrPC/IEA -> BNS/BNSS/BSA).
  4. Context-aware source authority hierarchy.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Optional


@dataclass(frozen=True)
class ActSpec:
    canonical_id: str
    collection: str
    display_name: str
    short_name: str
    year: Optional[int]
    filenames: tuple[str, ...]
    aliases: tuple[str, ...]
    authority_rank: int = 1  # 1=Constitution/Statute, 2=Rules/Gazette, 3=SC, 4=HC/Tribunal, 5=LegalQA


# Authoritative registry built from verified documents indexed in LexAI's local corpus
ACT_REGISTRY: tuple[ActSpec, ...] = (
    ActSpec(
        "constitution_of_india", "constitution", "Constitution of India", "Constitution", 1950,
        ("the_constitution_of_india.pdf",),
        ("constitution of india", "indian constitution", "constitution", "fundamental right",
         "fundamental rights", "fundamental duties", "directive principle", "dpsp", "writ petition",
         "issue writs", "writs", "mandamus", "habeas corpus", "certiorari",
         "संविधान", "రాజ్యాంగం", "రాజ్యాంగంలోని"),
        authority_rank=1,
    ),
    ActSpec(
        "bns_2023", "bns", "Bharatiya Nyaya Sanhita (BNS), 2023", "BNS", 2023,
        ("bns.pdf", "bns2.pdf"),
        ("bharatiya nyaya sanhita", "bhartiya nyaya sanhita", "nyaya sanhita", "bns",
         "भारतीय न्याय संहिता", "భారతీయ న్యాయ సంహిత"),
        authority_rank=1,
    ),
    ActSpec(
        "bnss_2023", "bnss", "Bharatiya Nagarik Suraksha Sanhita (BNSS), 2023", "BNSS", 2023,
        ("bnss.pdf",),
        ("bharatiya nagarik suraksha sanhita", "bhartiya nagarik suraksha", "nagarik suraksha", "bnss",
         "भारतीय नागरिक सुरक्षा संहिता", "భారతీయ నాగరిక సురక్ష సంహిత"),
        authority_rank=1,
    ),
    ActSpec(
        "bsa_2023", "bsa", "Bharatiya Sakshya Adhiniyam (BSA), 2023", "BSA", 2023,
        ("bsa.pdf",),
        ("bharatiya sakshya adhiniyam", "bhartiya sakshya", "sakshya adhiniyam", "bsa",
         "भारतीय साक्ष्य अधिनियम", "భారతీయ సాక్ష్య అధినియం"),
        authority_rank=1,
    ),
    ActSpec(
        "indian_contract_act_1872", "central_acts", "Indian Contract Act, 1872", "Contract Act", 1872,
        ("A187209.pdf",),
        ("indian contract act", "contract act", "breach of contract", "valid contract",
         "संविदा अधिनियम", "काంట్రాక్ట్ చట్టం"),
        authority_rank=1,
    ),
    ActSpec(
        "negotiable_instruments_act_1881", "central_acts", "Negotiable Instruments Act, 1881", "NI Act", 1881,
        ("a1881-26.pdf",),
        ("negotiable instruments act", "negotiable instrument", "ni act", "cheque bounce", "dishonour of cheque",
         "चेक बाउंस", "చెక్ బౌన్స్"),
        authority_rank=1,
    ),
    ActSpec(
        "transfer_of_property_act_1882", "central_acts", "Transfer of Property Act, 1882", "TPA", 1882,
        ("A1882-04.pdf",),
        ("transfer of property act", "transfer of property", "tpa 1882"),
        authority_rank=1,
    ),
    ActSpec(
        "registration_act_1908", "central_acts", "Registration Act, 1908", "Registration Act", 1908,
        ("A1908-16.pdf",),
        ("registration act, 1908", "registration act 1908", "the registration act"),
        authority_rank=1,
    ),
    ActSpec(
        "special_marriage_act_1954", "central_acts", "Special Marriage Act, 1954", "SMA", 1954,
        ("A1954-43E.pdf",),
        ("special marriage act",),
        authority_rank=1,
    ),
    ActSpec(
        "hindu_marriage_act_1955", "central_acts", "Hindu Marriage Act, 1955", "HMA", 1955,
        ("A1955-25Eng.pdf",),
        ("hindu marriage act", "hma 1955"),
        authority_rank=1,
    ),
    ActSpec(
        "hindu_succession_act_1956", "central_acts", "Hindu Succession Act, 1956", "HSA", 1956,
        ("AAA1956suc___30.pdf",),
        ("hindu succession act",),
        authority_rank=1,
    ),
    ActSpec(
        "customs_act_1962", "central_acts", "Customs Act, 1962", "Customs Act", 1962,
        ("aA1962-52.pdf",),
        ("customs act",),
        authority_rank=1,
    ),
    ActSpec(
        "limitation_act_1963", "central_acts", "Limitation Act, 1963", "Limitation Act", 1963,
        ("A1963-36.pdf",),
        ("limitation act", "condone delay", "condonation of delay"),
        authority_rank=1,
    ),
    ActSpec(
        "wildlife_protection_act_1972", "central_acts", "Wild Life (Protection) Act, 1972", "Wildlife Act", 1972,
        ("wildlife_(protection)_act,_1972_no._53_of_1972_date_09.09.1972.pdf",),
        ("wildlife protection act", "wild life protection act", "wildlife act"),
        authority_rank=1,
    ),
    ActSpec(
        "water_act_1974", "central_acts", "Water (Prevention and Control of Pollution) Act, 1974", "Water Act", 1974,
        ("the_water_(prevention_and_control_of_pollution)_act,_1974.pdf",),
        ("water act", "prevention and control of pollution) act, 1974"),
        authority_rank=1,
    ),
    ActSpec(
        "forest_conservation_act_1980", "central_acts", "Forest (Conservation) Act, 1980", "Forest Act", 1980,
        ("the_forest_(conservation)_act,_1980.pdf",),
        ("forest conservation act", "forest (conservation) act"),
        authority_rank=1,
    ),
    ActSpec(
        "air_act_1981", "central_acts", "Air (Prevention and Control of Pollution) Act, 1981", "Air Act", 1981,
        ("air_act-1981.pdf",),
        ("air act", "air (prevention and control of pollution) act"),
        authority_rank=1,
    ),
    ActSpec(
        "environment_protection_act_1986", "central_acts", "Environment (Protection) Act, 1986", "EPA", 1986,
        ("A1986-29.pdf",),
        ("environment protection act", "environment (protection) act"),
        authority_rank=1,
    ),
    ActSpec(
        "arbitration_act_1996", "central_acts", "Arbitration and Conciliation Act, 1996", "Arbitration Act", 1996,
        ("a199626.pdf",),
        ("arbitration and conciliation act", "arbitration act", "appointment of arbitrators"),
        authority_rank=1,
    ),
    ActSpec(
        "it_act_2000", "central_acts", "Information Technology Act, 2000", "IT Act", 2000,
        ("A2000-21 (1).pdf",),
        ("information technology act", "it act", "cyber crime", "computer related offences", "electronic signature"),
        authority_rank=1,
    ),
    ActSpec(
        "competition_act_2002", "central_acts", "Competition Act, 2002", "Competition Act", 2002,
        ("A2003-12.pdf",),
        ("competition act",),
        authority_rank=1,
    ),
    ActSpec(
        "rti_act_2005", "central_acts", "Right to Information Act, 2005", "RTI Act", 2005,
        ("aa2005.pdf",),
        ("right to information", "rti act", "rti", "cpio", "central public information officer"),
        authority_rank=1,
    ),
    ActSpec(
        "domestic_violence_act_2005", "central_acts", "Protection of Women from Domestic Violence Act, 2005", "PWDVA", 2005,
        ("A2005-43.pdf",),
        ("domestic violence act", "protection of women from domestic violence", "pwdva", "dv act"),
        authority_rank=1,
    ),
    ActSpec(
        "pocso_act_2012", "central_acts", "Protection of Children from Sexual Offences Act, 2012", "POCSO", 2012,
        ("AA2012-32.pdf",),
        ("pocso", "protection of children from sexual offences", "penetrative sexual assault"),
        authority_rank=1,
    ),
    ActSpec(
        "companies_act_2013", "central_acts", "Companies Act, 2013", "Companies Act", 2013,
        ("A2013-18.pdf",),
        ("companies act",),
        authority_rank=1,
    ),
    ActSpec(
        "juvenile_justice_act_2015", "central_acts", "Juvenile Justice (Care and Protection of Children) Act, 2015", "JJ Act", 2015,
        ("a2016-2.pdf",),
        ("juvenile justice",),
        authority_rank=1,
    ),
    ActSpec(
        "ibc_2016", "central_acts", "Insolvency and Bankruptcy Code, 2016", "IBC", 2016,
        ("A201631.pdf",),
        ("insolvency and bankruptcy code", "ibc 2016"),
        authority_rank=1,
    ),
    ActSpec(
        "igst_act_2017", "central_acts", "Integrated Goods and Services Tax Act, 2017", "IGST Act", 2017,
        ("A201713.pdf", "a2017-26.pdf"),
        ("integrated goods and services tax", "igst act", "gst compensation"),
        authority_rank=1,
    ),
    ActSpec(
        "consumer_protection_act_2019", "central_acts", "Consumer Protection Act, 2019", "CPA 2019", 2019,
        ("CP Act 2019_1732700731.pdf", "eng201935.pdf"),
        ("consumer protection act", "consumer complaint", "district commission"),
        authority_rank=1,
    ),
    ActSpec(
        "ecommerce_rules_2020", "central_acts", "Consumer Protection (E-Commerce) Rules, 2020", "E-Commerce Rules", 2020,
        ("E commerce rules_1732703966.pdf",),
        ("e-commerce rules", "ecommerce rules"),
        authority_rank=2,
    ),
    ActSpec(
        "dpdp_act_2023", "central_acts", "Digital Personal Data Protection Act, 2023", "DPDP Act", 2023,
        ("a2023-22.pdf",),
        ("digital personal data protection", "dpdp act", "dpdp", "data fiduciary", "data principal"),
        authority_rank=1,
    ),
)

FILENAME_TO_ACT: dict[str, ActSpec] = {
    fname.lower(): spec
    for spec in ACT_REGISTRY
    for fname in spec.filenames
}

CANONICAL_TO_ACT: dict[str, ActSpec] = {spec.canonical_id: spec for spec in ACT_REGISTRY}

# Repealed historical Acts (pre-July 1, 2024) crosswalk to current BNS/BNSS/BSA
TRANSITIONAL_CROSSWALK = {
    "ipc": {
        "old_name": "Indian Penal Code, 1860 (IPC)",
        "new_name": "Bharatiya Nyaya Sanhita, 2023 (BNS)",
        "effective_date": "2024-07-01",
        "target_collection": "bns",
        "sections": {
            "302": "103", "304a": "106", "323": "115", "379": "303",
            "409": "316(5)", "420": "318", "506": "351", "499": "356", "500": "356",
        },
    },
    "crpc": {
        "old_name": "Code of Criminal Procedure, 1973 (CrPC)",
        "new_name": "Bharatiya Nagarik Suraksha Sanhita, 2023 (BNSS)",
        "effective_date": "2024-07-01",
        "target_collection": "bnss",
        "sections": {
            "41": "35", "125": "144", "154": "173", "157": "176",
            "167": "187", "173": "193", "437": "480", "438": "482", "482": "528",
        },
    },
    "iea": {
        "old_name": "Indian Evidence Act, 1872",
        "new_name": "Bharatiya Sakshya Adhiniyam, 2023 (BSA)",
        "effective_date": "2024-07-01",
        "target_collection": "bsa",
        "sections": {
            "24": "22", "25": "23", "45": "39", "65a": "61", "65b": "63", "101": "104", "102": "105",
        },
    },
}


def resolve_act_from_filename(filename: str) -> Optional[ActSpec]:
    base = filename.rsplit("\\", 1)[-1].rsplit("/", 1)[-1].lower()
    return FILENAME_TO_ACT.get(base)


def _norm_digits(text: str) -> str:
    """Convert Devanagari and Telugu numerals to ASCII digits."""
    trans = str.maketrans("०१२३४५६७८९౦౧౨౩౪౫౬౭౮౯", "01234567890123456789")
    return text.translate(trans)


def extract_legal_references(query: str) -> dict[str, list[str]]:
    """Extract ALL Constitutional Articles and statutory Sections mentioned (English/Hindi/Telugu)."""
    q = _norm_digits(query)
    articles: list[str] = []
    sections: list[str] = []

    art_pat = re.compile(
        r"(?:\b(?:article|art\.?)|अनुच्छेद|ఆర్టికల్|అధికరణ)\s*(\d+[a-z]?)",
        re.IGNORECASE,
    )
    sec_pat = re.compile(
        r"(?:\b(?:section|sections|sec\.?|secton|s\.)|धारा|సెక్షన్)\s*(\d+[a-z]?)",
        re.IGNORECASE,
    )
    # Catch patterns like "138 NI Act", "103 BNS", "482 BNSS", "63 BSA"
    post_code_pat = re.compile(
        r"\b(\d+[a-z]?)\s*(?:of\s+(?:the\s+)?)?(?:bns|bnss|bsa|ipc|crpc|ni\s+act|it\s+act|dpdp|pocso)\b",
        re.IGNORECASE,
    )

    for m in art_pat.finditer(q):
        num = m.group(1).lower()
        if num not in articles:
            articles.append(num)
    for m in sec_pat.finditer(q):
        num = m.group(1).lower()
        if num not in sections:
            sections.append(num)
    for m in post_code_pat.finditer(q):
        num = m.group(1).lower()
        if num not in sections:
            sections.append(num)

    return {"articles": articles, "sections": sections}


def resolve_query_routing(query: str, enriched_query: str = "") -> dict:
    """Resolve canonical Act targets, collection targets, judgment cues, and transitional state."""
    q_combined = _norm_digits(f"{query} {enriched_query}".lower())
    refs = extract_legal_references(q_combined)

    matched_acts: list[ActSpec] = []
    for spec in ACT_REGISTRY:
        for alias in spec.aliases:
            if len(alias) <= 4:
                if re.search(rf"(?:^|\W){re.escape(alias)}(?:$|\W)", q_combined):
                    matched_acts.append(spec)
                    break
            elif alias in q_combined:
                matched_acts.append(spec)
                break

    # Deduplicate matched_acts preserving order
    seen_ids: set[str] = set()
    unique_acts: list[ActSpec] = []
    for a in matched_acts:
        if a.canonical_id not in seen_ids:
            seen_ids.add(a.canonical_id)
            unique_acts.append(a)

    # Detect case-law / judgment queries (avoid mistaking statutory effective dates like "10 March 2024" for SC cases)
    has_case_markers = bool(
        re.search(r"\b(insc|scr|vs\.?|v\.|appellant|respondent|judgment|judgement|tribunal|bench)\b", q_combined)
        or re.search(r"\b(?:19[5-9]\d|20[0-2]\d)\s+(?:insc|scr|scc)\b", q_combined)
    )
    is_case_query = bool(
        has_case_markers
        or ("supreme court" in q_combined and not unique_acts and not refs["articles"])
    )

    # Detect transitional / repealed statute cues (IPC, CrPC, Indian Evidence Act)
    repealed_hits: list[str] = []
    if re.search(r"\b(?:ipc|indian\s+penal\s+code)\b", q_combined):
        repealed_hits.append("ipc")
    if re.search(r"\b(?:crpc|code\s+of\s+criminal\s+procedure)\b", q_combined):
        repealed_hits.append("crpc")
    if re.search(r"\b(?:indian\s+evidence\s+act|evidence\s+act)\b", q_combined):
        repealed_hits.append("iea")

    target_collections: list[str] = [a.collection for a in unique_acts]
    if is_case_query and "supreme_court" not in target_collections:
        target_collections.append("supreme_court")
    if re.search(r"\btribunal\b", q_combined) and not unique_acts and "legal_qa" not in target_collections:
        target_collections.append("legal_qa")

    # CRITICAL FIX (Q55): Never hijack historical SC judgment queries referencing IPC into central_acts!
    # Also map repealed codes only toward transitional new-code collection when NOT a pure case judgment.
    transitional_notes: list[str] = []
    mapped_sections: list[str] = []
    if repealed_hits:
        pre_july_2024 = bool(re.search(r"\b(?:202[0-3]|19\d{2})\b|march\s+2024|before\s+bns|old\s+", q_combined))
        for code in repealed_hits:
            cw = TRANSITIONAL_CROSSWALK[code]
            if not is_case_query and cw["target_collection"] not in target_collections:
                target_collections.append(cw["target_collection"])
            for sec in refs["sections"]:
                mapped = cw["sections"].get(sec)
                if mapped:
                    mapped_sections.append(mapped)
                    transitional_notes.append(
                        f"{cw['old_name']} Section {sec} corresponds post-1 July 2024 to {cw['new_name']} Section {mapped} "
                        f"(Note: raw text of repealed {cw['old_name']} is NOT separately indexed in local storage; "
                        f"{'pre-1 July 2024 events continue to be governed substantively by the old Act under Article 20(1) / BNSS s.531 savings.' if pre_july_2024 else 'apply BNS/BNSS/BSA for offences/proceedings on or after 1 July 2024.'})"
                    )
        if not transitional_notes:
            transitional_notes.append(
                "Note: Repealed colonial codes (IPC 1860, CrPC 1973, Indian Evidence Act 1872) are not separately indexed; "
                "new Sanhitas (BNS, BNSS, BSA 2023 effective 1 July 2024) are indexed. Distinguish pre-1 July 2024 offences carefully under Article 20(1)."
            )

    # Deduplicate target collections
    dedup_cols: list[str] = []
    for c in target_collections:
        if c not in dedup_cols:
            dedup_cols.append(c)

    # Rule: If user only asked about "Article N", constitution MUST be eligible;
    # if user only asked "Section N" with NO Constitution mention, NEVER route to constitution!
    allow_constitution = (
        ("constitution" in dedup_cols)
        or (len(refs["articles"]) > 0 and not refs["sections"])
    )

    return {
        "canonical_acts": [a.canonical_id for a in unique_acts],
        "act_specs": unique_acts,
        "target_collections": dedup_cols,
        "articles": refs["articles"],
        "sections": refs["sections"],
        "mapped_transitional_sections": mapped_sections,
        "is_case_query": is_case_query,
        "repealed_codes": repealed_hits,
        "transitional_notes": transitional_notes,
        "allow_constitution": allow_constitution,
    }
