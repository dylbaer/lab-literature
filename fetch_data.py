#!/usr/bin/env python3
"""Lab Literature - data fetcher.

Collects recent scientific literature, clinical trials, industry news/deals,
company signals and podcast episodes, then writes compact JSON into docs/data/
for the static site to read.

Only third-party dependencies: requests, feedparser.

Design rules:
  * Every source is isolated. If one fails, the previous run's records for that
    source are carried forward and the failure is recorded in status.json.
  * A data file is never overwritten with an empty list.
  * Rolling window of WINDOW_DAYS days.
"""

import hashlib
import html
import json
import os
import re
import sys
import time
import traceback
import urllib.parse
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timedelta, timezone

import feedparser
import requests

# --------------------------------------------------------------------------
# Config
# --------------------------------------------------------------------------

WINDOW_DAYS = 60            # rolling window kept in the data files
PREPRINT_SCAN_DAYS = 12     # how far back to sweep the bioRxiv/medRxiv API
NEWS_DAYS = 60              # window for news/deal items
DEAL_BACKFILL_MONTHS = 12   # months of Google News backfill for the deal chart
MAX_ITEMS_PER_TOPIC = 350      # broad topics: keep the top-scoring N
MAX_ITEMS_FEATURED = 1500      # featured topics: effectively keep everything
ABSTRACT_CHARS = 1800      # stored abstract length (abstracts.json, lazy-loaded)
ABSTRACT_RAW = 4000        # length used for scoring
HTTP_TIMEOUT = 45
MAX_WORKERS = 8

ROOT = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.path.join(ROOT, "docs", "data")

NCBI_API_KEY = os.environ.get("NCBI_API_KEY", "").strip()
S2_API_KEY = os.environ.get("S2_API_KEY", "").strip()

UA = ("Mozilla/5.0 (compatible; LabLiterature/1.0; "
      "personal literature dashboard; +https://github.com)")
HEADERS = {"User-Agent": UA, "Accept": "*/*"}

NOW = datetime.now(timezone.utc)
TODAY = NOW.date()
WINDOW_START = TODAY - timedelta(days=WINDOW_DAYS)


def d(x):
    return x.strftime("%Y-%m-%d")


# --------------------------------------------------------------------------
# Topics
# --------------------------------------------------------------------------
# kw: weight per keyword (matched case-insensitively as a phrase).
#     Title matches count 3x, abstract matches 1x, journal matches 1x.
# neg: phrases that disqualify an item from the topic.

TOPICS = [
    {
        "id": "aav",
        "icon": "ü¶†",
        "name": "AAV Engineering",
        "blurb": "Capsids, tropism, vectorology and AAV gene therapy",
        "featured": True,
        "epmc": ('TITLE_ABS:(AAV OR "adeno-associated virus" OR "adeno associated virus" '
                 'OR "adeno-associated viral" OR "adeno-associated vector") '
                 'AND TITLE_ABS:(capsid OR vector OR "gene therapy" OR transduction '
                 'OR delivery OR tropism OR serotype OR "directed evolution" OR transgene '
                 'OR "gene transfer" OR episome OR "immune response")'),
        "pubmed": ('(AAV[tiab] OR "adeno-associated virus"[tiab] OR "adeno-associated viral"[tiab]) '
                   'AND (capsid[tiab] OR vector[tiab] OR "gene therapy"[tiab] OR transduction[tiab] '
                   'OR delivery[tiab] OR tropism[tiab] OR serotype[tiab] OR transgene[tiab])'),
        "kw": {"aav": 6, "raav": 6, "adeno-associated": 6, "capsid": 5, "tropism": 4, "serotype": 3,
               "directed evolution": 3, "transduction": 3, "gene therapy": 2, "transgene": 2,
               "vector genome": 3, "aav9": 3, "aav2": 3, "aav5": 2, "aav8": 2, "aav6": 2,
               "blood-brain barrier": 2, "liver detargeting": 3, "neutralizing antibodies": 2,
               "gene transfer": 2, "rep/cap": 3, "itr": 2, "self-complementary": 2},
        "neg": ["anca", "vasculitis"],
    },
    {
        "id": "circuits",
        "icon": "üßÆ",
        "name": "Genetic Circuits",
        "blurb": "Logic gating, synthetic gene circuits and programmable cell behaviour",
        "featured": True,
        "epmc": ('TITLE_ABS:("synthetic gene circuit" OR "gene circuit" OR "genetic circuit" '
                 'OR "logic gate" OR "logic-gated" OR "logic gated" OR "Boolean logic" '
                 'OR synNotch OR "syn-Notch" OR "AND gate" OR "NOT gate" OR "transcriptional circuit" '
                 'OR "cell classifier" OR "genetic switch" OR "programmable cell" '
                 'OR "sense-and-respond" OR "feedback controller" OR "recombinase logic")'),
        "pubmed": ('("gene circuit"[tiab] OR "genetic circuit"[tiab] OR "logic gate"[tiab] '
                   'OR "logic-gated"[tiab] OR "Boolean logic"[tiab] OR synNotch[tiab] '
                   'OR "genetic switch"[tiab] OR "cell classifier"[tiab] OR "programmable cell"[tiab])'),
        "kw": {"synthetic gene circuit": 8, "genetic circuit": 7, "gene circuit": 6,
               "logic gate": 7, "logic-gated": 7, "logic gated": 7, "boolean": 5,
               "synnotch": 7, "and gate": 5, "not gate": 5, "or gate": 4,
               "cell classifier": 6, "genetic switch": 5, "riboswitch": 4,
               "recombinase": 4, "transcriptional circuit": 6, "programmable": 3,
               "sense-and-respond": 5, "feedback control": 4, "promoter engineering": 3,
               "tumor-specific promoter": 4, "payload": 2, "mirna sensor": 5,
               "cell therapy": 2, "car t": 2, "safety switch": 4},
        "neg": ["dna logic gates for computing"],
    },
    {
        "id": "synbio",
        "icon": "üß¨",
        "name": "Synthetic Biology",
        "blurb": "Synthetic genomes, programmable biology and the broader toolbox",
        "featured": False,
        "epmc": ('TITLE_ABS:("synthetic biology" OR "synthetic genome" OR "programmable biology" '
                 'OR "genome writing" OR "minimal cell" OR "cell-free expression" '
                 'OR "cell free expression" OR "genetic part" OR "biological design automation" '
                 'OR "orthogonal translation" OR "engineered consortia")'),
        "pubmed": ('("synthetic biology"[tiab] OR "synthetic genome"[tiab] OR "programmable biology"[tiab] '
                   'OR "minimal cell"[tiab] OR "cell-free expression"[tiab] OR "genome writing"[tiab])'),
        "kw": {"synthetic biology": 8, "synthetic genome": 7, "programmable biology": 7,
               "genome writing": 6, "minimal cell": 5, "cell-free": 4, "orthogonal": 3,
               "biosensor": 3, "genetic part": 4, "design automation": 4, "chassis": 3,
               "engineered consortia": 4, "directed evolution": 3, "protein design": 3,
               "mammalian synthetic biology": 8, "genetic circuit": 4, "crispr": 2},
        "neg": [],
    },
    {
        "id": "nonviral",
        "icon": "üíâ",
        "name": "Non-viral Delivery",
        "blurb": "LNPs, polymers, VLPs and other non-viral carriers",
        "featured": False,
        "epmc": ('TITLE_ABS:("lipid nanoparticle" OR "lipid nanoparticles" OR LNP OR LNPs '
                 'OR "polymeric nanoparticle" OR liposome OR liposomal OR "virus-like particle" '
                 'OR polyplex OR "ionizable lipid" OR "mRNA delivery" OR "exosome delivery" '
                 'OR "extracellular vesicle delivery" OR "cell-penetrating peptide")'),
        "pubmed": ('("lipid nanoparticle"[tiab] OR LNP[tiab] OR "polymeric nanoparticle"[tiab] '
                   'OR liposome[tiab] OR "virus-like particle"[tiab] OR polyplex[tiab] '
                   'OR "ionizable lipid"[tiab] OR "mRNA delivery"[tiab])'),
        "kw": {"lipid nanoparticle": 8, "lnp": 6, "ionizable lipid": 7, "mrna delivery": 6,
               "polyplex": 5, "virus-like particle": 6, "vlp": 4, "liposome": 4,
               "polymeric nanoparticle": 5, "extrahepatic": 5, "targeted delivery": 3,
               "endosomal escape": 5, "sirna": 3, "mrna": 3, "biodistribution": 3,
               "cell-penetrating peptide": 4, "exosome": 3, "extracellular vesicle": 3},
        "neg": [],
    },
    {
        "id": "viral",
        "icon": "üî¨",
        "name": "Viral Vectors",
        "blurb": "Lenti, adeno, retro, baculo and oncolytic platforms",
        "featured": False,
        "epmc": ('TITLE_ABS:("viral vector" OR "viral vectors" OR lentivirus OR lentiviral '
                 'OR adenovirus OR adenoviral OR retrovirus OR retroviral OR baculovirus '
                 'OR "oncolytic virus" OR "oncolytic viral" OR "herpes simplex virus vector" '
                 'OR "vesicular stomatitis virus")'),
        "pubmed": ('("viral vector"[tiab] OR lentiviral[tiab] OR lentivirus[tiab] OR adenoviral[tiab] '
                   'OR adenovirus[tiab] OR retroviral[tiab] OR baculovirus[tiab] OR "oncolytic virus"[tiab])'),
        "kw": {"viral vector": 7, "lentiviral": 6, "lentivirus": 6, "oncolytic": 6,
               "adenoviral": 5, "adenovirus": 4, "retroviral": 5, "baculovirus": 5,
               "pseudotyping": 5, "vsv-g": 4, "transduction": 3, "packaging cell": 4,
               "gene therapy": 2, "in vivo car": 6, "herpes simplex": 3, "envelope protein": 3},
        "neg": ["sars-cov-2 vaccine efficacy"],
    },
    {
        "id": "cmc",
        "icon": "üè≠",
        "name": "CMC & Manufacturing",
        "blurb": "Bioprocessing, GMP, scale-up and analytics for vectors and cells",
        "featured": False,
        "epmc": ('TITLE_ABS:("viral vector" OR "gene therapy" OR "cell therapy" OR AAV '
                 'OR lentiviral OR plasmid OR "mRNA vaccine" OR "lipid nanoparticle") '
                 'AND TITLE_ABS:(manufacturing OR bioprocess OR bioprocessing OR GMP '
                 'OR "scale-up" OR "scale up" OR "downstream processing" OR purification '
                 'OR chromatography OR "fill-finish" OR "potency assay" OR "process development" '
                 'OR "quality control" OR "critical quality attribute" OR "analytical method")'),
        "pubmed": ('("viral vector"[tiab] OR "gene therapy"[tiab] OR "cell therapy"[tiab] OR AAV[tiab] '
                   'OR lentiviral[tiab] OR plasmid[tiab]) AND (manufacturing[tiab] OR bioprocess*[tiab] '
                   'OR GMP[tiab] OR "scale-up"[tiab] OR purification[tiab] OR chromatography[tiab] '
                   'OR "potency assay"[tiab] OR "process development"[tiab])'),
        "kw": {"manufacturing": 7, "bioprocess": 7, "gmp": 6, "scale-up": 6, "scale up": 5,
               "downstream processing": 7, "upstream process": 6, "purification": 5,
               "chromatography": 5, "potency assay": 6, "critical quality attribute": 6,
               "process development": 5, "fill-finish": 5, "full/empty": 6,
               "empty capsid": 6, "titer": 4, "yield": 3, "suspension culture": 5,
               "perfusion": 4, "analytical": 3, "comparability": 5, "cost of goods": 5,
               "transient transfection": 5, "producer cell line": 6, "stability": 2},
        "neg": [],
    },
    {
        "id": "hcc",
        "icon": "üéØ",
        "name": "HCC",
        "blurb": "Hepatocellular carcinoma: immunotherapy and gene-based approaches",
        "featured": False,
        "epmc": ('TITLE_ABS:("hepatocellular carcinoma" OR "liver cancer" OR HCC) '
                 'AND TITLE_ABS:(immunotherapy OR "gene therapy" OR "CAR-T" OR "CAR T" '
                 'OR AAV OR oncolytic OR "checkpoint inhibitor" OR "immune checkpoint" '
                 'OR "cell therapy" OR vaccine OR "tumor microenvironment" OR nanoparticle)'),
        "pubmed": ('("hepatocellular carcinoma"[tiab] OR HCC[tiab]) AND (immunotherapy[tiab] '
                   'OR "gene therapy"[tiab] OR "CAR-T"[tiab] OR AAV[tiab] OR oncolytic[tiab] '
                   'OR "immune checkpoint"[tiab] OR "cell therapy"[tiab])'),
        "kw": {"hepatocellular carcinoma": 8, "hcc": 6, "liver cancer": 5, "hepatocyte": 3,
               "immunotherapy": 4, "checkpoint": 4, "atezolizumab": 3, "lenvatinib": 3,
               "oncolytic": 5, "car-t": 5, "gpc3": 6, "afp": 4, "tumor microenvironment": 3,
               "gene therapy": 4, "aav": 4, "liver-directed": 5, "cirrhosis": 2,
               "transarterial": 3, "hepatitis": 2},
        "neg": [],
    },
    {
        "id": "immuno",
        "icon": "üõ°Ô∏è",
        "name": "Solid-tumor Immunotherapy",
        "blurb": "CAR-T, TCR-T, in vivo CAR and engineered cell therapy for solid tumours",
        "featured": False,
        "epmc": ('TITLE_ABS:(immunotherapy OR "CAR-T" OR "CAR T" OR "CAR-NK" OR "TCR-T" '
                 'OR "cell therapy" OR "gene therapy" OR "T cell therapy" OR "TIL therapy" '
                 'OR "bispecific") AND TITLE_ABS:("solid tumor" OR "solid tumors" '
                 'OR "solid tumour" OR "solid tumours" OR "tumor microenvironment" '
                 'OR "tumour microenvironment" OR carcinoma OR sarcoma OR glioblastoma)'),
        "pubmed": ('(immunotherapy[tiab] OR "CAR-T"[tiab] OR "CAR T"[tiab] OR "TCR-T"[tiab] '
                   'OR "cell therapy"[tiab] OR "T cell therapy"[tiab]) AND ("solid tumor"[tiab] '
                   'OR "solid tumour"[tiab] OR "tumor microenvironment"[tiab] OR glioblastoma[tiab])'),
        "kw": {"solid tumor": 7, "solid tumour": 7, "car-t": 6, "car t": 5, "tcr-t": 6,
               "in vivo car": 8, "car-nk": 5, "til": 4, "tumor microenvironment": 5,
               "immunotherapy": 4, "armored car": 6, "logic-gated": 7, "bispecific": 4,
               "neoantigen": 5, "checkpoint": 3, "glioblastoma": 4, "persistence": 3,
               "exhaustion": 4, "cytokine": 3, "trafficking": 3, "on-target off-tumor": 7},
        "neg": [],
    },
]

