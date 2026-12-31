"""European Data Project API.

A read layer over Postgres. The fetchers do the work; this exposes what they
wrote, plus the figures built in api/charts.py.

Panels carry CONTEXT, not just numbers: what each series measures, what it
does NOT measure, where it comes from, and how often it updates. That metadata
travels with the figure so the dashboard can't show a number without its
caveat.
"""
from __future__ import annotations

import csv
import io
import json
import os
import re
import threading
from contextlib import contextmanager
from datetime import date, datetime, timedelta, timezone
from typing import Annotated, Optional

import psycopg2
import psycopg2.extras
from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import Response
from fastapi.middleware.cors import CORSMiddleware

import charts

app = FastAPI(title="European Data Project API")

app.add_middleware(
    CORSMiddleware, allow_origins=["*"], allow_methods=["GET"], allow_headers=["*"],
)


# The API's own database login allows 20 connections, and the whole database 40.
# A burst of charts could ask for more than that and fail, so requests queue here
# for one of a fixed number instead. Well under 20, to leave room for a restart.
_DB_SLOTS = threading.BoundedSemaphore(12)


@contextmanager
def get_conn():
    """One connection for the length of a `with` block, then closed.

    psycopg2's own `with conn:` ends the transaction but leaves the connection
    open. Never nest these: a request must not hold one slot and wait for another.
    """
    with _DB_SLOTS:
        conn = psycopg2.connect(
            host=os.environ.get("POSTGRES_HOST", "db"),
            port=os.environ.get("POSTGRES_PORT", "5432"),
            dbname=os.environ["POSTGRES_DB"],
            user=os.environ["POSTGRES_USER"],
            password=os.environ["POSTGRES_PASSWORD"],
        )
        try:
            with conn:
                yield conn
        finally:
            conn.close()


# ---------------------------------------------------------------------------
# Panel definitions. Each entry says what to query, how to draw it, and — just
# as importantly — how to describe it honestly to a reader.
#
#   measures / caveat : shown under the chart. `caveat` is not optional
#                       decoration; several of these series are easy to
#                       misread without it.
#   cadence           : how often the underlying source actually updates, which
#                       is often much slower than our fetch interval.
# ---------------------------------------------------------------------------
# Sentinel for "the row whose country is NULL", i.e. the Europe-wide figure.
# Plain None can't be used because a missing dict key also yields None.
EU_AGGREGATE = "__eu_aggregate__"


# ISO code -> display name for the accession charts. Codes are what the
# fetcher stores; names are what a reader needs to see.
ACCESSION_NAMES = {
    "ME": "Montenegro", "AL": "Albania", "RS": "Serbia", "UA": "Ukraine",
    "MD": "Moldova", "MK": "North Macedonia", "BA": "Bosnia & Herzegovina",
    "GE": "Georgia", "TR": "Türkiye", "XK": "Kosovo",
}

# EU/EEA country names for the country-bar charts. Eurostat returns codes;
# a reader wants names. Codes not listed here fall through unchanged.
EU_NAMES = {
    "AT": "Austria", "BE": "Belgium", "BG": "Bulgaria", "HR": "Croatia",
    "CY": "Cyprus", "CZ": "Czechia", "DK": "Denmark", "EE": "Estonia",
    "FI": "Finland", "FR": "France", "DE": "Germany", "EL": "Greece",
    "HU": "Hungary", "IE": "Ireland", "IT": "Italy", "LV": "Latvia",
    "LT": "Lithuania", "LU": "Luxembourg", "MT": "Malta", "NL": "Netherlands",
    "PL": "Poland", "PT": "Portugal", "RO": "Romania", "SK": "Slovakia",
    "SI": "Slovenia", "ES": "Spain", "SE": "Sweden", "NO": "Norway",
    "CH": "Switzerland", "IS": "Iceland", "UA": "Ukraine", "MD": "Moldova",
    "LI": "Liechtenstein",
}

# Countries that turn up in ceasefire headlines (see FIPS_TO_ISO in the fetcher).
WORLD_NAMES = {
    "GR": "Greece", "US": "United States", "IL": "Israel", "PS": "Palestine", "LB": "Lebanon",
    "SY": "Syria", "IR": "Iran", "IQ": "Iraq", "YE": "Yemen", "UA": "Ukraine",
    "RU": "Russia", "AM": "Armenia", "AZ": "Azerbaijan", "GE": "Georgia",
    "TR": "Turkey", "EG": "Egypt", "JO": "Jordan", "SA": "Saudi Arabia",
    "QA": "Qatar", "AE": "UAE", "SD": "Sudan", "SS": "South Sudan",
    "ET": "Ethiopia", "ER": "Eritrea", "SO": "Somalia", "LY": "Libya",
    "CD": "DR Congo", "CG": "Congo", "RW": "Rwanda", "BI": "Burundi",
    "UG": "Uganda", "KE": "Kenya", "NG": "Nigeria", "ML": "Mali",
    "BF": "Burkina Faso", "NE": "Niger", "TD": "Chad", "CM": "Cameroon",
    "MZ": "Mozambique", "AO": "Angola", "ZA": "South Africa", "IN": "India",
    "PK": "Pakistan", "AF": "Afghanistan", "CN": "China", "TW": "Taiwan",
    "KP": "North Korea", "KR": "South Korea", "JP": "Japan", "MM": "Myanmar",
    "TH": "Thailand", "KH": "Cambodia", "PH": "Philippines", "ID": "Indonesia",
    "BD": "Bangladesh", "VE": "Venezuela", "CO": "Colombia", "MX": "Mexico",
    "BR": "Brazil", "HT": "Haiti", "GB": "United Kingdom", "BY": "Belarus",
    "XK": "Kosovo", "CA": "Canada", "AU": "Australia", "ZW": "Zimbabwe",
}

