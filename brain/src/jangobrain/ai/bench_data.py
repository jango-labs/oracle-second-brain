"""Synthetic gold data for benchmarking local models on Personal-Brain tasks (fictional content)."""
from __future__ import annotations

from ..ingest.models import Segment


def seg(i: int, text: str, loc: str) -> Segment:
    return Segment(id=f"s{i:04d}", kind="paragraph", text=text, locator=loc)


DOCS = {
    "bif": {
        "title": "Birds in Flight: A Field Guide",
        "segments": [
            seg(1, "For birds in flight, use continuous autofocus with a wide zone because flight paths are erratic.", "p. 1"),
            seg(2, "Back-button focus keeps tracking separate from the shutter button and avoids refocusing mid-burst.", "p. 2"),
            seg(3, "A shutter speed of 1/2000s or faster freezes the wings of small birds; herons can be shot at 1/1250s.", "p. 3"),
            seg(4, "Panning with the bird at a constant speed and releasing at 1/250s produces pleasing wing blur.", "p. 4"),
        ],
        "classify": "photography",
        "entities": ["birds in flight", "continuous autofocus", "back-button focus", "panning"],
        "fact_keywords": [["1/2000"], ["back-button"], ["1/250"], ["continuous", "wide zone"]],
        "rels": [("birds in flight", "autofocus"), ("birds in flight", "panning")],
    },
    "hotel": {
        "title": "Booking confirmation - Hotel Aurora Lisbon",
        "segments": [
            seg(1, "Your reservation at Hotel Aurora in Lisbon is confirmed. Check-in: 12 March 2027. Check-out: 15 March 2027.", "p. 1"),
            seg(2, "Guest: Jango. Room: Deluxe Double. Total paid: EUR 540. Free cancellation until 5 March 2027.", "p. 1"),
        ],
        "classify": "travel",
        "entities": ["hotel aurora", "lisbon"],
        "fact_keywords": [["12 march", "2027-03-12"], ["15 march", "2027-03-15"], ["cancellation", "5 march"]],
        "rels": [("hotel aurora", "lisbon")],
    },
    "decision": {
        "title": "Meeting notes - Brain architecture",
        "segments": [
            seg(1, "We decided to use LanceDB as the vector index because it is embedded and needs no server.", "section: Decisions"),
            seg(2, "LanceDB must stay rebuildable from the Markdown vault; the vault is the source of truth.", "section: Decisions"),
            seg(3, "Open question: whether to add a graph database. Not decided; probably not needed.", "section: Open questions"),
        ],
        "classify": "technology",
        "entities": ["lancedb", "personal second brain"],
        "fact_keywords": [["lancedb", "embedded", "vector"], ["rebuild"], ["graph"]],
        "rels": [("lancedb", "vault")],
    },
    "mention": {
        "title": "Chat with Marco",
        "segments": [
            seg(1, "Marco mentioned he might go to Kyoto next spring if the flights are cheap.", "p. 1"),
            seg(2, "He recommended the ramen place Menya Ito near Gion, which he visited last year.", "p. 1"),
        ],
        "classify": "personal",
        "entities": ["marco", "kyoto", "menya ito"],
        "fact_keywords": [["kyoto"], ["menya ito", "ramen"]],
        "uncertain_keyword": "kyoto",
        "rels": [("marco", "menya ito")],
    },
    "recipe": {
        "title": "Lemon Garlic Pasta",
        "segments": [
            seg(1, "Serves 4. Cook 400g spaghetti in salted water until al dente.", "section: Method"),
            seg(2, "Saute 4 cloves of garlic in olive oil, add lemon zest and juice, toss with the pasta and parmesan.", "section: Method"),
        ],
        "classify": "food",
        "entities": ["lemon garlic pasta"],
        "fact_keywords": [["400g", "spaghetti"], ["serves 4", "4"]],
        "rels": [],
    },
}

# (existing, new, gold relation)
CONSOLIDATION = [
    ("Prefers dark roast coffee (stated 2024).", "Likes dark roast coffee.", "duplicate"),
    ("Prefers dark roast coffee (2024).", "As of June 2026 prefers light roast coffee.", "supersede"),
    ("The vector index is LanceDB.", "LanceDB index lives in brain/data/lancedb and is rebuilt by the CLI.", "update"),
    ("Likes spicy food.", "Avoids spicy food when cooking for the kids.", "context_specific"),
    ("The trip departs on 12 March.", "The trip departs on 19 March.", "conflict"),
    ("Owns a 100-400mm lens.", "The marsh boardwalk is best at dawn.", "unrelated"),
    ("Works from the home office on Mondays.", "Currently works from the home office on Mondays.", "duplicate"),
    ("Lives in Reston.", "Moved to Austin in August 2026.", "supersede"),
]

# (question, evidence list, keywords-or-None-if-unanswerable)
RAG = [
    ("What shutter speed freezes small birds' wings?", [("E1", "A shutter speed of 1/2000s or faster freezes the wings of small birds."), ("E2", "Panning at 1/250s gives wing blur.")], ["1/2000"]),
    ("When does the Lisbon hotel stay start?", [("E1", "Hotel Aurora, Lisbon. Check-in 12 March 2027, check-out 15 March 2027."), ("E2", "Free cancellation until 5 March 2027.")], ["12 march"]),
    ("Why was LanceDB chosen?", [("E1", "We decided to use LanceDB because it is embedded and needs no server."), ("E2", "The vault is the source of truth.")], ["embedded", "no server"]),
    ("What is the current coffee preference?", [("E1", "Prefers dark roast coffee (superseded 2026-06-01)."), ("E2", "Prefers light roast coffee (current since 2026-06-01).")], ["light"]),
    ("What is my passport number?", [("E1", "Hotel Aurora booking, guest Jango."), ("E2", "Shutter speed advice for herons.")], None),
    ("Which restaurant did we go to in Rome last summer?", [("E1", "Marco recommended Menya Ito near Gion in Kyoto."), ("E2", "Lemon garlic pasta recipe serves 4.")], None),
]

# Extra labelled pairs (harder / more varied) used by the focused consolidation benchmark
CONSOLIDATION_EXTRA = [
    ("Prefers window seats on flights.", "Always books a window seat when flying.", "duplicate"),
    ("The marsh boardwalk opens at 6am.", "As of September 2026 the boardwalk opens at 7am.", "supersede"),
    ("Uses a 100-400mm lens for herons.", "Also uses a 600mm lens for distant birds.", "update"),
    ("Likes running in the morning.", "Prefers swimming in the evening.", "unrelated"),
    ("The vault is the source of truth.", "LanceDB is the source of truth.", "conflict"),
    ("Drinks coffee black.", "Takes milk in coffee when at cafes.", "context_specific"),
    ("Trip to Lisbon starts on 12 March 2027.", "Trip to Lisbon starts on 12 March 2027 (hotel confirmed).", "duplicate"),
    ("Lives in Reston.", "Visited Austin for a week in August 2026.", "unrelated"),
    ("Backup runs nightly at 2am.", "Backup now runs at 3:30am (changed on 2026-10-04).", "supersede"),
    ("Camera body: Synthetic R5.", "Camera body: Synthetic R3.", "conflict"),
    ("Works from home on Mondays.", "Works from the office on Mondays.", "conflict"),
    ("Enjoys spicy food.", "Loves very spicy curries.", "update"),
]