TOPIC_IDS = [t["id"] for t in TOPICS]

# Journal tier bonus (substring match on journal name, lowercase).
# Journal tiers. Matched on the whole journal name after normalising it (lower case,
# subtitle after ":" dropped, "&" -> "and", punctuation removed), never on a fragment:
# "cell" must not match "Cells" or "Stem cell research", nor "science" match "iScience".
JOURNAL_TIER = {
    "nature": 12, "science": 12, "cell": 11, "new england journal of medicine": 12,
    "nejm": 12, "n engl j med": 12, "lancet": 11, "jama": 10,
    "nature biotechnology": 14, "nature medicine": 13, "nature methods": 11,
    "nature communications": 8, "nature chemical biology": 10,
    "nature biomedical engineering": 11, "nature cancer": 10,
    "nature nanotechnology": 10, "nature immunology": 10, "nature genetics": 10,
    "nature cell biology": 10, "science translational medicine": 12,
    "science advances": 8, "science immunology": 10,
    "lancet oncology": 10, "jama oncology": 10, "journal of clinical oncology": 9,
    "molecular therapy": 9, "molecular therapy nucleic acids": 7,
    "molecular therapy methods and clinical development": 7,
    "molecular therapy oncology": 6, "molecular therapy oncolytics": 6,
    "molecular therapy advances": 6,
    "human gene therapy": 8, "gene therapy": 7, "cancer gene therapy": 6,
    "journal for immunotherapy of cancer": 8,
    "cancer discovery": 10, "cancer cell": 11, "immunity": 10, "molecular cell": 9,
    "cell stem cell": 10, "cell systems": 8, "cell reports medicine": 8,
    "acs synthetic biology": 7, "nucleic acids research": 8, "blood": 8,
    "pnas": 8, "proceedings of the national academy of sciences": 8,
    "proceedings of the national academy of sciences of the united states of america": 8,
    "journal of hepatology": 9, "hepatology": 8, "gut": 8,
    "biotechnology and bioengineering": 6, "journal of controlled release": 7,
    "biorxiv": 2, "medrxiv": 2,
}
# Families whose many sub-journals all count ("Nature reviews. Drug discovery").
JOURNAL_TIER_PREFIX = {"nature reviews ": 9}
TOP_JOURNAL_MIN = 8     # "Top journals only" keeps tiers at or above this

# Journal RSS feeds verified to respond. Cell Press / ACS / Hepatology block
# their feeds (403) - those journals still arrive via Europe PMC and PubMed.
JOURNAL_FEEDS = [
    ("Nature", "https://www.nature.com/nature.rss"),
    ("Nature Biotechnology", "https://www.nature.com/nbt.rss"),
    ("Nature Medicine", "https://www.nature.com/nm.rss"),
    ("Nature Communications", "https://www.nature.com/ncomms.rss"),
    ("Nature Chemical Biology", "https://www.nature.com/nchembio.rss"),
    ("Nature Biomedical Engineering", "https://www.nature.com/natbiomedeng.rss"),
    ("Nature Methods", "https://www.nature.com/nmeth.rss"),
    ("Nature Cancer", "https://www.nature.com/natcancer.rss"),
    ("Nature Nanotechnology", "https://www.nature.com/nnano.rss"),
    ("Nature Immunology", "https://www.nature.com/ni.rss"),
    ("Nature Genetics", "https://www.nature.com/ng.rss"),
    ("Nature Reviews Drug Discovery", "https://www.nature.com/nrd.rss"),
    ("Nature Reviews Clinical Oncology", "https://www.nature.com/nrclinonc.rss"),
    ("Gene Therapy", "https://www.nature.com/gt.rss"),
    ("Cancer Gene Therapy", "https://www.nature.com/cgt.rss"),
    ("Science", "https://www.science.org/action/showFeed?type=etoc&feed=rss&jc=science"),
    ("Science Translational Medicine", "https://www.science.org/action/showFeed?type=etoc&feed=rss&jc=stm"),
    ("Science Advances", "https://www.science.org/action/showFeed?type=etoc&feed=rss&jc=sciadv"),
    ("Science Immunology", "https://www.science.org/action/showFeed?type=etoc&feed=rss&jc=sciimmunol"),
    ("New England Journal of Medicine", "https://www.nejm.org/action/showFeed?jc=nejm&type=etoc&feed=rss"),
    ("Human Gene Therapy", "https://journals.sagepub.com/action/showFeed?jc=hgt&type=etoc&feed=rss"),
    ("Nucleic Acids Research", "https://academic.oup.com/rss/site_5127/3091.xml"),
    ("Journal of Hepatology", "https://rss.sciencedirect.com/publication/science/01688278"),
    ("JHEP Reports", "https://rss.sciencedirect.com/publication/science/25895559"),
    ("Journal of Controlled Release", "https://rss.sciencedirect.com/publication/science/01683659"),
    ("Cancer Discovery", "https://aacrjournals.org/rss/site_1000003/1000004.xml"),
    ("Journal for ImmunoTherapy of Cancer", "https://jitc.bmj.com/rss/current.xml"),
    ("Gut", "https://gut.bmj.com/rss/current.xml"),
    ("PNAS", "https://www.pnas.org/action/showFeed?type=etoc&feed=rss&jc=pnas"),
    ("Biotechnology and Bioengineering", "https://onlinelibrary.wiley.com/feed/10970290/most-recent"),
]

NEWS_FEEDS = [
    ("Endpoints News", "https://endpts.com/feed/"),
    ("BioPharma Dive", "https://www.biopharmadive.com/feeds/news/"),
    ("GEN", "https://www.genengnews.com/feed/"),
    ("CGTLive", "https://www.cgtlive.com/rss"),
    ("STAT Biotech", "https://www.statnews.com/category/biotech/feed/"),
    ("Labiotech", "https://www.labiotech.eu/feed/"),
]

GOOGLE_NEWS_QUERIES = [
    '("gene therapy" OR "cell therapy" OR "synthetic biology") (raises OR "series a" OR "series b" OR "series c" OR financing OR "seed round")',
    '("gene therapy" OR "cell therapy" OR "AAV") (acquires OR acquisition OR merger OR "to acquire")',
    '("cell therapy" OR "gene therapy" OR "lipid nanoparticle") (partnership OR collaboration OR "licensing deal" OR "option agreement")',
    '("in vivo CAR" OR "logic-gated" OR "oncolytic" OR "synthetic biology") biotech funding',
]

GOOGLE_NEWS_BACKFILL = (
    '("gene therapy" OR "cell therapy" OR "synthetic biology" OR "AAV") '
    '(raises OR "series a" OR "series b" OR "series c" OR "seed round" OR financing OR acquisition)'
)

# Podcast feeds - each verified to return episodes. Categories must appear in PODCAST_CATS.
PODCAST_CATS = ["Biotech", "Gene & cell", "Science", "Clinical", "Startups"]
PODCASTS = [
    ("The Readout Loud", "Biotech", "https://feeds.megaphone.fm/thereadoutloud"),
    ("Business of Biotech", "Biotech", "https://rss.buzzsprout.com/1011661.rss"),
    ("BioCentury This Week", "Biotech", "https://rss.buzzsprout.com/1035190.rss"),
    ("The Long Run", "Biotech", "https://feeds.soundcloud.com/users/soundcloud:users:317770704/sounds.rss"),
    ("Mendelspod", "Biotech", "https://api.substack.com/feed/podcast/1880068.rss"),
    ("Raising Health (a16z Bio + Health)", "Biotech", "https://feeds.simplecast.com/BXDamaKF"),
    ("Biotech Hangout", "Biotech", "https://anchor.fm/s/55bdff38/podcast/rss"),
    ("The Bio Report", "Biotech", "https://feed.podbean.com/thebioreport/feed.xml"),
    ("The Biotech Startups Podcast", "Biotech", "https://feeds.fame.so/the-biotech-startups-podcast"),
    ("Grow Everything", "Biotech", "https://anchor.fm/s/a764146c/podcast/rss"),
    ("BioSpace", "Biotech", "https://api.riverside.fm/hosting/3SxyDAXU.rss"),
    ("Citeline Podcasts (In Vivo)", "Biotech", "https://feeds.megaphone.fm/RSUSA4020802658"),
    ("Endpoints: Post-Hoc Live", "Biotech", "https://anchor.fm/s/105b020c4/podcast/rss"),
    ("Smart Biotech Scientist (CMC)", "Biotech", "https://rss.buzzsprout.com/2263581.rss"),
    ("Molecule to Market", "Biotech", "https://feed.podbean.com/molecule2market/feed.xml"),
    ("ASGCT Podcast Network", "Gene & cell", "https://www.omnycontent.com/d/playlist/a58deb0e-448f-4a83-97f5-af2000f7e193/6b0dd9fe-b70e-4225-b408-af2c00df6cf9/aef300ba-e902-420a-9469-af2c00e15a98/podcast.rss"),
    ("Cell & Gene: The Podcast", "Gene & cell", "https://rss.buzzsprout.com/1810482.rss"),
    ("The Genetics Podcast", "Gene & cell", "https://anchor.fm/s/100857158/podcast/rss"),
    ("DNA Today", "Gene & cell", "https://feed.podbean.com/dnatodaypodcast/feed.xml"),
    ("Science Magazine Podcast", "Science", "https://feeds.megaphone.fm/AAAS8717073854"),
    ("Nature Podcast", "Science", "https://feeds.acast.com/public/shows/0185cea5-9e3b-4b82-a887-26f91f92765f"),
    ("This Week in Virology", "Science", "https://rss.libsyn.com/shows/21581/destinations/25528.xml"),
    ("Immune", "Science", "https://rss.libsyn.com/shows/109196/destinations/595701.xml"),
    ("Huberman Lab", "Science", "https://feeds.megaphone.fm/hubermanlab"),
    ("The Peter Attia Drive", "Science", "https://rss.libsyn.com/shows/121729/destinations/713489.xml"),
    ("NEJM This Week", "Clinical", "https://feeds.feedburner.com/nejm-this-week-audio-summaries"),
    ("ASCO Daily News", "Clinical", "https://rss.libsyn.com/shows/112889/destinations/632492.xml"),
    ("JCO Precision Oncology Conversations", "Clinical", "https://rss.libsyn.com/shows/427415/destinations/3558386.xml"),
    ("Acquired", "Startups", "https://feeds.transistor.fm/acquired"),
    ("The Twenty Minute VC", "Startups", "https://rss.libsyn.com/shows/61840/destinations/240976.xml"),
    ("How I Built This", "Startups", "https://feeds.megaphone.fm/VMP2035168248"),
    ("Founders", "Startups", "https://feeds.megaphone.fm/DSLLC6297708582"),
]