PANELS = {
    # --- Energy -----------------------------------------------------------
    "gas_storage_eu": {
        "country": EU_AGGREGATE,
        "title": "EU gas storage, % full",
        "category": "energy",
        "source_key": "gie-agsi",
        "stale_after_days": 4,
        "kind": "timeseries",
        "metric_name": "gas_storage_full_pct",
        "aggregate": False,
        "y_title": "% of working capacity",
        "source": "GIE AGSI+",
        "cadence": "Daily, about one day behind",
        "measures": "How full EU underground gas storage is, as a share of working capacity, "
                     "reported daily by the storage operators themselves.",
        "caveat": "A percentage of capacity, not a volume. Capacity itself changes as sites are "
                   "added or mothballed, so a flat line can hide a shrinking denominator — read it "
                   "alongside the TWh series rather than on its own. The EU storage regulation sets "
                   "a filling target for 1 November, but the level has been revised more than once; "
                   "check the current figure before quoting one.",
        "days": 400,
    },
    "gas_storage_twh": {
        "country": EU_AGGREGATE,
        "title": "Gas in storage",
        "category": "energy",
        "source_key": "gie-agsi",
        "stale_after_days": 4,
        "kind": "timeseries",
        "metric_name": "gas_in_storage_twh",
        "aggregate": False,
        "zero_baseline": False,
        "y_title": "TWh",
        "source": "GIE AGSI+",
        "cadence": "Daily, about one day behind",
        "measures": "Absolute energy held in EU underground storage, in terawatt-hours.",
        "caveat": "The volume that matters for supply, as opposed to the percentage that gets "
                   "quoted. Winter draw and summer injection dominate the shape, so compare against "
                   "the same week in previous years rather than against last month.",
        "days": 400,
    },
    "gas_storage_by_country": {
        "title": "Storage by country, % full",
        "category": "energy",
        "source_key": "gie-agsi",
        "stale_after_days": 4,
        "kind": "country_bar",
        "metric_name": "gas_storage_full_pct",
        "latest_only": True,
        "top_n": 25,
        "y_title": "% full",
        "source": "GIE AGSI+",
        "cadence": "Daily",
        "measures": "How full each country's storage is on the latest reported gas day, with the EU as a whole for comparison.",
        "caveat": "Percentages are not comparable as supply: a state with small capacity can sit at "
                   "100% and still hold a fraction of what a larger neighbour holds at 60%. Ukraine "
                   "is included — its storage is the largest in Europe and a security question in "
                   "its own right.",
        "days": 30,
    },
    "gas_flows": {
        "country": EU_AGGREGATE,
        "title": "Injection and withdrawal",
        "category": "energy",
        "source_key": "gie-agsi",
        "stale_after_days": 4,
        "kind": "multiseries",
        "series": {"injection": "gas_injection_gwh", "withdrawal": "gas_withdrawal_gwh"},
        "y_title": "GWh per day",
        "source": "GIE AGSI+",
        "cadence": "Daily",
        "measures": "Gas flowing into storage against gas drawn out, across the EU.",
        "caveat": "The crossover points mark the start and end of the heating season. A withdrawal "
                   "spike in mild weather, or injection failing to start on time, is the signal "
                   "worth noticing — not the absolute level.",
        "days": 400,
    },
    # --- Caspian gas into Europe (ENTSOG border points) --------------------
    "gas_route_map": {
        "title": "Caspian gas into Europe",
        "category": "energy",
        "source_key": "entsog",
        "stale_after_days": 4,
        "kind": "gasmap",
        "metric_name": "entsog_flow_gwh_kipoi",   # freshness only
        "source": "ENTSOG; imagery NASA Blue Marble; relief and outlines Natural Earth",
        "cadence": "Daily, about one day behind",
        "measures": "Where gas from Azerbaijan's Shah Deniz field crosses into the EU along the "
                     "Southern Gas Corridor (SCP, TANAP, TAP), and how much of each border pipe is "
                     "in use. Dots are the three EU border points with live data: Kipoi (Türkiye to "
                     "Greece), Strandzha (Türkiye to Bulgaria, where TurkStream gas arrives) and "
                     "Melendugno (TAP into Italy). Tap or hover a dot for its latest reading. Thin dotted "
                     "lines are other gas pipelines (Blue Stream, TurkStream, Greenstream, Transmed, "
                     "the Greece-Bulgaria interconnector) and the dashed line is the BTC oil pipeline, "
                     "drawn for context only. Drag the map to pan and use the buttons to zoom, or choose "
                     "Balkans for a close-up of the crossings.",
        "caveat": "A border reading is gas passing a point, not who supplied a country: swaps and "
                   "contracts can differ, and Kipoi gas is not all Azerbaijani. ENTSOG does not "
                   "cover Azerbaijan, Georgia or Türkiye's own pipelines, so the route there is "
                   "drawn but carries no data. Pipeline routes are traced "
                   "from published maps through their main waypoints and simplified, so they show "
                   "roughly where each line runs, not its surveyed path. A hollow grey ring means no telemetry for that gas day, never zero. Capacity is the operator's "
                   "published technical capacity, which is updated irregularly.",
        "days": 60,
    },
    "gas_route_flows": {
        "title": "Daily flow at the border points",
        "category": "energy",
        "source_key": "entsog",
        "stale_after_days": 4,
        "kind": "multiseries",
        "series": {"Kipoi, TR to GR (TAP)": "entsog_flow_gwh_kipoi|GR",
                   "Strandzha, TR to BG (TurkStream)": "entsog_flow_gwh_strandzha|BG",
                   "Melendugno, TAP into IT": "entsog_flow_gwh_melendugno|IT"},
        "shared_axis": True,
        "y_title": "GWh per day",
        "source": "ENTSOG Transparency Platform",
        "cadence": "Daily, about one day behind",
        "measures": "Physical gas flow per gas day at the three EU border points on the "
                     "Southern Gas Corridor and TurkStream routes, for the last 60 days.",
        "caveat": "Figures for the latest days are provisional and ENTSOG can revise them. "
                   "Strandzha sums its two measurement points.",
        "days": 60,
    },

    "eu_russian_lng": {
        "title": "Russian LNG into the EU",
        "category": "energy",
        "source_key": "bruegel-lng",
        # Kept by hand; Bruegel posts a month early in the next one.
        "stale_after_days": 80,
        "kind": "timeseries",
        "metric_name": "eu_lng_russia_mcm",
        "country": "EU27_2020",
        "aggregate": False,
        "y_title": "million cubic metres",
        "source": "Bruegel, European natural gas imports, based on Bloomberg",
        "cadence": "Monthly",
        "measures": "Liquefied natural gas from Russia arriving in the EU each month. EU law ends these "
                     "imports from 1 January 2027, and Russian pipeline gas from autumn 2027.",
        "caveat": "Tanker cargoes only. Russian gas also arrives by the TurkStream pipeline, part of the "
                   "Strandzha flow shown on the Energy tab. Bruegel revises recent months. Eurostat's "
                   "monthly figures are lower: they show none for France, though Eurostat's annual "
                   "figures show France among the largest buyers.",
        "days": 2200,
    },
    "eu_russian_lng_share": {
        "title": "Russia's share of EU LNG imports",
        "category": "energy",
        "source_key": "bruegel-lng",
        "stale_after_days": 80,
        "kind": "timeseries",
        "metric_name": "eu_lng_russia_share",
        "country": "EU27_2020",
        "aggregate": False,
        "y_title": "% of all LNG imports",
        "source": "Calculated from Bruegel, European natural gas imports, based on Bloomberg",
        "cadence": "Monthly",
        "measures": "Of all the liquefied natural gas arriving in the EU each month, the percentage "
                     "that came from Russia.",
        "caveat": "A falling share can mean less Russian gas or more gas from elsewhere, so read it "
                   "with the volume chart. Pipeline gas is not included.",
        "days": 2200,
    },

    # --- Accession --------------------------------------------------------
    # --- Day-ahead electricity prices (Energy-Charts, CC BY 4.0) ------------
    "power_price_trend": {
        "title": "Day-ahead electricity prices",
        "category": "energy",
        "source_key": "energy-charts",
        "stale_after_days": 4,
        "kind": "multiseries",
        "series": {"Germany": "power_dayahead_eur_mwh|DE",
                   "France": "power_dayahead_eur_mwh|FR",
                   "Italy (North)": "power_dayahead_eur_mwh|IT",
                   "Netherlands": "power_dayahead_eur_mwh|NL",
                   "Poland": "power_dayahead_eur_mwh|PL",
                   "Hungary": "power_dayahead_eur_mwh|HU"},
        "shared_axis": True,
        "y_title": "EUR per MWh, daily average",
        "source": "Energy-Charts (Fraunhofer ISE); Bundesnetzagentur | SMARD.de, CC BY 4.0",
        "cadence": "Daily",
        "measures": "The average day-ahead wholesale electricity price each day for six "
                     "markets, over the last 60 days.",
        "caveat": "Wholesale auction prices, not what households pay, which adds network charges, "
                   "taxes and supplier margins. Italy is its northern zone, Germany includes "
                   "Luxembourg. Only markets whose prices are openly licensed are shown. A daily average hides the evening peaks that drive many of the "
                   "costs.",
        "days": 60,
    },
    "power_price_by_country": {
        "title": "Electricity prices by country",
        "category": "energy",
        "source_key": "energy-charts",
        "stale_after_days": 4,
        "kind": "country_bar",
        "metric_name": "power_dayahead_eur_mwh",
        "latest_only": True,
        "top_n": 25,
        "decimals": 0,
        "y_title": "EUR per MWh, latest day",
        "source": "Energy-Charts (Fraunhofer ISE); Bundesnetzagentur | SMARD.de, CC BY 4.0",
        "cadence": "Daily",
        "measures": "The average day-ahead wholesale price on each country's latest day, for the "
                     "countries whose prices are openly licensed, highest "
                     "first. Gaps between neighbours show where cross-border lines are full.",
        "caveat": "Many countries, such as Spain and Greece, are missing because their prices "
                   "are not free to republish. One bidding zone stands for each country (northern Italy, western Denmark, "
                   "southern Norway and Sweden), so a national average could differ. Wholesale, "
                   "not retail, prices.",
        "days": 10,
    },
    "accession_chapters": {
        "title": "Negotiating chapters, of 33",
        "category": "accession",
        "source_key": "council-eu",
        "stale_after_days": 45,  # hand-kept: as_of is the last check, see the CSV
        "kind": "stacked_progress",
        "series": {"closed": "chapters_closed",
                    "opened": "chapters_in_progress",
                    "remaining": "chapters_remaining"},
        "total": 33,
        "y_title": None,
        "source": "Council of the EU",
        "cadence": "After each Accession Conference",
        "measures": "How far each candidate has progressed through the 33 negotiating "
                     "chapters: provisionally closed, opened but not closed, and not yet opened.",
        "caveat": "Provisional closure is not final — under the negotiating principles, "
                   "nothing is settled until agreement is reached on all chapters. Chapter "
                   "count also says nothing about difficulty: the rule-of-law chapters are "
                   "far harder than the rest and are deliberately closed last. Target "
                   "dates and Commission roadmaps (published 4 Nov 2026) are plans, not "
                   "stage changes: a country's own accession target is not a forecast, "
                   "and this chart moves only on Council decisions at an Accession "
                   "Conference. Türkiye's talks have been at a standstill since June "
                   "2018, so its opened chapters are not moving.",
        "days": 3650,
    },
    "accession_alignment": {
        "title": "Acquis alignment score",
        "category": "accession",
        "source_key": "council-eu",
        "stale_after_days": 950,  # annual: year Y lands mid-Y+1, Y+1 mid-Y+2
        "kind": "country_bar",
        "latest_only": True,
        "metric_name": "acquis_alignment_score",
        "aggregate": False,
        "y_title": "score, 0-100",
        "source": "Bruegel (Dabrowski & Louro)",
        "cadence": "Annual",
        "measures": "Each candidate's average preparedness across the 33 negotiating "
                     "chapters in the latest Commission report, from Bruegel's coding of "
                     "the Commission's wording on a 0-100 scale.",
        "caveat": "A third-party reading of narrative reports, not an official score: the "
                   "Commission publishes no number. A plain average treats every chapter "
                   "as equal, though the rule-of-law chapters weigh far more in practice.",
        "days": 3650,
    },

    # --- Ukraine ----------------------------------------------------------
    "ua_casualties": {
        "title": "Civilian casualties",
        "source_key": "hrmmu",
        # Measured from the START of the newest month: August data published
        # mid-September is 75+ days old by the time September's figures land
        # in mid-October, so 75 flagged a perfectly current panel as stale.
        "stale_after_days": 90,
        "category": "ukraine",
        "kind": "multiseries",
        "series": {"killed": "civilians_killed", "injured": "civilians_injured"},
        "y_title": "civilians / month",
        "source": "UN HRMMU",
        "cadence": "Monthly, published mid-following-month",
        "measures": "Civilians killed and injured in Ukraine, verified by UN human rights monitors.",
        "caveat": "These are verified minimums, not estimates of the true toll. HRMMU states actual "
                   "figures are likely considerably higher — verification lags, and access to occupied "
                   "areas is limited. HRMMU also revises earlier months as verification continues: "
                   "July 2026 was first published as 437 killed and later reported as 448, so a "
                   "month's figure can rise after it first appears.",
        "days": 730,
    },
    "ua_protection_stock": {
        "title": "Under temporary protection in the EU",
        "source_key": "eurostat",
        "stale_after_days": 100,
        "category": "ukraine",
        "kind": "timeseries",
        "metric_name": "temporary_protection_beneficiaries",
        # Pinned to Eurostat's own EU27 total. The response also carries every
        # member state, so summing all rows would count each person twice.
        "country": "EU27_2020",
        "aggregate": False,
        "zero_baseline": False,
        "y_title": "people",
        "source": "Eurostat (migr_asytpsm)",
        "cadence": "Monthly",
        "measures": "People from Ukraine holding active temporary protection status across EU states "
                     "at month end.",
        "caveat": "A stock, not arrivals. It falls when status is withdrawn or people return, so a "
                   "decline does not by itself mean fewer people are leaving Ukraine.",
        "days": 730,
    },
    "ua_protection_by_country": {
        "title": "Host countries",
        "source_key": "eurostat",
        "stale_after_days": 100,
        "category": "ukraine",
        "kind": "country_bar",
        "metric_name": "temporary_protection_beneficiaries",
        "latest_only": True,
        "y_title": "people",
        "source": "Eurostat (migr_asytpsm)",
        "cadence": "Monthly",
        "measures": "Where Ukrainians under temporary protection are hosted, at the latest month. The ten largest hosts are shown.",
        "caveat": "Reflects where people registered, not necessarily where they now live — onward "
                   "movement within the EU is not fully captured.",
        "days": 365,
    },
    "ua_protection_rate": {
        "title": "Ukrainians hosted per 1,000 residents",
        "source_key": "eurostat",
        "stale_after_days": 100,
        "category": "ukraine",
        "kind": "country_bar",
        "metric_name": "temporary_protection_per_1000",
        "latest_only": True,
        "top_n": 15,
        "decimals": 1,
        "y_title": "people per 1,000 residents",
        "source": "Eurostat (migr_asytpspop)",
        "cadence": "Monthly",
        "measures": "Ukrainians under temporary protection for every 1,000 people living in each "
                     "country, at its latest month. It shows the weight on smaller countries that "
                     "the totals hide.",
        "caveat": "Covers the EU, Norway, Switzerland and Liechtenstein. Countries report at different "
                   "speeds, so some bars can be a month behind. It counts where people registered, "
                   "not necessarily where they now live.",
        "days": 365,
    },
    "ua_refugees_europe": {
        "title": "Refugees from Ukraine recorded in Europe",
        "source_key": "unhcr",
        # End-year figures come out each June; end-2026 is due mid-2027.
        "stale_after_days": 560,
        "category": "ukraine",
        "kind": "timeseries",
        "metric_name": "refugees_from_ukraine_europe",
        "country": EU_AGGREGATE,
        "aggregate": False,
        "annual_end": True,
        "zero_baseline": True,
        "y_title": "people",
        "source": "UNHCR Refugee Data Finder",
        "cadence": "Annual, end-year figures published each June",
        "measures": "Refugees from Ukraine recorded by UNHCR across European host countries at the end "
                     "of each year since the full-scale invasion, including non-EU hosts such as the UK, "
                     "Moldova, Norway and Switzerland.",
        "caveat": "A recorded stock, not arrivals, and not a count of who is physically present: people "
                   "who move on or go home can stay on the books for a time, and a few may be counted in "
                   "two countries. Russia is left out because its figure stopped being comparable when "
                   "the authorities stopped sharing data. Annual points only; the EU temporary "
                   "protection panels above are monthly.",
        "days": 1900,
    },
    "ua_refugees_by_host": {
        "title": "Refugees from Ukraine by host country",
        "source_key": "unhcr",
        "stale_after_days": 560,
        "category": "ukraine",
        "kind": "country_bar",
        "metric_name": "refugees_from_ukraine",
        "latest_only": True,
        "top_n": 20,
        "y_title": "people",
        "source": "UNHCR Refugee Data Finder",
        "cadence": "Annual, end-year figures published each June",
        "measures": "Where refugees from Ukraine were recorded at the end of the latest year UNHCR has "
                     "published, across Europe.",
        "caveat": "Shows where people are registered, which can lag where they live now. UNHCR reports "
                   "Serbia and Kosovo together, shown here as Serbia. Russia is omitted because its "
                   "figure is not comparable with the rest.",
        "days": 400,
    },
    "ua_alerts": {
        "title": "Oblasts under air raid alert",
        "source_key": "alerts.in.ua",
        "stale_after_days": 2,
        "category": "ukraine",
        "kind": "timeseries",
        "metric_name": "oblasts_under_alert",
        "aggregate": False,
        "y_title": "oblasts",
        "source": "alerts.in.ua",
        "cadence": "Real time",
        "measures": "How many Ukrainian oblasts had an active air raid alert at the moment of the "
                     "last fetch.",
        "caveat": "A snapshot, not a daily total. Alerts start and end within minutes, so this "
                   "undercounts unless fetched frequently. Requires an API token; blank until set.",
        "days": 90,
    },
    "ua_news": {
        "title": "Strike and shelling coverage",
        "source_key": "gdelt",
        "stale_after_days": 3,
        "category": "ukraine",
        "kind": "timeseries",
        "metric_name": "headline_share",
        "aggregate": False,
        "y_title": "% of English headlines",
        "source": "GDELT (GKG)",
        "cadence": "Every 15 minutes",
        "measures": "Share of English-language news headlines GDELT saw each day that report strikes, "
                     "shelling or drone and missile attacks in Ukraine.",
        "caveat": "Media attention, not events. A spike means coverage rose — which may reflect a "
                   "major attack, or simply a news cycle. Never read this as a count of incidents.",
        "days": 90,
    },

    # --- Conflict ---------------------------------------------------------
    "conflict": {
        "title": "Ceasefire violation coverage",
        "source_key": "gdelt",
        "stale_after_days": 3,
        "category": "conflict",
        "kind": "timeseries",
        "metric_name": "headline_share",
        "aggregate": False,
        "y_title": "% of English headlines",
        "source": "GDELT (GKG)",
        "cadence": "Every 15 minutes",
        "measures": "Share of English-language news headlines GDELT saw each day that report ceasefire "
                     "violations or truce breaches, anywhere.",
        "caveat": "Media attention, not verified violations. The OSCE monitoring mission that once "
                   "counted these directly closed in March 2022; no equivalent live count exists.",
        "days": 90,
    },

    "conflict_talk_vs_breach": {
        "title": "Ceasefire talk versus breach reports",
        "source_key": "gdelt",
        "stale_after_days": 3,
        "category": "conflict",
        "kind": "multiseries",
        "series": {"Any ceasefire or truce headline": "truce_headline_share",
                   "Violation or breach headline": "headline_share"},
        "y_decimals": 3,
        "shared_axis": True,
        "y_title": "% of English headlines",
        "source": "GDELT (GKG)",
        "cadence": "Every 15 minutes",
        "measures": "Two daily shares of English-language headlines: all ceasefire or truce stories, "
                     "and the subset that report a violation or breach.",
        "caveat": "Media attention, not events. When the first line rises alone, the story is "
                   "usually negotiation; when both rise together, coverage is of a truce under "
                   "strain. Neither line counts violations, and the OSCE no longer does either.",
        "days": 90,
    },
    "conflict_truce_countries": {
        "title": "Where ceasefire stories are set",
        "source_key": "gdelt",
        "stale_after_days": 3,
        "category": "conflict",
        "kind": "country_bar",
        "metric_name": "truce_headline_countries",
        "sum_days": 14,
        "y_title": "headlines, last 14 days",
        "source": "GDELT (GKG)",
        "cadence": "Every 15 minutes",
        "measures": "Countries named in English-language ceasefire or truce headlines over the "
                     "last 14 days.",
        "caveat": "A headline counts for every country its story mentions, so a mediator or "
                   "sponsor such as the US or Qatar is counted alongside the countries at war. "
                   "Counts come from a sample of GDELT's 15-minute files and show relative "
                   "attention, not totals.",
        "days": 14,
    },
    "conflict_vs_strikes": {
        "title": "Ceasefire coverage against strike coverage",
        "source_key": "gdelt",
        "stale_after_days": 3,
        "category": "conflict",
        "kind": "multiseries",
        "series": {"Ceasefire violation coverage": "headline_share",
                   "Ukraine strike and shelling coverage": "strike_headline_share"},
        "index_to_mean": True,
        "shared_axis": True,
        "y_title": "index, 90-day average = 100",
        "source": "GDELT (GKG)",
        "cadence": "Every 15 minutes",
        "measures": "The ceasefire-violation share and the Ukraine strike-and-shelling share, each "
                     "scaled so its own 90-day average is 100, so the two can be compared on one axis.",
        "caveat": "Compares shape, not size: the raw shares differ by an order of magnitude. A "
                   "ceasefire line that follows strikes with a lag suggests truce news reacting to "
                   "the fighting; it does not show cause. Both are media attention, not events.",
        "days": 90,
    },

    # --- NATO defence (July 2026 edition; see fetcher/fetch_nato.py) ---------
    "nato_spend": {
        "title": "NATO members' defence spending",
        "source_key": "nato",
        "edition": "July 2026",
        # NATO publishes around each June/July summit; flag if the 2027 edition is not loaded by September.
        "next_edition_due": "2027-09-30",
        "stale_after_days": 1500,
        "category": "defense",
        "kind": "country_bar",
        "metric_name": "nato_defence_pct_gdp",
        "latest_only": True,
        "top_n": 31,
        "decimals": 2,
        "refs": [(2.0, "2% guideline"), (3.5, "3.5% core target")],
        "y_title": "% of GDP, 2026 estimate",
        "source": "NATO, Defence Investment of NATO Countries (July 2026)",
        "cadence": "Annual",
        "measures": "Each ally's core defence spending as a share of GDP in 2026, on NATO's own definition. "
                     "Dotted lines mark the long-standing 2% guideline and the 3.5% core-defence "
                     "share of the 5% by 2035 commitment made in 2025.",
        "caveat": "2025 and 2026 are NATO's estimates from July 2026, and the next edition will "
                   "revise them. This is core defence spending only: the extra 1.5% of GDP for "
                   "defence- and security-related investment in the 5% pledge is not included. The "
                   "3.5% target is a 2035 goal, not a current threshold. NATO definitions differ from "
                   "Eurostat's, so these will not match the EU series.",
        "days": 4500,
    },
    "nato_trend": {
        "title": "Defence spending since 2014",
        "source_key": "nato",
        "edition": "July 2026",
        # NATO publishes around each June/July summit; flag if the 2027 edition is not loaded by September.
        "next_edition_due": "2027-09-30",
        "stale_after_days": 1500,
        "category": "defense",
        "kind": "multiseries",
        "series": {"NATO Europe and Canada": "nato_defence_pct_gdp|NATOEC",
                   "United States": "nato_defence_pct_gdp|US",
                   "Germany": "nato_defence_pct_gdp|DE",
                   "Poland": "nato_defence_pct_gdp|PL"},
        "shared_axis": True,
        "y_decimals": 2,
        "refs": [(2.0, "2% guideline")],
        "y_title": "% of GDP",
        "source": "NATO, Defence Investment of NATO Countries (July 2026)",
        "cadence": "Annual",
        "measures": "Core defence spending as a share of GDP, 2014 to 2026, for the European and Canadian "
                     "allies together, the United States, Germany and Poland.",
        "caveat": "2025 and 2026 are estimates. Aggregates include members from the year they "
                   "joined (Finland 2023, Sweden 2024). A share of GDP can rise because spending "
                   "grew or because the economy shrank.",
        "days": 4500,
    },
    "nato_equipment": {
        "title": "Equipment share of defence spending",
        "source_key": "nato",
        "edition": "July 2026",
        # NATO publishes around each June/July summit; flag if the 2027 edition is not loaded by September.
        "next_edition_due": "2027-09-30",
        "stale_after_days": 1500,
        "category": "defense",
        "kind": "country_bar",
        "metric_name": "nato_equipment_pct",
        "latest_only": True,
        "top_n": 31,
        "decimals": 1,
        "refs": [(20.0, "20% guideline")],
        "y_title": "% of defence spending, 2026 estimate",
        "source": "NATO, Defence Investment of NATO Countries (July 2026)",
        "cadence": "Annual",
        "measures": "The share of each ally's defence budget spent on major equipment and the "
                     "research and development tied to it. NATO's guideline is at least 20%.",
        "caveat": "Single-year shares swing with large purchases, so one high year does not show a "
                   "lasting shift. Estimates for 2026, from NATO's July 2026 report.",
        "days": 4500,
    },
    "nato_per_capita": {
        "title": "Defence spending per person",
        "source_key": "nato",
        "edition": "July 2026",
        # NATO publishes around each June/July summit; flag if the 2027 edition is not loaded by September.
        "next_edition_due": "2027-09-30",
        "stale_after_days": 1500,
        "category": "defense",
        "kind": "country_bar",
        "metric_name": "nato_defence_per_capita_usd",
        "latest_only": True,
        "top_n": 31,
        "decimals": 0,
        "y_title": "US dollars per person, 2021 prices",
        "source": "NATO, Defence Investment of NATO Countries (July 2026)",
        "cadence": "Annual",
        "measures": "Core defence spending divided by population, in constant 2021 US dollars, for 2026.",
        "caveat": "Constant dollars at 2021 prices and exchange rates, so the figures are lower "
                   "than today's money and compare countries fairly rather than showing current budgets. "
                   "2026 values are estimates.",
        "days": 4500,
    },
    "nato_movers": {
        "title": "Biggest increases since 2014",
        "source_key": "nato",
        "edition": "July 2026",
        # NATO publishes around each June/July summit; flag if the 2027 edition is not loaded by September.
        "next_edition_due": "2027-09-30",
        "stale_after_days": 1500,
        "category": "defense",
        "kind": "country_bar",
        "metric_name": "nato_defence_pct_gdp_change_since_2014",
        "latest_only": True,
        "top_n": 10,
        "decimals": 2,
        "y_title": "percentage points of GDP, 2014 to 2026",
        "source": "NATO, Defence Investment of NATO Countries (July 2026)",
        "cadence": "Annual",
        "measures": "How many percentage points of GDP each ally's defence spending rose between "
                     "2014 and 2026.",
        "caveat": "A change in share, not in money. Countries that started from a low base show "
                   "large jumps for modest budgets, and the 2026 end point is an estimate.",
        "days": 4500,
    },
    # --- EU stance (CHES 2024) and its link to defence spending -------------
    "eu_stance_vote": {
        "title": "Vote share by party stance on the EU",
        "source_key": "ches",
        "stale_after_days": 2000,
        "category": "elections",
        "kind": "stacked_progress",
        "series": {"In favour": "ches_pro_eu_vote_pct",
                   "Mixed": "ches_mixed_eu_vote_pct",
                   "Opposed": "ches_opposed_eu_vote_pct",
                   "Not rated / other": "ches_other_vote_pct"},
        "band_colors": ["accent", "mid", "marker", "void"],
        "rank_first_only": True,
        "total": 100,
        "y_title": None,
        "source": "Chapel Hill Expert Survey 2024 (Rovny et al.), vote shares from ParlGov and the survey team",
        "cadence": "Each survey wave, about every five years",
        "measures": "How each country's vote at its last national election before the October 2024 "
                     "survey split between parties that country experts rate in favour of the EU "
                     "(5 or more on a 7-point scale), mixed (above 3 and below 5) and opposed (3 or "
                     "less). Parties not rated, independents and small parties make up the rest.",
        "caveat": "The expert ratings are the survey's, not this site's, and a party's position can "
                   "differ from its government's. Each bar is the last election before the survey, "
                   "and the year is in the hover text. Countries that have voted since include "
                   "Ireland and Romania (late 2024), Germany, Portugal, Czechia and the Netherlands "
                   "(2025), and Slovenia, Denmark, Hungary, Bulgaria, Cyprus, Malta, Sweden, Latvia "
                   "and Spain (2026), so their bars show the parliament before those votes. The "
                   "results list above has the 2026 outcomes.",
        "days": 4000,
    },
    "eu_stance_vs_defence": {
        "title": "Pro-EU vote and military spending",
        "source_key": "ches",
        "stale_after_days": 2000,
        "category": "elections",
        "kind": "scatter_xy",
        "x_metric": ("elections", "ches_pro_eu_vote_pct"),
        "y_metric": ("defense", "sipri_milex_pct_gdp"),
        "x_title": "Vote for parties in favour of the EU",
        "y_title": "Military spending, % of GDP",
        "y_refs": [(2.0, "2% guideline")],
        "source": "Chapel Hill Expert Survey 2024; SIPRI Military Expenditure Database via Our World in Data (2025)",
        "cadence": "Each survey wave; spending annual",
        "measures": "Each dot is a country: the share of its last pre-2024 national vote that went to "
                     "parties rated in favour of the EU, against its military spending as a share of "
                     "GDP in 2025.",
        "caveat": "An association across about thirty countries, not a cause: spending also "
                   "tracks proximity to Russia and wealth. The two measures come from different "
                   "years, and the vote shares predate elections after late 2024.",
        "days": 4000,
    },

    # --- SIPRI military expenditure, via OWID (see fetcher/fetch_sipri.py) --
    "sipri_spend": {
        "title": "Military spending, latest year (SIPRI)",
        "source_key": "sipri",
        "stale_after_days": 800,
        "category": "defense",
        "kind": "country_bar",
        "metric_name": "sipri_milex_pct_gdp",
        "latest_only": True,
        "top_n": 25,
        "decimals": 2,
        "refs": [(2.0, "2% guideline"), (3.5, "3.5% core target")],
        "y_title": "% of GDP, 2025",
        "source": "SIPRI Military Expenditure Database, via Our World in Data",
        "cadence": "Annual",
        "measures": "Military spending as a share of GDP in 2025 for European countries, the United "
                     "States, Canada and Russia, on SIPRI's definition. Ukraine, at about 40% of GDP, "
                     "is left out so the scale stays readable.",
        "caveat": "SIPRI counts more than NATO does, such as paramilitary forces, and uses its own "
                   "GDP figures, so allies' shares will differ from the NATO charts above. "
                   "Russia's figure is SIPRI's estimate.",
        "days": 4500,
    },
    "sipri_gap": {
        "title": "Distance to the 3.5% target",
        "source_key": "sipri",
        "stale_after_days": 800,
        "category": "defense",
        "kind": "country_bar",
        "metric_name": "sipri_gap_to_35_pp",
        "latest_only": True,
        "top_n": 20,
        "decimals": 1,
        "y_title": "points of GDP below 3.5%, 2025",
        "source": "SIPRI Military Expenditure Database, via Our World in Data",
        "cadence": "Annual",
        "measures": "How many percentage points of GDP each NATO member would have to add to reach "
                     "the 3.5% core-defence target agreed in 2025, from SIPRI's 2025 spending. "
                     "The twenty biggest gaps are shown; members already at 3.5% have none.",
        "caveat": "The target is for 2035, and NATO counts spending on its own definition, not "
                   "SIPRI's, so a member can sit nearer or further than shown. A gap in points of "
                   "GDP is not a gap in money: the same points are a far larger sum for a big "
                   "economy than for a small one.",
        "days": 4500,
    },
    "sipri_trend": {
        "title": "Military spending since 2000 (SIPRI)",
        "source_key": "sipri",
        "stale_after_days": 800,
        "category": "defense",
        "kind": "multiseries",
        "series": {"Russia": "sipri_milex_pct_gdp|RU",
                   "United States": "sipri_milex_pct_gdp|US",
                   "Poland": "sipri_milex_pct_gdp|PL",
                   "United Kingdom": "sipri_milex_pct_gdp|GB",
                   "France": "sipri_milex_pct_gdp|FR",
                   "Germany": "sipri_milex_pct_gdp|DE"},
        "shared_axis": True,
        "y_decimals": 1,
        "y_title": "% of GDP",
        "source": "SIPRI Military Expenditure Database, via Our World in Data",
        "cadence": "Annual",
        "measures": "Military spending as a share of GDP since 2000 for Russia, the United States, "
                     "Poland, the United Kingdom, France and Germany.",
        "caveat": "A share of GDP can rise because spending grew or because the economy shrank. "
                   "SIPRI revises earlier years when new data arrives.",
        "days": 9500,
    },


    # --- Migration --------------------------------------------------------
    "migration": {
        "title": "Asylum applications",
        "source_key": "eurostat",
        "stale_after_days": 100,
        "category": "migration",
        "kind": "timeseries",
        "metric_name": "asylum_applications",
        # Pinned to Eurostat's own EU27 total. The response also carries every
        # member state, so summing all rows would count each person twice.
        "country": "EU27_2020",
        "aggregate": False,
        "y_title": "applications",
        "source": "Eurostat (migr_asyappctzm)",
        "cadence": "Monthly",
        "measures": "First-time and repeat asylum applications lodged across the EU, all "
                     "citizenships.",
        "caveat": "Applications, not arrivals or approvals. Ukrainians mostly use temporary "
                   "protection instead, so they barely appear here.",
        "days": 730,
    },
    "migration_by_country": {
        "title": "Applications by state",
        "source_key": "eurostat",
        "stale_after_days": 100,
        "category": "migration",
        "kind": "country_bar",
        "metric_name": "asylum_applications",
        "y_title": "applications",
        "source": "Eurostat (migr_asyappctzm)",
        "cadence": "Monthly",
        "measures": "Which European states (EU plus EFTA) received the most asylum applications "
                     "over the period. The top ten are shown.",
        "caveat": "Where applications were lodged, which is shaped by route and border geography "
                   "as much as by destination preference.",
        "days": 365,
    },
    "border_refusals": {
        "title": "Entry refusals at the external border",
        "source_key": "eurostat",
        "stale_after_days": 950,  # annual: year Y lands mid-Y+1, Y+1 mid-Y+2
        "category": "migration",
        "kind": "timeseries",
        "metric_name": "border_entry_refusals",
        # Pinned to Eurostat's own EU27 total. The response also carries every
        # member state, so summing all rows would count each person twice.
        "country": "EU27_2020",
        "aggregate": False,
        "y_title": "refusals",
        "source": "Eurostat (migr_eirfs)",
        "cadence": "Annual",
        "measures": "Non-EU nationals refused entry at the EU's external border.",
        "caveat": "Counts refusal decisions, not people — one person refused repeatedly is counted "
                   "each time.",
        "days": 2190,
    },

    # --- Cyber ------------------------------------------------------------
    "cyber": {
        "title": "Cyberattack coverage",
        "source_key": "gdelt",
        "stale_after_days": 3,
        "category": "cyber",
        "kind": "timeseries",
        "metric_name": "headline_share",
        "aggregate": False,
        "y_title": "% of English headlines",
        "source": "GDELT (GKG)",
        "cadence": "Every 15 minutes",
        "measures": "Share of English-language news headlines GDELT saw each day about cyberattacks or "
                     "ransomware, in stories GDELT places in Europe.",
        "caveat": "Media attention, not incidents. Most breaches are never reported publicly, and "
                   "large victims generate far more coverage than small ones.",
        "days": 90,
    },

    "cyber_retail": {
        "title": "Supermarket and retail hack coverage",
        "source_key": "gdelt",
        "stale_after_days": 3,
        "category": "cyber",
        "kind": "timeseries",
        "metric_name": "retail_headline_share",
        "aggregate": False,
        "y_title": "% of English headlines",
        "source": "GDELT (GKG)",
        "cadence": "Every 15 minutes",
        "measures": 'Share of English-language news headlines GDELT saw each day that link a hack or cyberattack to supermarkets, grocers, refrigeration or named European grocery chains.',
        "caveat": 'Media attention, not damage. It rises on the day an attack is reported, and shows nothing about how many stores or how much food was affected. The counts of stores in the chart beside it come from press reports, not from this series.',
        "days": 30,
    },
    "cyber_infra": {
        "title": "Infrastructure attack coverage",
        "source_key": "gdelt",
        "stale_after_days": 3,
        "category": "cyber",
        "kind": "timeseries",
        "metric_name": "infra_headline_share",
        "aggregate": False,
        "y_title": "% of English headlines",
        "source": "GDELT (GKG)",
        "cadence": "Every 15 minutes",
        "measures": 'Share of English-language news headlines GDELT saw each day that link a hack or cyberattack to energy, water, hospitals, transport, telecoms or pipelines, in stories GDELT places in Europe.',
        "caveat": "Media attention, not incidents. The keyword match is broad, so a headline about a cyberattack on a hospital group and one about an energy company's customer data both count.",
        "days": 30,
    },
    "cyber_ransomware": {
        "title": "Ransomware coverage",
        "source_key": "gdelt",
        "stale_after_days": 3,
        "category": "cyber",
        "kind": "timeseries",
        "metric_name": "ransomware_headline_share",
        "aggregate": False,
        "y_title": "% of English headlines",
        "source": "GDELT (GKG)",
        "cadence": "Every 15 minutes",
        "measures": 'Share of English-language news headlines GDELT saw each day that mention ransomware, in stories GDELT places in Europe.',
        "caveat": 'Media attention, not incidents. A single large victim can dominate a week. Most ransomware cases are never made public.',
        "days": 30,
    },

    # --- Defense ----------------------------------------------------------
    "defense_spend": {
        # Eurostat stores one row per country; without this the panel drew
        # every member state overlaid as a single series.
        "country": "EU27_2020",
        "title": "Defence expenditure",
        "source_key": "eurostat",
        "stale_after_days": 950,  # annual: year Y lands mid-Y+1, Y+1 mid-Y+2
        "category": "defense",
        "kind": "timeseries",
        "metric_name": "defence_expenditure_pct_gdp",
        "aggregate": False,
        "y_title": "% of GDP",
        "source": "Eurostat (gov_10a_exp, COFOG GF02)",
        "cadence": "Annual",
        "measures": "General government spending on defence as a share of GDP.",
        "caveat": "Annual and lagging — typically a year or more behind. Uses the COFOG definition, "
                   "which differs from NATO's, so figures will not match NATO published numbers. "
                   "Shows the EU27 aggregate; if Eurostat stops publishing that geo code this panel "
                   "goes empty rather than silently averaging countries.",
        "days": 3650,
    },
    "defense_news": {
        "title": "Defence spending coverage",
        "source_key": "gdelt",
        "stale_after_days": 3,
        "category": "defense",
        "kind": "timeseries",
        "metric_name": "headline_share",
        "aggregate": False,
        "y_title": "% of English headlines",
        "source": "GDELT (GKG)",
        "cadence": "Every 15 minutes",
        "measures": "Share of English-language news headlines GDELT saw each day about European or NATO "
                     "defence spending.",
        "caveat": "Media attention, not budget movement. Leads the official figures above by a year "
                   "or more, which is the point of showing both.",
        "days": 90,
    },
    "defense_plant_blasts": {
        "title": "Arms and explosives plant blast coverage",
        "source_key": "gdelt",
        "stale_after_days": 3,
        "category": "defense",
        "kind": "timeseries",
        "metric_name": "plant_blast_headline_share",
        "aggregate": False,
        "y_title": "% of English headlines",
        "source": "GDELT (GKG)",
        "cadence": "Every 15 minutes",
        "measures": "Share of English-language news headlines GDELT saw each day that report an "
                     "explosion at a factory, munitions plant or depot, in stories GDELT places in Europe.",
        "caveat": "Media attention, not incidents. The match is broad, so a blast at a chemical or "
                   "other factory in Europe also counts. The casualty figures beside it come from "
                   "Serbian authorities, not from this series.",
        "days": 30,
    },
}

