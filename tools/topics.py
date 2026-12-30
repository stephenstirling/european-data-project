"""Titles and descriptions of the topic pages (web/<slug>/index.html).

Search engines ignore everything after a "#", so the tabs on the home page are
one page to them. Each topic here gets a real address with the same live charts.
Keep titles under about 60 characters and descriptions under about 155, or
search results cut them short. Run tools/build_seo.py after editing.
"""

# section id in web/index.html -> page
TOPICS = {
    "ukraine": {
        "slug": "ukraine",
        "title": "Ukraine war data: casualties, refugees, air alerts",
        "h1": "Ukraine war: casualties, refugees and air raid alerts",
        "description": "Verified civilian casualties, Ukrainian refugees by host country and air raid alerts, "
                       "charted from UN and Eurostat data with the limits of each figure.",
    },
    "accession": {
        "slug": "accession",
        "title": "EU accession progress by country: chapters tracker",
        "h1": "EU accession progress by country",
        "description": "How far Montenegro, Albania, Ukraine, Moldova, Serbia and other candidates are towards "
                       "joining the EU: chapters opened, chapters closed and milestones.",
    },
    "energy": {
        "slug": "energy",
        "title": "EU gas storage and gas flows by route",
        "h1": "EU gas storage and gas flows by route",
        "description": "Daily EU gas storage by country, gas moving in and out of storage, and pipeline gas "
                       "flows by route, charted from open data.",
    },
    "russiangas": {
        "slug": "russian-gas",
        "title": "Russian LNG ban tracker: is gas still arriving?",
        "h1": "Is Russian gas still arriving in the EU?",
        "description": "Tracking the EU ban on Russian LNG from 1 January 2027: monthly imports, the deadlines, "
                       "what the ban leaves out and where official data disagree.",
    },
    "conflict": {
        "slug": "conflict",
        "title": "Ceasefire violations in the news: daily tracker",
        "h1": "Ceasefire violations: what news coverage shows",
        "description": "Daily news coverage of ceasefire violations and truce breaches, and why coverage can't be "
                       "used to count them. Data from GDELT.",
    },
    "migration": {
        "slug": "migration",
        "title": "EU asylum applications and border refusals data",
        "h1": "EU asylum applications and border refusals",
        "description": "Asylum applications in the EU by month and country, and people refused entry at the "
                       "border, charted from Eurostat with the limits of each figure.",
    },
    "cyber": {
        "slug": "cyber",
        "title": "Cyberattacks in Europe: incidents and news coverage",
        "h1": "Cyberattacks in Europe: incidents and news coverage",
        "description": "Reported cyberattacks and ransomware in Europe: a sourced list of incidents and daily news "
                       "coverage, with what each one can and can't show.",
    },
    "defense": {
        "slug": "defence",
        "title": "NATO and EU defence spending by country",
        "h1": "NATO and European defence spending by country",
        "description": "Defence spending as a share of GDP and per person for NATO and EU countries, compared "
                       "across NATO, Eurostat and SIPRI figures.",
    },
    "incidents": {
        "slug": "incident-record",
        "title": "Sabotage claims in Europe: how they held up",
        "h1": "Sabotage claims in Europe: how they held up",
        "description": "Nord Stream, cut Baltic cables, arson and exploding parcels: what was first claimed, "
                       "what courts and investigators found, and what is still open.",
    },
    "elections": {
        "slug": "elections",
        "title": "European elections: calendar, results and EU stance",
        "h1": "European elections: calendar and results",
        "description": "Upcoming national elections in Europe, results from the past year and how parties' views of "
                       "the EU compare with defence spending. Every entry is sourced.",
    },
}