PODCAST_DAYS = 45
MAX_EPISODES_PER_SHOW = 12

# ClinicalTrials.gov query terms. Each was checked individually - broad or
# ambiguous phrases that returned unrelated studies are deliberately absent.
TRIAL_QUERIES = [
    ("logic-gated", '"logic-gated"', "circuits"),
    ("synNotch", "synNotch", "circuits"),
    ("in vivo CAR", '"in vivo CAR"', "immuno"),
    ("AAV gene therapy", '"adeno-associated"', "aav"),
    ("oncolytic", "oncolytic", "viral"),
    ("lentiviral", "lentiviral", "viral"),
    ("lipid nanoparticle", '"lipid nanoparticle"', "nonviral"),
    ("HCC cell therapy", '"hepatocellular carcinoma" AND ("cell therapy" OR "gene therapy")', "hcc"),
    ("TCR-T solid tumor", '"TCR-T" AND "solid tumor"', "immuno"),
    ("armored CAR", '"armored CAR"', "immuno"),
]

TRIAL_DAYS = 365  # trials updated within this many days

# Company radar: always-present watchlist.
WATCHLIST = [
    "Strand Therapeutics", "Senti Biosciences", "Trogenix", "Siren Biotechnology",
    "ArsenalBio", "Lyell Immunopharma", "Obsidian Therapeutics", "Outpace Bio",
]
# Other names a watchlist company is registered or reported under.
WATCHLIST_ALIASES = {
    "ArsenalBio": ["Arsenal Biosciences"],
    "Senti Biosciences": ["Senti Bio"],
}

MODALITY_WEIGHTS = {
    "logic": 5, "logic-gated": 6, "circuit": 5, "synnotch": 5, "programmable": 3,
    "aav": 5, "adeno-associated": 5, "capsid": 4,
    "in vivo car": 6, "car-t": 3, "car t": 3, "cell therapy": 2,
    "oncolytic": 5, "viral immunotherapy": 5, "lentiviral": 3,
    "hepatocellular": 5, "liver": 2,
    "lipid nanoparticle": 5, "lnp": 4, "mrna": 3,
    "synthetic biology": 4, "gene therapy": 3,
}

ACADEMIC_MARKERS = [
    "university", "universite", "universit", "univ.", "college", "school of",
    "institute", "institut", "hospital", "academy", "academia", "nhs", "clinic",
    "centre hospitalier", "national institutes of health", "cnrs", "inserm",
    "max planck", "chinese academy", "medical center", "medical centre",
    "health system", "foundation", "department", "dept", "faculty",
    "laborator", "cancer center", "cancer centre", "research council",
    "research center", "research centre", "polytechnic", "kliniken", "charite",
    "state key", "graduate", "campus", "veterans affairs", "ministry of",
    "program in", "division of", "unit of", "center for", "centre for",
    "consortium", "society", "association", "trust", "museum", "library",
]

# Corporate suffixes and name elements, matched on word boundaries so that
# "Pharmacy" never counts as "Pharma".
COMPANY_SUFFIX_RE = re.compile(
    r"(\b(inc|llc|l\.l\.c|ltd|limited|corp|corporation|gmbh|plc|kgaa|nv|n\.v|"
    r"bv|b\.v|ab|a/s|aps|oy|srl|sas|sa|ag|kk|k\.k|pte|pty|co)\b\.?$)", re.I)
COMPANY_WORD_RE = re.compile(
    r"\b(therapeutics?|biosciences?|biotherapeutics?|pharmaceuticals?|pharma|"
    r"biotech(nology|nologies)?|biopharma(ceuticals?)?|biologics|genomics|"
    r"medicines|bioworks|biolabs|biosystems|biologicals|biopharm)\b", re.I)

COMPANY_STOPWORDS = {
    "fda", "ema", "nih", "who", "us", "usa", "uk", "eu", "new", "the", "a", "an",
    "biotech", "pharma", "report", "study", "trial", "cell", "gene", "therapy",
    "health", "news", "today", "this", "how", "why", "what", "more", "first",
    "it", "its", "their", "his", "her", "they", "he", "she", "one", "two",
}

ROUND_PATTERNS = [
    (r"\bseries\s+([a-h])\b", lambda m: "Series " + m.group(1).upper()),
    (r"\bseed\s+(?:round|financing|funding)\b", lambda m: "Seed"),
    (r"\bpre-?seed\b", lambda m: "Pre-seed"),
    (r"\bipo\b", lambda m: "IPO"),
    (r"\bcrossover\s+(?:round|financing)\b", lambda m: "Crossover"),
]

# --------------------------------------------------------------------------
# HTTP + status plumbing
# --------------------------------------------------------------------------

SESSION = requests.Session()
SESSION.headers.update(HEADERS)

STATUS = {}
STATUS_LOCK = __import__("threading").Lock()


def record(name, ok, count=0, note="", kept=0):
    with STATUS_LOCK:
        STATUS[name] = {
            "ok": bool(ok),
            "count": int(count),
            "note": str(note)[:300],
            "kept": int(kept),
            "at": NOW.isoformat(timespec="seconds"),
        }


def http_get(url, params=None, tries=3, timeout=HTTP_TIMEOUT, backoff=2.0):
    last = None
    for i in range(tries):
        try:
            r = SESSION.get(url, params=params, timeout=timeout)
            if r.status_code == 200:
                return r
            if r.status_code in (429, 500, 502, 503, 504):
                last = "HTTP %s" % r.status_code
                time.sleep(backoff * (i + 1))
                continue
            raise RuntimeError("HTTP %s" % r.status_code)
        except requests.RequestException as e:
            last = str(e)[:150]
            time.sleep(backoff * (i + 1))
    raise RuntimeError(last or "request failed")


def http_post(url, json_body, params=None, tries=4, timeout=HTTP_TIMEOUT, backoff=3.0):
    last = None
    for i in range(tries):
        try:
            r = SESSION.post(url, params=params, json=json_body, timeout=timeout)
            if r.status_code == 200:
                return r
            last = "HTTP %s" % r.status_code
            time.sleep(backoff * (i + 1))
        except requests.RequestException as e:
            last = str(e)[:150]
            time.sleep(backoff * (i + 1))
    raise RuntimeError(last or "request failed")


def load_previous(name):
    path = os.path.join(DATA_DIR, name)
    try:
        with open(path, "r", encoding="utf-8") as fh:
            return json.load(fh)
    except Exception:
        return None


def write_json(name, payload):
    os.makedirs(DATA_DIR, exist_ok=True)
    path = os.path.join(DATA_DIR, name)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(payload, fh, ensure_ascii=False, separators=(",", ":"))
    os.replace(tmp, path)
    return os.path.getsize(path)


# --------------------------------------------------------------------------
# Text helpers
# --------------------------------------------------------------------------

TAG_RE = re.compile(r"<[^>]+>")
WS_RE = re.compile(r"\s+")


def clean_text(s):
    """Unescape first, then strip tags: Europe PMC double-escapes markup, so
    a title arrives as "&lt;i&gt;in vitro&lt;/i&gt;" and stripping tags before
    unescaping would leave the tags behind as literal text."""
    if not s:
        return ""
    s = str(s)
    for _ in range(2):
        prev = s
        s = html.unescape(s)
        s = TAG_RE.sub(" ", s)
        if s == prev:
            break
    s = s.replace("¬†", " ")
    return WS_RE.sub(" ", s).strip()


def tidy_journal(name):
    """MEDLINE journal titles carry place-of-publication suffixes."""
    j = clean_text(name)
    j = re.sub(r"\s*\([^)]*\)\s*$", "", j)
    j = re.sub(r"\s*:\s*official journal.*$", "", j, flags=re.I)
    j = re.sub(r"\s*:\s*the official.*$", "", j, flags=re.I)
    return j.strip(" .,:;")


def norm_title(t):
    return re.sub(r"[^a-z0-9]+", "", (t or "").lower())[:120]


def norm_doi(doi):
    if not doi:
        return ""
    doi = str(doi).strip().lower()
    doi = re.sub(r"^(https?://(dx\.)?doi\.org/|doi:)", "", doi)
    doi = doi.split("#")[0].strip().rstrip(".")
    return doi if doi.startswith("10.") else ""


def safe_url(u):
    u = (u or "").strip()
    if u.lower().startswith("http://") or u.lower().startswith("https://"):
        return u
    return ""


def parse_date(*candidates):
    """Return a date object from the first parseable candidate."""
    for c in candidates:
        if not c:
            continue
        if isinstance(c, time.struct_time):
            try:
                return datetime(*c[:6], tzinfo=timezone.utc).date()
            except Exception:
                continue
        s = str(c).strip()
        for fmt in ("%Y-%m-%d", "%Y-%m-%dT%H:%M:%S", "%Y/%m/%d", "%Y %b %d",
                    "%Y %b", "%Y-%m", "%Y"):
            try:
                return datetime.strptime(s[:len(fmt) + 4].strip(), fmt).date()
            except ValueError:
                pass
        m = re.match(r"(\d{4})-(\d{2})-(\d{2})", s)
        if m:
            try:
                return datetime(int(m.group(1)), int(m.group(2)), int(m.group(3))).date()
            except ValueError:
                pass
    return None


def trim_abstract(text, limit=None):
    """Cut at a sentence boundary near the limit rather than mid-word."""
    limit = limit or ABSTRACT_CHARS
    text = text or ""
    if len(text) <= limit:
        return text
    cut = text[:limit]
    dot = max(cut.rfind(". "), cut.rfind("? "), cut.rfind("! "))
    if dot > limit * 0.6:
        return cut[:dot + 1]
    return cut.rsplit(" ", 1)[0] + "\u2026"


def conclusion_from_abstract(abstract):
    """Pull a conclusion-like sentence out of an abstract."""
    if not abstract:
        return ""
    txt = clean_text(abstract)
    # Structured abstracts often label the section.
    m = re.search(r"(conclusions?|significance|summary)\s*[:.\-]\s*(.{40,400})", txt, re.I)
    if m:
        return m.group(2).strip()[:300]
    sentences = re.split(r"(?<=[.!?])\s+", txt)
    for s in reversed(sentences[-4:]):
        if re.search(r"\b(we (show|demonstrate|report|find|conclude|provide)|these (results|findings)|"
                     r"our (results|findings|work|study)|collectively|together,|this (work|study) )", s, re.I):
            return s.strip()[:300]
    return (sentences[-1].strip()[:300] if sentences else "")


def is_review(title, pubtypes):
    pt = " ".join(pubtypes or []).lower()
    if "review" in pt or "editorial" in pt or "comment" in pt or "news" in pt:
        return True
    t = (title or "").lower()
    return bool(re.search(r"\b(a review|: a review|systematic review|meta-analysis|"
                          r"review of|perspectives on|current perspectives)\b", t))


NOTICE_RE = re.compile(
    r"^\W*(?:(?:correction|corrigendum|erratum|errata|retraction|retracted|notice of retraction|"
    r"expression of concern|editorial expression of concern|publisher correction|"
    r"author correction)\b"
    r"|(?:withdrawal|withdrawn|addendum)(?:\s+(?:notice|note))?\s*(?:[:.\-\u2013]|$))", re.I)


def is_notice(title):
    """Corrections, errata and retraction notices are not new findings."""
    return bool(NOTICE_RE.search(title or ""))


def item_id(doi, title):
    key = norm_doi(doi) or norm_title(title)
    return hashlib.sha1(key.encode("utf-8")).hexdigest()[:12]


# --------------------------------------------------------------------------
# Scoring
# --------------------------------------------------------------------------