# Sources whose data must not be shown or handed out for now. Their panels are
# set aside, not deleted, and /api/metrics leaves their rows out.
#   energy-charts: since a check on 2026-12-26, SMARD (the Bundesnetzagentur),
#   where the prices come from, asks that wholesale prices not be used until it
#   has settled their licensing in its HEDWIG proceedings. To bring them back:
#   read https://www.smard.de/en/datennutzung first, then empty this set, turn
#   the fetcher on in run_all.py and restore the panels in web/index.html.
WITHDRAWN_SOURCES = {"energy-charts"}
WITHDRAWN_PANELS = {k: PANELS.pop(k) for k, v in list(PANELS.items())
                    if v.get("source_key") in WITHDRAWN_SOURCES}

# Headline figures for the ticker strip and stat row.
STATS = [
    {"key": "ua_casualties_total", "label": "Civilians killed + injured, latest month",
     "category": "ukraine", "metrics": ["civilians_killed", "civilians_injured"],
     "mode": "latest_period_sum", "source": "HRMMU"},
    {"key": "ua_protection", "label": "Under temporary protection in the EU",
     "category": "ukraine", "metrics": ["temporary_protection_beneficiaries"],
     "mode": "latest_period_sum", "source": "Eurostat", "country": "EU27_2020"},
    {"key": "ua_alerts_now", "label": "Oblasts under air raid alert",
     "category": "ukraine", "metrics": ["oblasts_under_alert"],
     "mode": "latest_period_sum", "source": "alerts.in.ua"},
    {"key": "gas_fill", "label": "EU gas storage, % full",
     "category": "energy", "metrics": ["gas_storage_full_pct"],
     "mode": "latest_period_sum", "source": "GIE AGSI+",
     "country": "eu"},
    {"key": "ua_chapters", "label": "Ukraine chapters opened, of 33",
     "category": "accession", "metrics": ["chapters_opened_total"],
     "mode": "latest_period_sum", "source": "Council of the EU", "country": "UA"},
    {"key": "asylum", "label": "Asylum applications, latest month",
     "category": "migration", "metrics": ["asylum_applications"],
     "mode": "latest_period_sum", "source": "Eurostat", "country": "EU27_2020"},
]