def journal_key(journal):
    j = (journal or "").split(" : ")[0].split(": ")[0].lower().replace("&", " and ")
    j = re.sub(r"\(.*?\)", " ", j)
    j = re.sub(r"[.,;()\[\]'‚Äô]", " ", j)
    j = re.sub(r"\s+", " ", j).strip()
    return j[4:] if j.startswith("the ") else j


def journal_bonus(journal):
    j = journal_key(journal)
    if j in JOURNAL_TIER:
        return JOURNAL_TIER[j]
    for pre, bonus in JOURNAL_TIER_PREFIX.items():
        if j.startswith(pre):
            return bonus
    return 0


def is_top_journal(journal):
    return journal_bonus(journal) >= TOP_JOURNAL_MIN


_KW_RE = {}


def kw_regex(kw):
    """Whole-word match (plural tolerant) so "til" never matches "until"."""
    rx = _KW_RE.get(kw)
    if rx is None:
        rx = re.compile(r"(?<![a-z0-9])" + re.escape(kw) + r"(?:s|es)?(?![a-z0-9])")
        _KW_RE[kw] = rx
    return rx


def score_topic(topic, title, abstract, journal):
    """Return (score 0-100, matched keywords ordered by contribution)."""
    t = (title or "").lower()
    a = (abstract or "").lower()
    for neg in topic["neg"]:
        if kw_regex(neg).search(t) or kw_regex(neg).search(a):
            return 0, []
    raw = 0
    matched = []
    for kw, w in topic["kw"].items():
        rx = kw_regex(kw)
        if rx.search(t):
            raw += w * 3
            matched.append((w * 3, kw))
        elif rx.search(a):
            raw += w
            matched.append((w, kw))
    if not matched:
        return 0, []
    raw += journal_bonus(journal) * 0.6
    # Compress into 0-100.
    score = 100.0 * (1 - 2.718281828 ** (-raw / 45.0))
    matched.sort(key=lambda m: -m[0])
    return round(min(100.0, score), 1), [m[1] for m in matched]


def assign_topics(rec):
    """Set rec["kw"] to the keywords behind the best topic; return the topics."""
    out = []
    best_kw, best = [], -1
    for topic in TOPICS:
        s, kws = score_topic(topic, rec.get("t"), rec.get("a"), rec.get("j"))
        if s >= 12:
            out.append([topic["id"], s])
            if s > best:
                best, best_kw = s, kws
    out.sort(key=lambda x: -x[1])
    rec["kw"] = best_kw[:4]
    return out


# --------------------------------------------------------------------------
# Literature sources
# --------------------------------------------------------------------------

EPMC_URL = "https://www.ebi.ac.uk/europepmc/webservices/rest/search"


def epmc_affiliations(result):
    affs = []
    for au in (result.get("authorList") or {}).get("author", []) or []:
        det = (au.get("authorAffiliationDetailsList") or {}).get("authorAffiliation", []) or []
        for a in det:
            v = clean_text(a.get("affiliation"))
            if v:
                affs.append(v)
    top = clean_text(result.get("affiliation"))
    if top:
        affs.append(top)
    # Deduplicate, keep order, cap.
    seen, out = set(), []
    for a in affs:
        k = a.lower()[:80]
        if k not in seen:
            seen.add(k)
            out.append(a)
    return out[:6]


def fetch_epmc_topic(topic):
    """Europe PMC search for one topic across the rolling window."""
    query = "%s AND (FIRST_IDATE:[%s TO %s])" % (topic["epmc"], d(WINDOW_START), d(TODAY))
    out = []
    cursor = "*"
    for _ in range(6):  # up to 600 records per topic
        r = http_get(EPMC_URL, params={
            "query": query, "format": "json", "resultType": "core",
            "pageSize": 100, "cursorMark": cursor, "sort": "P_PDATE_D desc",
        })
        j = r.json()
        results = (j.get("resultList") or {}).get("result", []) or []
        for x in results:
            title = clean_text(x.get("title"))
            if not title:
                continue
            doi = norm_doi(x.get("doi"))
            dt = parse_date(x.get("firstIndexDate"), x.get("firstPublicationDate"),
                            x.get("electronicPublicationDate"))
            if not dt or dt < WINDOW_START or dt > TODAY + timedelta(days=2):
                continue
            jinfo = (x.get("journalInfo") or {}).get("journal") or {}
            journal = tidy_journal(jinfo.get("title") or jinfo.get("medlineAbbreviation") or "")
            src = x.get("source") or ""
            preprint = src == "PPR"
            if preprint and not journal:
                journal = "Preprint"
            pubtypes = (x.get("pubTypeList") or {}).get("pubType") or []
            url = ""
            if doi:
                url = "https://doi.org/" + doi
            elif x.get("pmid"):
                url = "https://pubmed.ncbi.nlm.nih.gov/%s/" % x["pmid"]
            out.append({
                "t": title,
                "a": clean_text(x.get("abstractText"))[:ABSTRACT_RAW],
                "j": journal,
                "d": d(dt),
                "doi": doi,
                "u": url,
                "au": clean_text(x.get("authorString"))[:220],
                "pp": 1 if preprint else 0,
                "rv": 1 if is_review(title, pubtypes) else 0,
                "cc": int(x.get("citedByCount") or 0),
                "oa": 1 if x.get("isOpenAccess") == "Y" else 0,
                "pmc": clean_text(x.get("pmcid")) if x.get("inPMC") == "Y" or x.get("pmcid") else "",
                "aff": epmc_affiliations(x),
                "src": "epmc",
            })
        cursor = j.get("nextCursorMark")
        if not cursor or len(results) < 100:
            break
        time.sleep(0.3)
    return out


def fetch_pubmed_topic(topic):
    """PubMed E-utilities: catches records indexed before Europe PMC syncs."""
    base = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/"
    common = {"db": "pubmed", "retmode": "json"}
    if NCBI_API_KEY:
        common["api_key"] = NCBI_API_KEY
    params = dict(common)
    params.update({"term": topic["pubmed"], "retmax": 120, "sort": "date",
                   "datetype": "edat", "reldate": 14})
    r = http_get(base + "esearch.fcgi", params=params)
    ids = (r.json().get("esearchresult") or {}).get("idlist") or []
    if not ids:
        return []
    time.sleep(0.4)
    fparams = {"db": "pubmed", "retmode": "xml", "id": ",".join(ids)}
    if NCBI_API_KEY:
        fparams["api_key"] = NCBI_API_KEY
    r = http_get(base + "efetch.fcgi", params=fparams)
    return parse_pubmed_xml(r.content)


def parse_pubmed_xml(blob):
    import xml.etree.ElementTree as ET
    out = []
    try:
        root = ET.fromstring(blob)
    except Exception:
        return out
    for art in root.iter("PubmedArticle"):
        title = clean_text("".join(art.find("./MedlineCitation/Article/ArticleTitle").itertext())
                           if art.find("./MedlineCitation/Article/ArticleTitle") is not None else "")
        if not title:
            continue
        abstract = " ".join(clean_text("".join(e.itertext()))
                            for e in art.findall("./MedlineCitation/Article/Abstract/AbstractText"))
        journal = tidy_journal(art.findtext("./MedlineCitation/Article/Journal/Title") or
                               art.findtext("./MedlineCitation/Article/Journal/ISOAbbreviation") or "")
        pmid = art.findtext("./MedlineCitation/PMID") or ""
        doi = ""
        # Only the article's own id list - ".//ArticleId" would also match the
        # DOIs of every cited reference.
        for aid in art.findall("./PubmedData/ArticleIdList/ArticleId"):
            if aid.get("IdType") == "doi":
                doi = norm_doi(aid.text)
                break
        if not doi:
            for eid in art.findall("./MedlineCitation/Article/ELocationID"):
                if eid.get("EIdType") == "doi":
                    doi = norm_doi(eid.text)
                    break
        dt = None
        for path in ("./PubmedData/History/PubMedPubDate[@PubStatus='entrez']", "./PubmedData/History/PubMedPubDate[@PubStatus='pubmed']"):
            node = art.find(path)
            if node is not None:
                y, m, dd = node.findtext("Year"), node.findtext("Month"), node.findtext("Day")
                if y:
                    try:
                        dt = datetime(int(y), int(m or 1), int(dd or 1)).date()
                        break
                    except ValueError:
                        pass
        if not dt or dt < WINDOW_START or dt > TODAY + timedelta(days=2):
            continue
        pubtypes = [clean_text(p.text) for p in art.findall("./MedlineCitation/Article/PublicationTypeList/PublicationType")]
        authors = []
        for a in art.findall("./MedlineCitation/Article/AuthorList/Author")[:12]:
            ln, ini = a.findtext("LastName"), a.findtext("Initials")
            if ln:
                authors.append("%s %s" % (ln, ini or ""))
        affs = [clean_text(x.text) for x in art.findall("./MedlineCitation/Article/AuthorList/Author/AffiliationInfo/Affiliation")]
        out.append({
            "t": title,
            "a": clean_text(abstract)[:ABSTRACT_RAW],
            "j": journal,
            "d": d(dt),
            "doi": doi,
            "u": ("https://doi.org/" + doi) if doi
                 else ("https://pubmed.ncbi.nlm.nih.gov/%s/" % pmid if pmid else ""),
            "au": ", ".join(authors)[:220],
            "pp": 0,
            "rv": 1 if is_review(title, pubtypes) else 0,
            "cc": 0,
            "oa": 0,
            "aff": [a for a in affs if a][:6],
            "src": "pubmed",
        })
    return out


def fetch_preprint_server(server):
    """bioRxiv / medRxiv details API for the most recent days."""
    start = TODAY - timedelta(days=PREPRINT_SCAN_DAYS)
    out = []
    cursor = 0
    base = "https://api.biorxiv.org/details/%s/%s/%s/" % (server, d(start), d(TODAY))
    for _ in range(140):
        r = http_get(base + str(cursor), tries=2, timeout=40)
        j = r.json()
        coll = j.get("collection") or []
        if not coll:
            break
        for x in coll:
            title = clean_text(x.get("title"))
            if not title:
                continue
            dt = parse_date(x.get("date"))
            if not dt or dt < WINDOW_START:
                continue
            doi = norm_doi(x.get("doi"))
            authors = clean_text(x.get("authors") or "").replace(";", ",")
            out.append({
                "t": title,
                "a": clean_text(x.get("abstract"))[:ABSTRACT_RAW],
                "j": "bioRxiv" if server == "biorxiv" else "medRxiv",
                "d": d(dt),
                "doi": doi,
                "u": ("https://doi.org/" + doi) if doi else "",
                "au": authors[:220],
                "pp": 1,
                "rv": 0,
                "cc": 0,
                "oa": 1,
                "aff": [clean_text(x.get("author_corresponding_institution"))] if
                       x.get("author_corresponding_institution") else [],
                "src": "preprint",
            })
        msgs = j.get("messages") or [{}]
        total = int(msgs[0].get("total") or 0)
        cursor += len(coll)
        if cursor >= total:
            break
        time.sleep(0.25)
    return out


def fetch_journal_feed(name, url):
    r = http_get(url, tries=2, timeout=40)
    parsed = feedparser.parse(r.content)
    out = []
    for e in parsed.entries[:120]:
        title = clean_text(e.get("title"))
        if not title:
            continue
        dt = parse_date(e.get("published_parsed"), e.get("updated_parsed"),
                        e.get("prism_coverdate"), e.get("prism_publicationdate"))
        if not dt:
            continue
        if dt < WINDOW_START or dt > TODAY + timedelta(days=5):
            continue
        doi = norm_doi(e.get("prism_doi") or e.get("dc_identifier") or "")
        summary = e.get("summary") or ""
        if not summary and e.get("content"):
            summary = e["content"][0].get("value", "")
        summary = clean_text(summary)
        # ScienceDirect feeds lead with "Publication date ... Source ... Author(s) ...".
        m = re.match(r"^Publication date:.*?Author\(s\):\s*(.*)$", summary, re.S)
        if m:
            summary = m.group(1).strip() if len(m.group(1)) > 220 else ""
        link = safe_url(e.get("link") or (("https://doi.org/" + doi) if doi else ""))
        authors = clean_text(e.get("author") or "")
        out.append({
            "t": title,
            "a": summary[:ABSTRACT_RAW],
            "j": name,
            "d": d(dt),
            "doi": doi,
            "u": link or (("https://doi.org/" + doi) if doi else ""),
            "au": authors[:220],
            "pp": 0,
            "rv": 1 if is_review(title, [e.get("prism_section", "")]) else 0,
            "cc": 0,
            "oa": 0,
            "aff": [],
            "src": "journal",
        })
    return out


# --------------------------------------------------------------------------
# Merge + enrich
# --------------------------------------------------------------------------

SOURCE_RANK = {"epmc": 4, "pubmed": 3, "preprint": 2, "journal": 1}


def merge_into(keep, other):
    """Fold `other` into `keep` in place, preferring the richer values."""
    if len(other.get("a") or "") > len(keep.get("a") or ""):
        keep["a"] = other["a"]
    if SOURCE_RANK.get(other.get("src"), 0) > SOURCE_RANK.get(keep.get("src"), 0):
        keep["src"] = other["src"]
        if other.get("j"):
            keep["j"] = other["j"]
    for f in ("j", "doi", "u", "au", "pmc"):
        if not keep.get(f) and other.get(f):
            keep[f] = other[f]
    if len(other.get("aff") or []) > len(keep.get("aff") or []):
        keep["aff"] = other["aff"]
    keep["pp"] = min(keep.get("pp", 0), other.get("pp", 0))
    keep["rv"] = max(keep.get("rv", 0), other.get("rv", 0))
    keep["oa"] = max(keep.get("oa", 0), other.get("oa", 0))
    keep["cc"] = max(keep.get("cc", 0), other.get("cc", 0))
    # Earliest date wins: that is when the paper first appeared.
    if other.get("d") and other["d"] < keep.get("d", "9999-99-99"):
        keep["d"] = other["d"]


def merge_records(records):
    index = {}
    order = []
    for rec in records:
        doi = norm_doi(rec.get("doi"))
        nt = norm_title(rec.get("t"))
        keys = []
        if doi:
            keys.append("doi:" + doi)
        if len(nt) >= 25:
            keys.append("ttl:" + nt)
        if not keys:
            continue
        found = None
        for k in keys:
            if k in index:
                found = index[k]
                break
        if found is None:
            order.append(rec)
            for k in keys:
                index[k] = rec
        else:
            merge_into(found, rec)
            for k in keys:
                index.setdefault(k, found)
    return order


def fetch_tldrs(items):
    """Semantic Scholar TLDRs for the strongest items (free batch endpoint)."""
    cache_path = os.path.join(DATA_DIR, "tldr_cache.json")
    try:
        with open(cache_path, "r", encoding="utf-8") as fh:
            cache = json.load(fh)
    except Exception:
        cache = {}

    wanted = [it for it in items if it.get("doi") and it["doi"] not in cache]
    wanted.sort(key=lambda it: -(it.get("tp") or [["", 0]])[0][1])
    wanted = wanted[:400]
    headers = {"x-api-key": S2_API_KEY} if S2_API_KEY else {}
    got = 0
    errors = 0
    for i in range(0, len(wanted), 100):
        chunk = wanted[i:i + 100]
        ids = ["DOI:" + it["doi"] for it in chunk]
        try:
            r = SESSION.post("https://api.semanticscholar.org/graph/v1/paper/batch",
                             params={"fields": "externalIds,tldr"},
                             json={"ids": ids}, headers=headers, timeout=HTTP_TIMEOUT)
            if r.status_code != 200:
                errors += 1
                time.sleep(5)
                if errors >= 3:
                    break
                continue
            for it, res in zip(chunk, r.json()):
                text = ((res or {}).get("tldr") or {}).get("text") or ""
                cache[it["doi"]] = clean_text(text)[:300]
                if text:
                    got += 1
        except Exception:
            errors += 1
            if errors >= 3:
                break
        time.sleep(1.5)

    for it in items:
        tl = cache.get(it.get("doi") or "")
        if tl:
            it["s"] = tl
            it["sk"] = "tldr"

    # Keep the cache bounded.
    if len(cache) > 12000:
        keep = {it["doi"]: cache[it["doi"]] for it in items if it.get("doi") in cache}
        cache = keep
    try:
        with open(cache_path, "w", encoding="utf-8") as fh:
            json.dump(cache, fh, ensure_ascii=False, separators=(",", ":"))
    except Exception:
        pass
    return got


def build_literature(prev):
    """Run every literature source, merge, score and return the payload."""
    prev_items = (prev or {}).get("items") or []
    prev_by_src = {}
    for it in prev_items:
        prev_by_src.setdefault(it.get("src", "?"), []).append(it)

    tasks = []
    with ThreadPoolExecutor(max_workers=MAX_WORKERS) as ex:
        for topic in TOPICS:
            tasks.append((("epmc:" + topic["id"]), "epmc",
                          ex.submit(fetch_epmc_topic, topic)))
        for server in ("biorxiv", "medrxiv"):
            tasks.append(("preprints:" + server, "preprint",
                          ex.submit(fetch_preprint_server, server)))
        for name, url in JOURNAL_FEEDS:
            tasks.append(("journal:" + name, "journal",
                          ex.submit(fetch_journal_feed, name, url)))

        collected = []
        failed_srcs = set()
        for label, src, fut in tasks:
            try:
                got = fut.result()
                collected.extend(got)
                record(label, True, len(got))
            except Exception as e:
                record(label, False, 0, "%s: %s" % (type(e).__name__, e))
                failed_srcs.add(src)

    # PubMed runs serially - NCBI asks for <=3 requests/second without a key.
    pubmed_fail = 0
    for topic in TOPICS:
        label = "pubmed:" + topic["id"]
        try:
            got = fetch_pubmed_topic(topic)
            collected.extend(got)
            record(label, True, len(got))
        except Exception as e:
            record(label, False, 0, "%s: %s" % (type(e).__name__, e))
            pubmed_fail += 1
        time.sleep(0.5)
    if pubmed_fail == len(TOPICS):
        failed_srcs.add("pubmed")

    # Carry forward previous records for any source family that failed outright.
    carried = 0
    for src in failed_srcs:
        old = prev_by_src.get(src) or []
        for it in old:
            dt = parse_date(it.get("d"))
            if dt and dt >= WINDOW_START:
                collected.append(it)
                carried += 1

    merged = merge_records(collected)

    items = []
    notices = 0
    for rec in merged:
        rec.pop("_key", None)
        if is_notice(rec.get("t")):
            notices += 1
            continue
        tp = assign_topics(rec)
        if not tp:
            continue
        rec["tp"] = tp
        rec["id"] = item_id(rec.get("doi"), rec.get("t"))
        rec["s"] = conclusion_from_abstract(rec.get("a"))
        rec["sk"] = "concl" if rec["s"] else ""
        rec["tj"] = 1 if is_top_journal(rec.get("j")) else 0
        rec["a"] = trim_abstract(rec.get("a"))
        rec["aff"] = [a[:160] for a in (rec.get("aff") or [])[:4]]
        rec["u"] = safe_url(rec.get("u"))
        items.append(rec)

    # Activity per topic, computed before the per-topic cap so the counts are
    # true volumes: a 60-day daily series plus this week vs last week.
    stats = {}
    for tid in ["all"] + TOPIC_IDS:
        daily = [0] * (WINDOW_DAYS + 1)
        for it in items:
            if tid != "all" and not any(p[0] == tid for p in it["tp"]):
                continue
            dt = parse_date(it.get("d"))
            if not dt:
                continue
            idx = (dt - WINDOW_START).days
            if 0 <= idx <= WINDOW_DAYS:
                daily[idx] += 1
        stats[tid] = {"daily": daily, "week": sum(daily[-7:]),
                      "prev_week": sum(daily[-14:-7]), "total": sum(daily)}

    # Cap the broad topics by score (featured topics keep everything), keeping
    # the union. The site says when a topic is showing its top-ranked subset.
    keep_ids = set()
    for t in TOPICS:
        tid = t["id"]
        cap = MAX_ITEMS_FEATURED if t["featured"] else MAX_ITEMS_PER_TOPIC
        in_topic = [it for it in items if any(p[0] == tid for p in it["tp"])]
        in_topic.sort(key=lambda it: -next(p[1] for p in it["tp"] if p[0] == tid))
        for it in in_topic[:cap]:
            keep_ids.add(it["id"])
    items = [it for it in items if it["id"] in keep_ids]
    items.sort(key=lambda it: (it["d"], it["tp"][0][1]), reverse=True)

    tldr_count = 0
    try:
        tldr_count = fetch_tldrs(items)
        record("semanticscholar", True, tldr_count,
               "TLDRs added (coverage is sparse for brand-new papers)")
    except Exception as e:
        record("semanticscholar", False, 0, "%s: %s" % (type(e).__name__, e))

    # Trim affiliations out of the published payload - they are only needed for
    # the company radar, which is computed below.
    affs_by_id = {it["id"]: it.get("aff") or [] for it in items}
    for it in items:
        it.pop("aff", None)

    payload = {
        "generated": NOW.isoformat(timespec="seconds"),
        "window_days": WINDOW_DAYS,
        "window_start": d(WINDOW_START),
        "topics": [{"id": t["id"], "name": t["name"], "blurb": t["blurb"],
                    "icon": t.get("icon", ""), "featured": bool(t["featured"])}
                   for t in TOPICS],
        "stats": stats,
        "items": items,
    }
    record("literature", len(items) > 0, len(items),
           "%d papers, %d carried forward, %d correction notices dropped"
           % (len(items), carried, notices), carried)
    return payload, affs_by_id


# --------------------------------------------------------------------------
# Clinical trials
# --------------------------------------------------------------------------

CT_FIELDS = ("NCTId,BriefTitle,OverallStatus,Phase,LeadSponsorName,LeadSponsorClass,"
             "Condition,ConditionMeshTerm,ConditionAncestorTerm,InterventionName,InterventionType,"
             "StudyType,LastUpdatePostDate,"
             "StartDate,PrimaryCompletionDate,EnrollmentCount,LocationCountry,BriefSummary")


PHASE_LABEL = {"EARLY_PHASE1": "Early Phase 1", "PHASE1": "Phase 1", "PHASE2": "Phase 2",
               "PHASE3": "Phase 3", "PHASE4": "Phase 4", "NA": "N/A"}
PHASE_NUM = {"EARLY_PHASE1": 0.5, "PHASE1": 1, "PHASE2": 2, "PHASE3": 3, "PHASE4": 4, "NA": 0}


def phase_number(phases):
    """Most advanced phase as a number; combined phases sit halfway (1/2 -> 1.5)."""
    nums = sorted(PHASE_NUM.get(p, 0) for p in phases or [])
    if not nums:
        return 0
    if len(nums) >= 2 and nums[-1] - nums[-2] == 1 and nums[-2] >= 1:
        return nums[-1] - 0.5
    return nums[-1]


def fetch_trials_query(label, term, topic_id, field="query.term", pages=3, watch=""):
    since = d(TODAY - timedelta(days=TRIAL_DAYS))
    params = {
        field: term,
        "filter.advanced": "AREA[LastUpdatePostDate]RANGE[%s,MAX]" % since,
        "pageSize": 100,
        "fields": CT_FIELDS,
        "countTotal": "true",
        "sort": "LastUpdatePostDate:desc",
    }
    studies = []
    token = None
    for _ in range(pages):   # up to 100 studies per page
        p = dict(params)
        if token:
            p["pageToken"] = token
        r = http_get("https://clinicaltrials.gov/api/v2/studies", params=p)
        j = r.json()
        batch = j.get("studies", [])
        studies.extend(batch)
        token = j.get("nextPageToken")
        if not token or not batch:
            break
        time.sleep(0.3)

    out = []
    for s in studies:
        ps = s.get("protocolSection") or {}
        ident = ps.get("identificationModule") or {}
        status = ps.get("statusModule") or {}
        design = ps.get("designModule") or {}
        spons = (ps.get("sponsorCollaboratorsModule") or {}).get("leadSponsor") or {}
        cond = (ps.get("conditionsModule") or {}).get("conditions") or []
        arms = [a for a in ((ps.get("armsInterventionsModule") or {}).get("interventions") or []) if a.get("name")][:4]
        cbm = (s.get("derivedSection") or {}).get("conditionBrowseModule") or {}
        mesh = [clean_text(m.get("term")) for m in (cbm.get("meshes") or []) if m.get("term")][:6]
        anc = [clean_text(m.get("term")) for m in (cbm.get("ancestors") or []) if m.get("term")][:8]
        loc = (ps.get("contactsLocationsModule") or {}).get("locations") or []
        nct = ident.get("nctId")
        if not nct:
            continue
        phases = design.get("phases") or []
        out.append({
            "nct": nct,
            "t": clean_text(ident.get("briefTitle"))[:260],
            "st": clean_text(status.get("overallStatus")).replace("_", " ").title(),
            "ph": " / ".join(PHASE_LABEL.get(p, p.title()) for p in phases
                             if PHASE_LABEL.get(p) != "N/A") or "N/A",
            "pn": phase_number(phases),
            "sp": clean_text(spons.get("name"))[:120],
            "spc": spons.get("class") or "",
            "c": [clean_text(c)[:70] for c in cond[:4]],
            "iv": [clean_text(a.get("name"))[:70] for a in arms],
            # intervention type per name: DRUG, BIOLOGICAL, GENETIC, PROCEDURE, DEVICE...
            "ivt": [(a.get("type") or "").upper() for a in arms],
            # standard MeSH vocabulary for the conditions, and their broader parents
            "cm": mesh,
            "ca": anc,
            "up": clean_text((status.get("lastUpdatePostDateStruct") or {}).get("date")),
            "sd": clean_text((status.get("startDateStruct") or {}).get("date")),
            "n": (design.get("enrollmentInfo") or {}).get("count") or 0,
            "co": sorted({clean_text(l.get("country")) for l in loc if l.get("country")})[:5],
            "sum": clean_text((ps.get("descriptionModule") or {}).get("briefSummary"))[:400],
            "q": label,
            "tp": topic_id,
            "w": watch,
            "u": "https://clinicaltrials.gov/study/" + nct,
        })
    return out