@app.get("/api/health")
def health():
    return {"status": "ok"}


def _fetch_metric(cur, category, metric_name, since, country=None):
    """country: None = every row; EU_AGGREGATE = the country IS NULL row;
    otherwise that specific country code.

    The filter is not optional decoration. Several sources store a Europe-wide
    aggregate and the individual member states under the SAME metric name, so
    an unfiltered select returns both — which plots twenty countries on top of
    the aggregate and produces a vertical smear wherever their dates coincide.
    """
    clause, params = "", [category, metric_name, since]
    if country is EU_AGGREGATE:
        clause = " AND (country IS NULL OR country = 'eu')"
    elif country is not None:
        clause = " AND country = %s"
        params.append(country)

    cur.execute(
        f"""
        SELECT country, period_start, value, unit
        FROM metrics
        WHERE category = %s AND metric_name = %s AND period_start >= %s{clause}
        ORDER BY period_start ASC
        """,  # nosec B608 - only fixed clauses are inserted; values are bound parameters
        tuple(params),
    )
    rows = cur.fetchall()
    for r in rows:
        r["period_start"] = r["period_start"].isoformat()
    return rows



# ---------------------------------------------------------------------------
# Freshness.
#
# Two separate questions, deliberately kept apart because they have different
# causes and different fixes:
#
#   fetcher_status  — did the job that feeds this panel last run successfully?
#                     'error' means something is broken on our side: a moved
#                     API, an expired key, no network.
#   data_age_days   — how old is the newest data point? A source can publish
#                     on an annual cadence and be perfectly healthy while its
#                     newest figure is 11 months old, which is why the
#                     threshold is per-panel (`stale_after_days`) rather than
#                     one global number.
#
# A panel is flagged when EITHER the fetcher is failing or the data has gone
# past its own window. Thresholds are set generously: crying wolf on an annual
# series would train the reader to ignore the indicator entirely.
# ---------------------------------------------------------------------------