def build_trials(prev):
    prev_items = (prev or {}).get("items") or []
    collected, failed = [], 0
    with ThreadPoolExecutor(max_workers=4) as ex:
        futs = {ex.submit(fetch_trials_query, lab, term, tid): lab
                for lab, term, tid in TRIAL_QUERIES}
        # Watchlist companies get their own sponsor/collaborator search, so the
        # radar sees their trials even outside the topic queries.
        for name in WATCHLIST:
            term = " OR ".join([name] + WATCHLIST_ALIASES.get(name, []))
            futs[ex.submit(fetch_trials_query, "watch", term, None,
                           "query.spons", 1, name)] = "watch:" + name
        for fut in as_completed(futs):
            lab = futs[fut]
            try:
                got = fut.result()
                collected.extend(got)
                record("trials:" + lab, True, len(got))
            except Exception as e:
                record("trials:" + lab, False, 0, "%s: %s" % (type(e).__name__, e))
                failed += 1

    carried = 0
    if failed >= len(TRIAL_QUERIES) and prev_items:
        collected = list(prev_items)
        carried = len(prev_items)

    by_nct = {}
    for t in collected:
        cur = by_nct.get(t["nct"])
        if cur is None:
            q, tp = t.pop("q", None), t.pop("tp", None)
            t["qs"] = [q] if q else t.get("qs", [])
            t["tps"] = [tp] if tp else t.get("tps", [])
            if not t.get("w"):
                t.pop("w", None)
            by_nct[t["nct"]] = t
        else:
            q = t.pop("q", None)
            tp = t.pop("tp", None)
            if q and q not in cur["qs"]:
                cur["qs"].append(q)
            if tp and tp not in cur["tps"]:
                cur["tps"].append(tp)
            if t.get("w") and not cur.get("w"):
                cur["w"] = t["w"]
    items = sorted(by_nct.values(), key=lambda t: t.get("up") or "", reverse=True)
    payload = {"generated": NOW.isoformat(timespec="seconds"),
               "days": TRIAL_DAYS, "items": items}
    record("trials", len(items) > 0, len(items),
           "%d trials, %d carried forward" % (len(items), carried), carried)
    return payload


# --------------------------------------------------------------------------
# News + deals
# --------------------------------------------------------------------------

AMOUNT_RE = re.compile(
    r"(?:US)?\$\s?([0-9][0-9,]*(?:\.[0-9]+)?)\s*(billion|bn|million|mn|m\b|b\b)?",
    re.I)
EUR_RE = re.compile(r"‚Ç¨\s?([0-9][0-9,]*(?:\.[0-9]+)?)\s*(billion|million|bn|mn|m\b|b\b)?", re.I)


def parse_amount(text):
    """Return USD millions, or None."""
    for rx, mult in ((AMOUNT_RE, 1.0), (EUR_RE, 1.08)):
        m = rx.search(text or "")
        if not m:
            continue
        try:
            val = float(m.group(1).replace(",", ""))
        except ValueError:
            continue
        unit = (m.group(2) or "").lower()
        if unit.startswith("b"):
            val *= 1000.0
        elif unit.startswith("m"):
            pass
        elif val > 1000000:        # raw dollars
            val = val / 1000000.0
        elif val >= 1000:          # e.g. "$500,000" -> 0.5M
            val = val / 1000000.0
        else:
            continue               # bare "$5" with no unit: ignore
        val *= mult
        if 0.05 <= val <= 50000:
            return round(val, 2)
    return None


MNA_RE = re.compile(
    r"\b(acquires?|acquisition of|to acquire|buys|to buy|buying|merges with|"
    r"merger with|takeover of|snaps up|scoops up|picks up .{0,25} for \$)\b", re.I)
FIN_RE = re.compile(
    r"(\bseries [a-h]\b|\bseed round\b|\bpre-?seed\b|\braises?\b|\braised\b|\bnets \$|"
    r"\blands \$|\bsecures \$|\bcloses .{0,20}\$|\bbags \$|\bhauls? in \$|\bipo\b|"
    r"\bgoes public\b|\boversubscribed\b|\bcrossover round\b|\bfunding round\b|"
    r"\b(launches|debuts|emerges|exits stealth) with \$)", re.I)
PARTNER_RE = re.compile(
    r"(\bpartners? with\b|\bpartnership with\b|\bteams up with\b|\bcollaborat\w+ with\b|"
    r"\blicenses?\b|\blicensing (deal|agreement|pact)\b|\boption (to license|agreement)\b|"
    r"\bstrikes? .{0,25}(deal|pact)\b|\binks? .{0,25}(deal|pact|agreement)\b|"
    r"\balliance with\b|\bbets? up to \$|\bpays? .{0,20}\$.{0,25}(for rights|to license)\b)", re.I)


# "raises questions / hopes / concerns" is not a financing.
RAISES_FIGURATIVE_RE = re.compile(
    r"\brais(?:es|ed|ing)\s+(?:new\s+|more\s+|serious\s+|fresh\s+|big\s+)?"
    r"(?:questions?|hopes?|concerns?|eyebrows|doubts?|alarms?|awareness|the bar|"
    r"stakes|fears?|red flags?|retinal|sensitivity|levels?|risks?|expectations)\b", re.I)
# Headlines that slip in through ticker clashes (e.g. an energy company whose
# ticker is AAV) rather than biotech deals.
NON_BIOTECH_RE = re.compile(
    r"\b(energy|oil|gas|petroleum|mining|minerals|bancorp|bank|reit|insurance|"
    r"real estate|utilities)\b", re.I)


def classify_deal(title):
    """Classify from the headline only - summaries produce too many false hits."""
    t = clean_text(title)
    if re.search(r"\bacquisition corp", t, re.I):
        return ""   # SPAC filings, not deals
    if NON_BIOTECH_RE.search(t):
        return ""
    if MNA_RE.search(t) or re.search(r"\bacquisition\b", t, re.I):
        return "M&A"
    if FIN_RE.search(t):
        # A bare "raises" needs a dollar figure or a round name to count.
        bare = re.sub(r"\brais(?:es|ed|e)\b", "", t, flags=re.I)
        if RAISES_FIGURATIVE_RE.search(t) and not parse_amount(t):
            return ""
        if FIN_RE.search(bare) or parse_amount(t):
            return "Financing"
        return ""
    if PARTNER_RE.search(t):
        return "Partnership"
    return ""


def parse_round(text):
    t = (text or "").lower()
    for rx, fn in ROUND_PATTERNS:
        m = re.search(rx, t)
        if m:
            return fn(m)
    return ""


DEAL_VERBS = (
    "raises|raised|lands|secures|nabs|closes|announces|bags|scores|hauls|nets|"
    "acquires|to acquire|buys|to buy|merges|partners|teams up|licenses|unveils|"
    "wins|launches|emerges|exits stealth|debuts|files|bets|inks|strikes|picks up|"
    "snaps up|scoops up|collaborates|signs|enters|expands|gets|adds")

TRAILING_NOISE = re.compile(
    r"\s+(?:" + DEAL_VERBS + r"|and|with|for|in|on|to|the|a|its|has|is|now|"
    r"stealth|inc|news|report|exclusive)$", re.I)


def guess_company(title):
    """Pull the most likely company name out of a headline."""
    t = clean_text(title)
    t = re.sub(r"\s+[-|]\s+[^-|]{2,40}$", "", t)   # trailing " - Source"
    t = re.sub(r"^[^:]{0,40}:\s+", "", t)          # leading "Exclusive: "
    # Prefer the capitalised run that sits right before a deal verb.
    m = re.search(r"\b((?:[A-Z][\w&.'‚Äô\-]*\s?){1,4}?)\s+(?i:" + DEAL_VERBS + r")\b", t)
    cand = m.group(1).strip() if m else ""
    if not cand:
        m = re.match(r"^((?:[A-Z][\w&.'‚Äô\-]*\s?){1,4})", t)
        cand = m.group(1).strip() if m else ""
    cand = re.sub(r"[,:;.‚Äô']+$", "", cand).strip()
    for _ in range(3):
        new = TRAILING_NOISE.sub("", cand).strip()
        if new == cand:
            break
        cand = new
    words = [w for w in cand.split() if w]
    if not words:
        return ""
    while words and words[0].lower() in ("the", "a", "an", "new", "how", "why", "this"):
        words.pop(0)
    cand = " ".join(words)
    if len(cand) < 3 or len(cand) > 48 or not words:
        return ""
    if all(w.lower() in COMPANY_STOPWORDS for w in words):
        return ""
    if cand.isupper() and len(cand) <= 3:
        return ""
    return cand


def feed_entries(url, limit=80):
    r = http_get(url, tries=2, timeout=40)
    return feedparser.parse(r.content).entries[:limit]


def fetch_news_feed(name, url):
    out = []
    for e in feed_entries(url):
        title = clean_text(e.get("title"))
        if not title:
            continue
        dt = parse_date(e.get("published_parsed"), e.get("updated_parsed"))
        if not dt or dt < TODAY - timedelta(days=NEWS_DAYS) or dt > TODAY + timedelta(days=2):
            continue
        summary = clean_text(e.get("summary"))[:320]
        link = safe_url(e.get("link"))
        if not link:
            continue
        kind = classify_deal(title)
        blob = title + " " + summary
        out.append({
            "t": title[:240], "d": d(dt), "u": link, "src": name,
            "sum": summary, "k": kind,
            "co": guess_company(title) if kind else "",
            "rd": parse_round(blob) if kind == "Financing" else "",
            "amt": parse_amount(blob) if kind else None,
        })
    return out


def google_news(query, limit=100):
    url = ("https://news.google.com/rss/search?q=" + urllib.parse.quote(query) +
           "&hl=en-US&gl=US&ceid=US:en")
    out = []
    for e in feed_entries(url, limit):
        title = clean_text(e.get("title"))
        if not title:
            continue
        dt = parse_date(e.get("published_parsed"))
        if not dt:
            continue
        src = ""
        if isinstance(e.get("source"), dict):
            src = clean_text(e["source"].get("title"))
        elif e.get("source"):
            src = clean_text(getattr(e["source"], "title", ""))
        title = re.sub(r"\s+-\s+" + re.escape(src) + r"$", "", title) if src else title
        link = safe_url(e.get("link"))
        if not link:
            continue
        kind = classify_deal(title)
        out.append({
            "t": title[:240], "d": d(dt), "u": link,
            "src": src or "Google News", "sum": "", "k": kind,
            "co": guess_company(title) if kind else "",
            "rd": parse_round(title) if kind == "Financing" else "",
            "amt": parse_amount(title) if kind else None,
        })
    return out


# Ticker pages, quote widgets and filing stubs that Google News returns for company names.
# They say nothing new, so they never reach the page.
QUOTE_NOISE = re.compile(
    r"\b(stock|share)\s+(price|chart|quote|forecast)s?\b|\bprice,?\s+news\b|\bquote\s+(and|&)\s+history\b"
    r"|\((nasdaq|nyse|otc)\s*:\s*[a-z.]+\)\s*(stock|share)\b|\bshort interest\b|\bstocks? moving\b|\bpenny stock"
    r"|^form \w+(/a)? .* by investing\.com", re.I)


def build_news(prev):
    prev_items = (prev or {}).get("items") or []
    collected, ok_any = [], False

    with ThreadPoolExecutor(max_workers=6) as ex:
        futs = {}
        for name, url in NEWS_FEEDS:
            futs[ex.submit(fetch_news_feed, name, url)] = ("news:" + name, name)
        for i, q in enumerate(GOOGLE_NEWS_QUERIES):
            futs[ex.submit(google_news, q)] = ("gnews:q%d" % (i + 1), "Google News")
        since = d(TODAY - timedelta(days=NEWS_DAYS))
        for name in WATCHLIST:
            names = " OR ".join('"%s"' % n for n in [name] + WATCHLIST_ALIASES.get(name, []))
            futs[ex.submit(google_news, "(%s) after:%s" % (names, since), 15)] = \
                ("gnews:watch:" + name, name)
        for fut in as_completed(futs):
            label, wname = futs[fut]
            try:
                got = fut.result()
                if label.startswith("gnews:watch:"):
                    for it in got:
                        it["w"] = wname
                collected.extend(got)
                ok_any = ok_any or bool(got)
                record(label, True, len(got))
            except Exception as e:
                record(label, False, 0, "%s: %s" % (type(e).__name__, e))

    # Backfill the monthly financing chart once, or whenever history is thin.
    prev_hist = (prev or {}).get("history") or []
    history = list(prev_hist)
    if len(history) < DEAL_BACKFILL_MONTHS:
        try:
            history = backfill_deal_history()
            record("deal_backfill", True, len(history), "monthly financing backfill")
        except Exception as e:
            record("deal_backfill", False, 0, "%s: %s" % (type(e).__name__, e))
            history = prev_hist

    carried = 0
    if not ok_any and prev_items:
        collected = list(prev_items)
        carried = len(prev_items)

    # Merge previous items so the window is a true rolling 60 days.
    collected.extend(prev_items)
    seen, items = set(), []
    for it in collected:
        dt = parse_date(it.get("d"))
        if not dt or dt < TODAY - timedelta(days=NEWS_DAYS):
            continue
        key = norm_title(it.get("t"))[:80]
        if not key or key in seen or QUOTE_NOISE.search(it.get("t") or ""):
            continue
        seen.add(key)
        it["u"] = safe_url(it.get("u"))
        if not it["u"]:
            continue
        items.append(it)
    # Re-classify every story (stored ones too) so classifier fixes apply to
    # the whole 60-day window, not just new headlines.
    for it in items:
        kind = classify_deal(it.get("t"))
        if kind == (it.get("k") or ""):
            continue    # unchanged - keep fields parsed with the summary too
        it["k"] = kind
        it["co"] = guess_company(it.get("t")) if kind else ""
        it["rd"] = parse_round(it.get("t")) if kind == "Financing" else ""
        it["amt"] = parse_amount(it.get("t")) if kind else None

    # Flag any story that names a watchlist company, whichever query found it.
    for it in items:
        blob = (it.get("t", "") + " " + it.get("sum", "")).lower()
        hit = next((n for n in WATCHLIST
                    if any(a.lower() in blob for a in [n] + WATCHLIST_ALIASES.get(n, []))), "")
        if hit or it.get("w"):
            it["w"] = it.get("w") or hit
        else:
            it.pop("w", None)
    # Topic relevance, scored like papers (title x3, summary x1), so the site
    # can default to stories that touch the lab's topics.
    for it in items:
        best, best_t = 0.0, ""
        for t in TOPICS:
            sc, _ = score_topic(t, it.get("t"), it.get("sum"), "")
            if sc > best:
                best, best_t = sc, t["id"]
        it["r"] = int(round(best))
        if best >= 12:
            it["rt"] = best_t
        else:
            it.pop("rt", None)
    items.sort(key=lambda x: x["d"], reverse=True)
    items = items[:900]

    # Fold the current window's financings into the monthly history.
    month_rounds = {}
    for it in items:
        if it.get("k") == "Financing" and it.get("amt"):
            month_rounds.setdefault(it["d"][:7], []).append(it)
    hist_map = {h["m"]: h for h in history}
    for m, rounds in month_rounds.items():
        amts = distinct_rounds(rounds)
        cur = hist_map.get(m)
        total = round(sum(amts), 1)
        # Keep the larger figure: the monthly backfill search sees far more
        # rounds than the 60-day news window does.
        if cur is None or total > cur.get("usd_m", 0):
            hist_map[m] = {"m": m, "usd_m": total, "n": len(amts)}
    history = sorted(hist_map.values(), key=lambda h: h["m"])[-18:]

    payload = {"generated": NOW.isoformat(timespec="seconds"),
               "days": NEWS_DAYS, "items": items, "history": history}
    record("news", len(items) > 0, len(items),
           "%d stories, %d deals, %d carried forward"
           % (len(items), sum(1 for i in items if i.get("k")), carried), carried)
    return payload


DEAL_STOPWORDS = {
    "therapeutics", "biotech", "biotechnology", "biosciences", "bio", "pharma",
    "pharmaceuticals", "series", "raises", "raise", "million", "billion", "acquire",
    "acquires", "acquisition", "deal", "partnership", "collaboration", "financing",
    "funding", "round", "launches", "launch", "with", "from", "into", "after",
    "their", "about", "gene", "cell", "therapy", "therapies", "company", "startup",
    "biotechs", "inc", "corp", "announces", "secures", "closes", "led", "seed",
}


def deal_tokens(it):
    words = re.findall(r"\b[A-Z][A-Za-z0-9-]{3,}\b", (it.get("t") or "") + " " + (it.get("co") or ""))
    return {w.lower() for w in words if w.lower() not in DEAL_STOPWORDS}


def same_deal(a, b):
    """Two stories about one deal: same type and amount, and a shared name.

    Outlets name the same buyer differently ("BMS", "Bristol Myers"), so the
    match leans on the amount plus any distinctive capitalised word in common
    (usually the target, e.g. "Halia")."""
    if a.get("k") != b.get("k"):
        return False
    ca = re.sub(r"[^a-z0-9]", "", (a.get("co") or "").lower())
    cb = re.sub(r"[^a-z0-9]", "", (b.get("co") or "").lower())
    amt_a, amt_b = a.get("amt") or 0, b.get("amt") or 0
    if ca and ca == cb and abs(amt_a - amt_b) < 0.5:
        return True
    if not amt_a or not amt_b or abs(amt_a - amt_b) >= 0.5:
        return False
    # An identical, non-round amount within a few days is the same deal even
    # when the headlines share no name ("VectorY raises $83.5M" / "ALS gene
    # therapy biotech raises $83.5M").
    da, db = parse_date(a.get("d")), parse_date(b.get("d"))
    if (abs(amt_a - amt_b) < 0.05 and amt_a % 5 and da and db
            and abs((da - db).days) <= 3):
        return True
    return bool(deal_tokens(a) & deal_tokens(b))


def distinct_rounds(entries):
    """Financing amounts with repeat coverage of the same round removed."""
    kept = []
    for e in entries:
        if not any(same_deal(e, k) for k in kept):
            kept.append(e)
    return [k["amt"] for k in kept]


def backfill_deal_history():
    """About a year of monthly disclosed financing, via Google News date ranges."""
    months = []
    cur = TODAY.replace(day=1)
    for _ in range(DEAL_BACKFILL_MONTHS):
        nxt = (cur + timedelta(days=32)).replace(day=1)
        months.append((cur, nxt))
        cur = (cur - timedelta(days=1)).replace(day=1)
    months.reverse()

    def one(span):
        start, end = span
        q = "%s after:%s before:%s" % (GOOGLE_NEWS_BACKFILL, d(start), d(end))
        fin = [e for e in google_news(q, limit=100)
               if e.get("k") == "Financing" and e.get("amt")]
        amts = distinct_rounds(fin)
        return {"m": d(start)[:7], "usd_m": round(sum(amts), 1), "n": len(amts)}

    out = []
    with ThreadPoolExecutor(max_workers=4) as ex:
        for res in ex.map(one, months):
            out.append(res)
    return sorted(out, key=lambda h: h["m"])


# --------------------------------------------------------------------------
# Company radar
# --------------------------------------------------------------------------

def looks_academic(name):
    n = (name or "").lower()
    return any(m in n for m in ACADEMIC_MARKERS)


def looks_company(name):
    n = (name or "").strip()
    return bool(COMPANY_SUFFIX_RE.search(n) or COMPANY_WORD_RE.search(n))


def clean_company(name):
    n = clean_text(name)
    n = re.sub(r"\s*\(.*?\)\s*", " ", n)
    # ClinicalTrials.gov sponsors like "Sanofi Pasteur, a Sanofi Company".
    n = re.sub(r"\s*,?\s+an?\s+[\w\s&.'-]{2,40}\s+"
               r"(company|subsidiary|business|affiliate)\s*$", "", n, flags=re.I)
    n = re.sub(r"[,.;]+$", "", n).strip()
    n = re.sub(r"\s+", " ", n)
    return n[:70]


def company_key(name):
    n = (name or "").lower()
    n = re.sub(r"\b(inc|llc|ltd|limited|corp|corporation|gmbh|plc|co|sa|ag|nv|bv|ab|as|kk)\b\.?", "", n)
    n = re.sub(r"[^a-z0-9]+", "", n)
    return n


def affiliation_companies(aff):
    """Extract plausible company names from an affiliation string.

    A fragment has to carry a corporate suffix or a corporate word AND be free
    of academic markers; the whole affiliation is also checked, because a
    university address often sits in the same string as a company address.
    """
    whole = (aff or "").lower()
    out = []
    for part in re.split(r"[;,]", aff or ""):
        p = clean_company(part)
        if len(p) < 5 or len(p) > 60:
            continue
        if looks_academic(p):
            continue
        if not looks_company(p):
            continue
        # Reject a fragment that is really a department of the academic entity
        # named immediately around it.
        idx = whole.find(p.lower()[:30])
        if idx != -1:
            near = whole[max(0, idx - 60):idx]
            if any(m in near for m in ("university", "school of", "department", "institute")):
                continue
        out.append(p)
    return out[:2]