# Request errors quote the address that failed, and some sources take their key
# in the address. The fetcher removes it before saving; this
# also covers rows saved before it did.
_SECRET_IN_URL = re.compile(r"((?:token|key|api_?key|secret|password|email)=)[^&\s'\")]+", re.I)


def _redact(text):
    """Error text with any key or token taken out."""
    return _SECRET_IN_URL.sub(r"\1[removed]", text) if text else text


def _source_health(cur) -> dict:
    """Latest outcome per source, plus when it last actually succeeded."""
    cur.execute(
        """
        SELECT DISTINCT ON (source) source, status, error, finished_at
        FROM fetch_log
        ORDER BY source, finished_at DESC
        """
    )
    latest = {r["source"]: r for r in cur.fetchall()}

    cur.execute(
        """
        SELECT source, max(finished_at) AS last_ok
        FROM fetch_log WHERE status = 'ok' GROUP BY source
        """
    )
    last_ok = {r["source"]: r["last_ok"] for r in cur.fetchall()}

    out = {}
    for src, row in latest.items():
        if src in WITHDRAWN_SOURCES:
            continue
        out[src] = {
            "status": row["status"],
            "error": _redact(row["error"]),
            "last_attempt": row["finished_at"].isoformat() if row["finished_at"] else None,
            "last_success": last_ok[src].isoformat() if last_ok.get(src) else None,
        }
    return out


def _credit(spec, last_success) -> Optional[str]:
    """The source line. ENTSOG's terms (LAG0689-26, article 5.2) ask for the
    extraction date and address in this form."""
    source = spec.get("source")
    if spec.get("source_key") != "entsog" or not last_success:
        return source
    rest = (source or "").partition(";")[2]
    day = datetime.fromisoformat(last_success).strftime("%d-%m-%Y")
    return f"ENTSOG TP [{day}] https://transparency.entsog.eu/" + (f";{rest}" if rest else "")


def _panel_freshness(cur, spec, health=None) -> dict:
    """Freshness verdict for one panel: fetcher state + newest data point."""
    source_key = spec.get("source_key")
    if health is None:
        health = _source_health(cur)
    h = health.get(source_key, {}) if source_key else {}

    metric_names = ([v.partition("|")[0] for v in spec["series"].values()]
                    if spec["kind"] in ("multiseries", "stacked_progress")
                    else [spec["x_metric"][1]] if spec["kind"] == "scatter_xy"
                    else [spec["metric_name"]])
    cur.execute(
        """
        SELECT max(period_start) AS newest
        FROM metrics WHERE category = %s AND metric_name = ANY(%s)
        """,
        (spec["category"], metric_names),
    )
    row = cur.fetchone()
    newest = row["newest"] if row else None
    age_days = (date.today() - newest).days if newest else None

    window = spec.get("stale_after_days")
    data_stale = bool(window and age_days is not None and age_days > window)
    # Annual publications: the newest data point can stay "young enough" long
    # after a newer edition has come out (NATO's June report revises every
    # year). A spec can name the edition it holds and when the next one was
    # due; past that date the panel is stale whatever its data age says.
    due = spec.get("next_edition_due")
    edition_overdue = bool(due and date.today() > date.fromisoformat(due))
    no_data = newest is None
    fetcher_broken = h.get("status") == "error"
    not_configured = h.get("status") == "skipped"

    if fetcher_broken:
        state, note = "error", "This source is failing to update."
    elif not_configured:
        state, note = "inactive", "This source is not configured yet."
    elif no_data:
        state, note = "empty", "No data collected yet."
    elif edition_overdue:
        state, note = "stale", (f"Shows the {spec.get('edition', 'earlier')} edition; "
                                "a newer one has been published and is not loaded yet.")
    elif data_stale:
        state, note = "stale", f"No new data in {age_days} days."
    else:
        state, note = "ok", None

    return {
        "state": state,
        "note": note,
        "newest_period": newest.isoformat() if newest else None,
        "data_age_days": age_days,
        "fetcher_status": h.get("status"),
        "last_success": h.get("last_success"),
    }


@app.get("/api/health/sources")
def source_health():
    """Per-source fetcher state, for an ops view or an uptime check."""
    with get_conn() as conn, conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
        health = _source_health(cur)
    degraded = [k for k, v in health.items() if v["status"] == "error"]
    return {"sources": health,
            "degraded": degraded,
            "status": "degraded" if degraded else "ok"}


# Plain-language names for the fetcher keys in fetch_log, for the data-health
# strip. Anything not listed falls back to its key.
SOURCE_LABELS = {
    "gdelt": "GDELT news coverage",
    "eurostat": "Eurostat",
    "hrmmu": "UN HRMMU casualty reports",
    "unhcr": "UNHCR refugee statistics",
    "bruegel-lng": "Bruegel LNG imports",
    "nato": "NATO defence expenditure",
    "sipri": "SIPRI military expenditure",
    "elections": "Election calendar",
    "ches": "Chapel Hill Expert Survey",
    "entsog": "ENTSOG gas flows",
    "energy-charts": "Energy-Charts power prices",
    "council-eu": "Council of the EU (accession)",
    "alerts.in.ua": "Air raid alerts (alerts.in.ua)",
    "gie-agsi": "GIE AGSI+ gas storage",
}
# The fetcher loops every 30 minutes by default. A source with no run at all in
# this long means the loop itself has stopped, not that a source has nothing new.
IDLE_AFTER_HOURS = 6
# Sources that run_all.py asks less often (MIN_GAP_HOURS there) get longer.
IDLE_AFTER_HOURS_BY_SOURCE = {"entsog": 14}
_STATE_RANK = {"error": 5, "stale": 4, "idle": 3, "empty": 2, "inactive": 1, "ok": 0}


@app.get("/api/health/summary")
def health_summary():
    """Site-wide data health, built from fetch_log and the same per-panel
    freshness verdicts that put a 'stale' badge on a chart, so the strip and
    the badges cannot disagree. A source counts as stale when its fetcher is
    failing, has not run for IDLE_AFTER_HOURS, or one of its panels has data
    older than that panel's own window. A source that is simply not set up
    (no API key) is reported separately and is not counted as stale."""
    now = datetime.now(timezone.utc)
    with get_conn() as conn, conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
        health = _source_health(cur)
        panels_by_source = {}
        for key, spec in PANELS.items():
            sk = spec.get("source_key")
            if sk:
                panels_by_source.setdefault(sk, []).append(
                    (spec["title"], _panel_freshness(cur, spec, health)))

    sources = []
    # Only sources that feed a panel. fetch_log keeps rows for fetchers that
    # have since been retired (eurostat-gas, say), and those would sit at "no
    # recent fetch" forever and count as stale for no reader-visible reason.
    for sk in sorted(panels_by_source):
        h = health.get(sk, {})
        plist = panels_by_source.get(sk, [])
        state = "ok"
        for _, f in plist:
            if _STATE_RANK[f["state"]] > _STATE_RANK[state]:
                state = f["state"]
        last_attempt = h.get("last_attempt")
        if state in ("ok", "empty") and last_attempt:
            age_h = (now - datetime.fromisoformat(last_attempt)).total_seconds() / 3600
            if age_h > IDLE_AFTER_HOURS_BY_SOURCE.get(sk, IDLE_AFTER_HOURS):
                state = "idle"
        if not h:
            state = "inactive"
        notes = {"error": "Failing to update.",
                 "stale": "Some data is older than expected for its schedule.",
                 "idle": "No fetch has run recently.",
                 "empty": "No data collected yet.",
                 "inactive": "Not configured, so it is not being fetched.",
                 "ok": None}
        newest = [f["newest_period"] for _, f in plist if f.get("newest_period")]
        sources.append({
            "key": sk, "label": SOURCE_LABELS.get(sk, sk), "state": state, "note": notes[state],
            "last_success": h.get("last_success"), "last_attempt": last_attempt,
            "newest_data": max(newest) if newest else None,
            "panels": [t for t, _ in plist],
            "affected_panels": [t for t, f in plist if f["state"] in ("stale", "error", "empty")],
        })
    sources.sort(key=lambda r: (-_STATE_RANK[r["state"]], r["label"]))
    successes = [r["last_success"] for r in sources if r["last_success"]]
    stale = [r for r in sources if r["state"] in ("error", "stale", "idle")]
    return {
        "generated_at": now.isoformat(timespec="seconds"),
        "last_refresh": max(successes) if successes else None,
        "stale_count": len(stale),
        "inactive_count": sum(1 for r in sources if r["state"] == "inactive"),
        "source_count": len(sources),
        "status": "stale" if stale else "ok",
        "sources": sources,
    }