def build_companies(lit_payload, affs_by_id, trials_payload, news_payload):
    comps = {}

    def touch(name, source, weight, evidence=None, link=""):
        name = clean_company(name)
        key = company_key(name)
        if not key or len(key) < 3:
            return
        c = comps.setdefault(key, {
            "name": name, "score": 0.0, "trials": 0, "papers": 0, "deals": 0,
            "ev": [], "mods": {}, "last": "",
        })
        if len(name) > len(c["name"]) and not c["name"].endswith(("Inc", "Ltd")):
            pass  # keep the first reasonable spelling
        c["score"] += weight
        c[source] = c.get(source, 0) + 1
        if evidence and len(c["ev"]) < 6:
            c["ev"].append({"k": source, "t": evidence[:150], "u": safe_url(link)})

    def modality_bump(c_key, text, mult=1.0):
        c = comps.get(c_key)
        if not c:
            return
        tl = (text or "").lower()
        for kw, w in MODALITY_WEIGHTS.items():
            if kw_regex(kw).search(tl):
                c["mods"][kw] = c["mods"].get(kw, 0) + 1
                c["score"] += w * mult

    for name in WATCHLIST:
        touch(name, "pinned", 25)
        comps[company_key(name)]["pin"] = 1

    # Industry sponsors of trials (and watchlist trials, sponsor or collaborator).
    for t in trials_payload.get("items", []):
        sp = t.get("sp")
        if t.get("w"):
            sp = t["w"]
        elif (t.get("spc") or "").upper() != "INDUSTRY" or not sp or looks_academic(sp):
            continue
        touch(sp, "trials", 10, t.get("t"), t.get("u"))
        k = company_key(sp)
        blob = " ".join([t.get("t", "")] + t.get("iv", []) + t.get("c", []) + [t.get("sum", "")])
        modality_bump(k, blob, 1.0)
        if comps.get(k):
            comps[k]["maxph"] = max(comps[k].get("maxph", 0), t.get("pn") or 0)
            if (t.get("up") or "") > comps[k]["last"]:
                comps[k]["last"] = t.get("up") or ""

    # Company affiliations on papers.
    by_id = {it["id"]: it for it in lit_payload.get("items", [])}
    for pid, affs in affs_by_id.items():
        item = by_id.get(pid)
        if not item:
            continue
        for aff in affs:
            for name in affiliation_companies(aff):
                touch(name, "papers", 4, item.get("t"), item.get("u"))
                k = company_key(name)
                modality_bump(k, (item.get("t", "") + " " + item.get("a", "")), 0.4)
                if comps.get(k) and item.get("d", "") > comps[k]["last"]:
                    comps[k]["last"] = item.get("d", "")

    # Watchlist companies in the news (deals are counted below).
    for n in news_payload.get("items", []):
        if n.get("w") and not n.get("k"):
            touch(n["w"], "news", 3, n.get("t"), n.get("u"))
            k = company_key(n["w"])
            if comps.get(k) and n.get("d", "") > comps[k]["last"]:
                comps[k]["last"] = n["d"]

    # Companies named in deals.
    for n in news_payload.get("items", []):
        if not n.get("k") or not n.get("co"):
            continue
        name = n["co"]
        if looks_academic(name):
            continue
        weight = 12 if n.get("amt") else 7
        touch(name, "deals", weight, n.get("t"), n.get("u"))
        k = company_key(name)
        modality_bump(k, n.get("t", ""), 1.0)
        if comps.get(k):
            if n.get("amt"):
                comps[k]["amt"] = max(comps[k].get("amt") or 0, n["amt"])
            if n.get("d", "") > comps[k]["last"]:
                comps[k]["last"] = n["d"]

    # Fold short aliases into their longer form ("Bristol" -> "Bristol Myers").
    keys = sorted(comps, key=len)
    for short in list(keys):
        if short not in comps or len(short) < 6:
            continue
        longer = [k for k in comps
                  if k != short and k.startswith(short) and len(k) > len(short) + 2]
        if len(longer) != 1:
            continue
        tgt, src_c = comps[longer[0]], comps[short]
        if src_c.get("pin") or tgt.get("pin"):
            continue
        tgt["score"] += src_c["score"]
        for f in ("trials", "papers", "deals", "news"):
            tgt[f] = tgt.get(f, 0) + src_c.get(f, 0)
        tgt["ev"] = (tgt["ev"] + src_c["ev"])[:6]
        tgt["maxph"] = max(tgt.get("maxph", 0), src_c.get("maxph", 0))
        for m, n in src_c["mods"].items():
            tgt["mods"][m] = tgt["mods"].get(m, 0) + n
        if src_c.get("last", "") > tgt.get("last", ""):
            tgt["last"] = src_c["last"]
        if src_c.get("amt"):
            tgt["amt"] = max(tgt.get("amt") or 0, src_c["amt"])
        del comps[short]

    items = []
    for key, c in comps.items():
        signals = c.get("trials", 0) + c.get("papers", 0) + c.get("deals", 0)
        if not c.get("pin") and signals == 0:
            continue
        # Require either real modality relevance or more than one signal type.
        kinds = sum(1 for f in ("trials", "papers", "deals") if c.get(f))
        if not c.get("pin") and not c["mods"] and kinds < 2 and c.get("papers", 0) < 2:
            continue
        items.append({
            "name": c["name"],
            "score": round(c["score"], 1),
            "trials": c.get("trials", 0),
            "papers": c.get("papers", 0),
            "deals": c.get("deals", 0),
            "news": c.get("news", 0),
            "pin": c.get("pin", 0),
            "amt": c.get("amt"),
            "maxph": c.get("maxph", 0),
            "last": c.get("last", ""),
            "mods": sorted(c["mods"], key=lambda m: -c["mods"][m])[:5],
            "ev": c["ev"][:5],
        })
    items.sort(key=lambda c: (-c["pin"], -c["score"]))
    items = items[:220]
    payload = {"generated": NOW.isoformat(timespec="seconds"), "items": items}
    record("companies", len(items) > 0, len(items),
           "%d companies discovered" % len(items))
    return payload


# --------------------------------------------------------------------------
# Podcasts
# --------------------------------------------------------------------------

def fmt_duration(raw):
    if not raw:
        return ""
    raw = str(raw).strip()
    if ":" in raw:
        parts = [p for p in raw.split(":") if p.isdigit()]
        if len(parts) == 3:
            h, m, _ = (int(p) for p in parts)
            return ("%dh %02dm" % (h, m)) if h else ("%dm" % m)
        if len(parts) == 2:
            return "%dm" % int(parts[0])
        return ""
    if raw.isdigit():
        secs = int(raw)
        h, m = secs // 3600, (secs % 3600) // 60
        return ("%dh %02dm" % (h, m)) if h else ("%dm" % m)
    return ""


def fetch_podcast(show, category, url):
    r = http_get(url, tries=2, timeout=40)
    parsed = feedparser.parse(r.content)
    feed = parsed.feed or {}
    img = safe_url((feed.get("image") or {}).get("href") or "")
    meta = {"img": img, "cat": category,
            "home": safe_url(feed.get("link") or "")}
    cutoff = TODAY - timedelta(days=PODCAST_DAYS)
    out = []
    for e in parsed.entries[:60]:
        title = clean_text(e.get("title"))
        if not title:
            continue
        dt = parse_date(e.get("published_parsed"), e.get("updated_parsed"))
        if not dt or dt < cutoff or dt > TODAY + timedelta(days=2):
            continue
        link = safe_url(e.get("link"))
        if not link:
            for l in e.get("links", []):
                if l.get("rel") == "enclosure" and safe_url(l.get("href")):
                    link = safe_url(l["href"])
                    break
        if not link:
            continue
        out.append({
            "t": title[:200],
            "show": show,
            "cat": category,
            "d": d(dt),
            "dur": fmt_duration(e.get("itunes_duration")),
            "u": link,
            "sum": clean_text(e.get("summary"))[:300],
        })
        if len(out) >= MAX_EPISODES_PER_SHOW:
            break
    return out, meta


def build_podcasts(prev):
    prev_items = (prev or {}).get("items") or []
    prev_shows = (prev or {}).get("shows") or {}
    prev_by_show = {}
    for it in prev_items:
        prev_by_show.setdefault(it.get("show"), []).append(it)

    collected = []
    shows = {}
    with ThreadPoolExecutor(max_workers=MAX_WORKERS) as ex:
        futs = {ex.submit(fetch_podcast, s, c, u): s for s, c, u in PODCASTS}
        for fut in as_completed(futs):
            show = futs[fut]
            try:
                got, meta = fut.result()
                collected.extend(got)
                shows[show] = meta
                record("podcast:" + show, True, len(got))
            except Exception as e:
                record("podcast:" + show, False, 0, "%s: %s" % (type(e).__name__, e))
                if show in prev_shows:
                    shows[show] = prev_shows[show]
                for it in prev_by_show.get(show, []):
                    dt = parse_date(it.get("d"))
                    if dt and dt >= TODAY - timedelta(days=PODCAST_DAYS):
                        collected.append(it)

    seen, items = set(), []
    for it in collected:
        key = (it.get("show"), norm_title(it.get("t"))[:60])
        if key in seen:
            continue
        seen.add(key)
        items.append(it)
    items.sort(key=lambda x: x["d"], reverse=True)
    items = items[:500]
    payload = {"generated": NOW.isoformat(timespec="seconds"),
               "days": PODCAST_DAYS,
               "cats": PODCAST_CATS,
               "shows": shows,
               "items": items}
    record("podcasts", len(items) > 0, len(items), "%d episodes" % len(items))
    return payload


# --------------------------------------------------------------------------
# Main
# --------------------------------------------------------------------------

def guarded(name, fn, prev, fallback):
    try:
        return fn(prev)
    except Exception as e:
        traceback.print_exc()
        record(name, False, 0, "%s: %s" % (type(e).__name__, e))
        if prev:
            record(name + ":carry", True, len(prev.get("items") or []),
                   "kept previous data")
            return prev
        return fallback


def main():
    os.makedirs(DATA_DIR, exist_ok=True)
    t0 = time.time()
    print("Lab Literature fetch - %s" % NOW.isoformat(timespec="seconds"))

    prev_lit = load_previous("literature.json")
    # Abstracts live in their own lazily-loaded file; re-attach them so that
    # carried-forward papers are scored on their full text.
    prev_abs = load_previous("abstracts.json") or {}
    for it in (prev_lit or {}).get("items") or []:
        if not it.get("a") and prev_abs.get(it.get("id")):
            it["a"] = prev_abs[it["id"]]
    prev_trials = load_previous("trials.json")
    prev_news = load_previous("news.json")
    prev_pods = load_previous("podcasts.json")
    prev_comps = load_previous("companies.json")

    affs_by_id = {}
    try:
        lit, affs_by_id = build_literature(prev_lit)
    except Exception as e:
        traceback.print_exc()
        record("literature", False, 0, "%s: %s" % (type(e).__name__, e))
        lit = prev_lit or {"generated": NOW.isoformat(timespec="seconds"),
                           "window_days": WINDOW_DAYS,
                           "topics": [{"id": t["id"], "name": t["name"],
                                       "blurb": t["blurb"], "featured": bool(t["featured"])}
                                      for t in TOPICS],
                           "items": []}
    print("  literature: %d items (%.0fs)" % (len(lit.get("items", [])), time.time() - t0))

    trials = guarded("trials", build_trials, prev_trials,
                     {"generated": NOW.isoformat(timespec="seconds"), "days": TRIAL_DAYS, "items": []})
    print("  trials: %d items (%.0fs)" % (len(trials.get("items", [])), time.time() - t0))

    news = guarded("news", build_news, prev_news,
                   {"generated": NOW.isoformat(timespec="seconds"), "days": NEWS_DAYS,
                    "items": [], "history": []})
    print("  news: %d items (%.0fs)" % (len(news.get("items", [])), time.time() - t0))

    pods = guarded("podcasts", build_podcasts, prev_pods,
                   {"generated": NOW.isoformat(timespec="seconds"), "days": PODCAST_DAYS,
                    "cats": PODCAST_CATS, "items": []})
    print("  podcasts: %d items (%.0fs)" % (len(pods.get("items", [])), time.time() - t0))

    try:
        comps = build_companies(lit, affs_by_id, trials, news)
    except Exception as e:
        traceback.print_exc()
        record("companies", False, 0, "%s: %s" % (type(e).__name__, e))
        comps = prev_comps or {"generated": NOW.isoformat(timespec="seconds"), "items": []}
    print("  companies: %d items (%.0fs)" % (len(comps.get("items", [])), time.time() - t0))

    # Never publish an empty file over a non-empty one.
    outputs = [
        ("literature.json", lit, prev_lit),
        ("trials.json", trials, prev_trials),
        ("news.json", news, prev_news),
        ("podcasts.json", pods, prev_pods),
        ("companies.json", comps, prev_comps),
    ]
    sizes = {}
    for name, payload, prev in outputs:
        if not payload.get("items") and prev and prev.get("items"):
            payload = prev
            record(name + ":guard", True, len(prev["items"]),
                   "refused to write an empty file; kept previous")
        if name == "literature.json":
            # Split abstracts out so the first page load stays small.
            abstracts = {}
            for it in payload.get("items") or []:
                a = it.pop("a", "")
                if a:
                    abstracts[it["id"]] = a
            if abstracts:
                sizes["abstracts.json"] = write_json("abstracts.json", abstracts)
        sizes[name] = write_json(name, payload)

    ok = sum(1 for v in STATUS.values() if v["ok"])
    bad = [k for k, v in STATUS.items() if not v["ok"]]
    status = {
        "generated": NOW.isoformat(timespec="seconds"),
        "elapsed_s": round(time.time() - t0, 1),
        "sources_ok": ok,
        "sources_failed": len(bad),
        "failed": sorted(bad),
        "counts": {
            "literature": len(lit.get("items", [])),
            "trials": len(trials.get("items", [])),
            "news": len(news.get("items", [])),
            "podcasts": len(pods.get("items", [])),
            "companies": len(comps.get("items", [])),
        },
        "sizes_kb": {k: round(v / 1024.0, 1) for k, v in sizes.items()},
        "sources": STATUS,
    }
    sizes["status.json"] = write_json("status.json", status)

    total_kb = sum(sizes.values()) / 1024.0
    print("  wrote %d files, %.1f KB total, %d sources ok, %d failed (%.0fs)"
          % (len(sizes), total_kb, ok, len(bad), time.time() - t0))
    if bad:
        print("  failed sources: " + ", ".join(sorted(bad)[:12]))

    # Fail the job loudly only if essentially everything broke.
    if not lit.get("items") and not trials.get("items") and not news.get("items"):
        print("ERROR: every major source is empty", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