@app.get("/api/panels")
def panels():
    """The panel catalogue, without figures — lets the frontend lay out the
    page (titles, sources, caveats) before any chart has loaded."""
    return {k: {kk: vv for kk, vv in v.items()
                 if kk in ("title", "category", "source", "cadence", "measures", "caveat")}
            for k, v in PANELS.items()}


GAS_POINTS = [
    ("kipoi", "GR", "Kipoi · GR–TR", "TANAP gas onto TAP"),
    ("strandzha", "BG", "Strandzha · TR–BG", "TurkStream into Bulgaria"),
    ("melendugno", "IT", "Melendugno · IT", "TAP into Italy"),
]


def _gas_readings(cur, since):
    """Latest flow, its 30-day series and the latest published capacity for each
    border point. Capacity is published sparsely, so it is the newest value on
    or before the flow day, with its own date, rather than a daily series."""
    out = []
    cap_since = date.today() - timedelta(days=400)
    for key, country, label, route in GAS_POINTS:
        flow = _fetch_metric(cur, "energy", f"entsog_flow_gwh_{key}", since, country)
        cap = _fetch_metric(cur, "energy", f"entsog_cap_gwh_{key}", cap_since, country)
        last = flow[-1] if flow else None
        cap_row = None
        if last:
            ok = [c for c in cap if str(c["period_start"]) <= str(last["period_start"])]
            cap_row = ok[-1] if ok else (cap[-1] if cap else None)
        out.append({
            "key": key, "label": label, "route": route,
            "flow": float(last["value"]) if last else None,
            "date": str(last["period_start"])[:10] if last else None,
            "cap": float(cap_row["value"]) if cap_row else None,
            "cap_date": str(cap_row["period_start"])[:10] if cap_row else None,
            "series": [round(float(r["value"]), 1) for r in flow[-30:]],
        })
    return out



# Facts about each tab's panels that readers need at a glance, kept next to the
# panel specs rather than in the page. "minimum" = a verified lower bound;
# "estimate" = a figure the source itself calls an estimate or projection;
# "media" = news coverage rather than events (every GDELT panel is automatic).
PANEL_TAGS = {
    "ua_casualties": ["minimum"],
    "nato_spend": ["estimate"],
    "nato_per_capita": ["estimate"],
    "nato_trend": ["estimate"],
    "nato_equipment": ["estimate"],
    "nato_movers": ["estimate"],
    "sipri_spend": ["estimate"],
}


def _panel_tags(key, spec) -> list:
    tags = list(PANEL_TAGS.get(key, []))
    if spec.get("source_key") == "gdelt" and "media" not in tags:
        tags.append("media")
    return tags


def _scatter_points(cur, spec, since):
    names = {**WORLD_NAMES, **EU_NAMES, **ACCESSION_NAMES}
    def _latest(cat_metric):
        cat, metric = cat_metric
        out = {}
        for r in _fetch_metric(cur, cat, metric, since, None):
            c = r["country"]
            if c and len(c) == 2 and (c not in out or r["period_start"] >= out[c]["period_start"]):
                out[c] = r
        return out
    xs, ys = _latest(spec["x_metric"]), _latest(spec["y_metric"])
    return [{"code": c, "label": names.get(c, c), "x": float(xs[c]["value"]),
             "y": float(ys[c]["value"]),
             "note": f"Election {str(xs[c]['period_start'])[:4]} · spending {str(ys[c]['period_start'])[:4]}"}
            for c in sorted(set(xs) & set(ys))]


@app.get("/api/chart/{panel}")
def chart(panel: str, days: Optional[int] = None, theme: str = "dark", compact: bool = False):
    """Figures are rendered server-side, so the browser can't restyle them with
    CSS — the theme has to be chosen here. The frontend re-requests its panels
    when the user flips the toggle."""
    spec = PANELS.get(panel)
    if spec is None:
        raise HTTPException(status_code=404, detail=f"Unknown panel: {panel}")
    if theme not in charts.THEMES:
        theme = "dark"

    category = spec["category"]
    since = date.today() - timedelta(days=days or spec.get("days", 90))

    with get_conn() as conn, conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
        readings = None
        if spec["kind"] == "gasmap":
            readings = _gas_readings(cur, since)
            fig = charts.gasmap_figure(readings, category=category, theme=theme, compact=compact)
        elif spec["kind"] == "scatter_xy":
            points = _scatter_points(cur, spec, since)
            fig = charts.scatter_figure(points, category=category, x_title=spec["x_title"],
                                         y_title=spec["y_title"], theme=theme,
                                         y_refs=spec.get("y_refs"))
        elif spec["kind"] in ("multiseries", "stacked_progress"):
            series_map = {}
            for label, m in spec["series"].items():
                # "metric|COUNTRY" pins a series to one country; otherwise the
                # panel-wide country filter (if any) applies.
                metric, _, only = m.partition("|")
                series_map[label] = _fetch_metric(cur, category, metric, since,
                                                   only or spec.get("country"))
            if spec.get("index_to_mean"):
                for label, rows in series_map.items():
                    vals = [float(r["value"]) for r in rows]
                    mean = sum(vals) / len(vals) if vals else 0
                    series_map[label] = ([{**r, "value": float(r["value"]) / mean * 100}
                                           for r in rows] if mean else [])
            if spec["kind"] == "stacked_progress":
                fig = charts.stacked_progress_figure(
                    series_map, category=category,
                    labels_by_country=({**WORLD_NAMES, **EU_NAMES, **ACCESSION_NAMES}
                                       if spec.get("band_colors") else ACCESSION_NAMES),
                    total=spec.get("total"), y_title=spec.get("y_title"), theme=theme,
                    rank_first_only=spec.get("rank_first_only", False),
                    band_colors=spec.get("band_colors"))
            else:
                fig = charts.multiseries_figure(series_map, category=category,
                                                 y_title=spec.get("y_title"),
                                                 auto_secondary=not spec.get("shared_axis"),
                                                 y_decimals=spec.get("y_decimals", 0),
                                                 refs=spec.get("refs"),
                                                 theme=theme)
        else:
            rows = _fetch_metric(cur, category, spec["metric_name"], since,
                                  spec.get("country"))
            if spec.get("sum_days"):
                # Per-day counts summed over the window; handed on as one
                # "latest" value per country.
                tot, newest = {}, None
                for r in rows:
                    tot[r["country"]] = tot.get(r["country"], 0) + float(r["value"])
                    newest = max(newest or r["period_start"], r["period_start"])
                rows = [{"country": c, "period_start": newest, "value": v,
                         "unit": "articles"} for c, v in tot.items()]
                spec = {**spec, "latest_only": True}
            if spec["kind"] == "country_bar":
                fig = charts.country_bar_figure(
                    rows, category=category, y_title=spec.get("y_title"),
                    latest_only=spec.get("latest_only", False), theme=theme,
                    top_n=spec.get("top_n", 10), refs=spec.get("refs"),
                    decimals=spec.get("decimals", 0),
                    labels_by_country={**WORLD_NAMES, **EU_NAMES, **ACCESSION_NAMES, "eu": "EU"})
            else:
                fig = charts.timeseries_figure(rows, category=category,
                                                y_title=spec.get("y_title"),
                                                aggregate=spec.get("aggregate", False),
                                                zero_baseline=spec.get("zero_baseline", True),
                                                annual_end=spec.get("annual_end", False),
                                                theme=theme)

    payload = json.loads(fig.to_json())
    payload["context"] = {k: spec.get(k) for k in
                           ("title", "category", "source", "cadence", "measures", "caveat")}
    payload["context"]["tags"] = _panel_tags(panel, spec)
    payload["context"]["downloadable"] = True
    # Category charts need room per row; see category_height in charts.py.
    if readings is not None:
        payload["context"]["readings"] = readings
    min_h = getattr(fig, "_edp_min_height", None)
    if min_h:
        payload["context"]["min_height"] = int(min_h)
    views = getattr(fig, "_edp_views", None)
    if views:
        payload["context"]["views"] = views   # map presets the page turns into buttons
    with get_conn() as conn, conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
        payload["freshness"] = _panel_freshness(cur, spec)
        payload["context"]["source"] = _credit(spec, payload["freshness"].get("last_success"))
    return payload


# ---------------------------------------------------------------------------
# Per-panel export.
#
# Reads the same rows the chart is drawn from (same _fetch_metric calls, same
# filters, same window) so a downloaded file can never disagree with the
# figure. The file leads with the panel's name, source, cadence, what it
# measures and its caveat, and when the source last updated successfully, so a
# CSV that is emailed around still says what it is and how far to trust it.
# ---------------------------------------------------------------------------

def _num(v):
    return float(v) if v is not None else None


def _export_table(cur, key, spec, since):
    """(columns, rows, notes) for one panel."""
    kind, category = spec["kind"], spec["category"]
    notes = []
    if kind == "gasmap":
        cols = ["series", "country", "period_start", "value", "unit"]
        rows = []
        cap_since = date.today() - timedelta(days=400)
        for gkey, country, label, route in GAS_POINTS:
            for metric, start, what in ((f"entsog_flow_gwh_{gkey}", since, "flow"),
                                         (f"entsog_cap_gwh_{gkey}", cap_since, "capacity")):
                for r in _fetch_metric(cur, "energy", metric, start, country):
                    rows.append({"series": f"{label} {what}", "country": r["country"],
                                 "period_start": r["period_start"],
                                 "value": _num(r["value"]), "unit": r["unit"]})
        notes.append("Capacity is published irregularly and is listed with a longer look-back than flow.")
        return cols, rows, notes
    if kind == "scatter_xy":
        pts = _scatter_points(cur, spec, since)
        cols = ["country_code", "country", "x_value", "y_value", "note"]
        rows = [{"country_code": p["code"], "country": p["label"], "x_value": p["x"],
                 "y_value": p["y"], "note": p["note"]} for p in pts]
        notes.append(f"x = {spec['x_title']}; y = {spec['y_title']}.")
        return cols, rows, notes
    if kind in ("multiseries", "stacked_progress"):
        cols = ["series", "country", "period_start", "value", "unit"]
        rows = []
        indexed = bool(spec.get("index_to_mean"))
        if indexed:
            cols.append("plotted_value")
            notes.append("plotted_value rescales each series so its own average over this window is 100; "
                          "value is the stored figure.")
        for label, m in spec["series"].items():
            metric, _, only = m.partition("|")
            got = _fetch_metric(cur, category, metric, since, only or spec.get("country"))
            vals = [float(r["value"]) for r in got]
            mean = sum(vals) / len(vals) if vals else 0
            for r in got:
                row = {"series": label, "country": r["country"], "period_start": r["period_start"],
                       "value": _num(r["value"]), "unit": r["unit"]}
                if indexed:
                    row["plotted_value"] = round(float(r["value"]) / mean * 100, 4) if mean else None
                rows.append(row)
        return cols, rows, notes
    cols = ["series", "country", "period_start", "value", "unit"]
    got = _fetch_metric(cur, category, spec["metric_name"], since, spec.get("country"))
    rows = [{"series": spec["metric_name"], "country": r["country"],
             "period_start": r["period_start"], "value": _num(r["value"]), "unit": r["unit"]}
            for r in got]
    if kind == "country_bar":
        notes.append("The chart shows each country's most recent value, or a window total where the panel "
                      "says so. This file lists every row in the window.")
    return cols, rows, notes


def _one_line(text):
    return " ".join(str(text).split()) if text else ""


@app.get("/api/export/{panel}")
def export_panel(panel: str, format: str = "csv", days: Optional[int] = None):
    spec = PANELS.get(panel)
    if spec is None:
        raise HTTPException(status_code=404, detail=f"Unknown panel: {panel}")
    fmt = format.lower()
    if fmt not in ("csv", "json"):
        raise HTTPException(status_code=400, detail="format must be csv or json")
    window = days or spec.get("days", 90)
    since = date.today() - timedelta(days=window)

    with get_conn() as conn, conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
        cols, rows, notes = _export_table(cur, panel, spec, since)
        fresh = _panel_freshness(cur, spec)

    meta = {
        "panel": panel,
        "title": spec["title"],
        "source": _credit(spec, fresh.get("last_success")),
        "source_last_successful_fetch": fresh.get("last_success"),
        "newest_data_period": fresh.get("newest_period"),
        "freshness": fresh.get("state"),
        "freshness_note": fresh.get("note"),
        "cadence": spec.get("cadence"),
        "measures": spec.get("measures"),
        "caveat": spec.get("caveat"),
        "window_start": since.isoformat(),
        "window_end": date.today().isoformat(),
        "tags": _panel_tags(panel, spec),
        "notes": notes,
        "exported_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "attribution": "Figures are published by the source named above. This site collects them and "
                       "does not alter them beyond the transformations listed in notes. Cite the source.",
        "site": "https://eudataproject.com",
    }
    stem = f"edp-{panel}-{date.today().isoformat()}"

    if fmt == "json":
        body = json.dumps({**meta, "columns": cols, "data": rows}, ensure_ascii=False, indent=1)
        return Response(body, media_type="application/json; charset=utf-8",
                        headers={"Content-Disposition": f'attachment; filename="{stem}.json"'})

    out = io.StringIO()
    # Metadata as "# key: value" lines. Spreadsheets show them as ordinary
    # rows; pandas reads past them with comment="#".
    out.write("# European Data Project export\n")
    for k in ("panel", "title", "source", "source_last_successful_fetch", "newest_data_period",
              "freshness", "freshness_note", "cadence", "measures", "caveat", "window_start",
              "window_end", "exported_at", "attribution", "site"):
        if meta.get(k) not in (None, ""):
            out.write(f"# {k}: {_one_line(meta[k])}\n")
    for n in notes:
        out.write(f"# note: {_one_line(n)}\n")
    if meta["tags"]:
        out.write(f"# tags: {', '.join(meta['tags'])}\n")
    w = csv.DictWriter(out, fieldnames=cols, extrasaction="ignore", lineterminator="\n")
    w.writeheader()
    w.writerows(rows)
    return Response(out.getvalue(), media_type="text/csv; charset=utf-8",
                    headers={"Content-Disposition": f'attachment; filename="{stem}.csv"'})


@app.get("/api/stats")
def stats():
    """Headline figures with a period-on-period change, for the ticker and the
    stat row. `direction` is 'rising'/'falling'/'flat' — deliberately not
    'good'/'bad', which would be the wrong frame for most of these."""
    out = []
    with get_conn() as conn, conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
        for s in STATS:
            country_clause = " AND country = %s" if s.get("country") else ""
            params = [s["category"], s["metrics"]]
            if s.get("country"):
                params.append(s["country"])
            cur.execute(
                f"""
                SELECT period_start, sum(value) AS total
                FROM metrics
                WHERE category = %s AND metric_name = ANY(%s){country_clause}
                GROUP BY period_start
                ORDER BY period_start DESC
                LIMIT 2
                """,  # nosec B608 - only fixed clauses are inserted; values are bound parameters
                tuple(params),
            )
            rows = cur.fetchall()
            if not rows:
                out.append({**{k: s[k] for k in ("key", "label", "source", "category")},
                             "value": None, "change_pct": None, "direction": None,
                             "period": None})
                continue
            latest = float(rows[0]["total"])
            prev = float(rows[1]["total"]) if len(rows) > 1 else None
            change = ((latest - prev) / prev * 100) if prev else None
            direction = None
            if change is not None:
                direction = "rising" if change > 1 else "falling" if change < -1 else "flat"
            out.append({**{k: s[k] for k in ("key", "label", "source", "category")},
                         "value": latest, "change_pct": change, "direction": direction,
                         "period": rows[0]["period_start"].isoformat()})
    return out


# Text filters: short, and without the null character PostgreSQL rejects. Values
# always reach the database as parameters, never as part of the SQL.
Filter = Annotated[Optional[str], Query(max_length=100, pattern=r"^[^\x00]*$")]


@app.get("/api/events")
def events(category: Filter = None, country: Filter = None,
            since: Optional[date] = None, limit: int = Query(200, ge=1, le=500), upcoming: bool = False):
    # upcoming=true lists what is still ahead, soonest first (the elections
    # calendar); otherwise the newest events first, as every other feed wants.
    since = date.today() if upcoming else (since or (date.today() - timedelta(days=30)))
    clauses, params = ["event_date >= %s"], [since]
    if category:
        clauses.append("category = %s")
        params.append(category)
    if country:
        clauses.append("country = %s")
        params.append(country)
    where = f"WHERE {' AND '.join(clauses)}"

    with get_conn() as conn, conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
        cur.execute(
            f"""SELECT source, category, event_date, title, description, country,
                        latitude, longitude, severity, url, metadata
                 FROM events {where} ORDER BY event_date {"ASC" if upcoming else "DESC"} LIMIT %s""",  # nosec B608 - fixed clauses, bound values
            (*params, limit),
        )
        return cur.fetchall()


@app.get("/api/metrics")
def metrics(category: Filter = None, metric_name: Filter = None,
             country: Filter = None, since: Optional[date] = None,
             limit: int = Query(1000, ge=1, le=5000)):
    clauses, params = ["source <> ALL(%s)"], [list(WITHDRAWN_SOURCES)]
    for col, val in (("category", category), ("metric_name", metric_name), ("country", country)):
        if val:
            clauses.append(f"{col} = %s")
            params.append(val)
    if since:
        clauses.append("period_start >= %s")
        params.append(since)
    where = f"WHERE {' AND '.join(clauses)}"

    with get_conn() as conn, conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
        cur.execute(
            f"""SELECT source, category, metric_name, country, period_start, period_end,
                        value, unit, metadata
                 FROM metrics {where} ORDER BY period_start ASC LIMIT %s""",  # nosec B608 - fixed clauses, bound values
            (*params, limit),
        )
        return cur.fetchall()


@app.get("/api/summary")
def summary():
    with get_conn() as conn, conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
        cur.execute(
            """SELECT category, count(*) AS event_count, max(event_date) AS latest_event
                FROM events WHERE event_date >= now() - interval '7 days'
                GROUP BY category"""
        )
        recent = cur.fetchall()
        cur.execute("SELECT max(fetched_at) AS last_fetch FROM metrics")
        last = cur.fetchone()
    return {"recent_event_counts": recent,
            "last_fetch": last["last_fetch"].isoformat() if last and last["last_fetch"] else None}
