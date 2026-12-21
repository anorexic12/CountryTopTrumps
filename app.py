"""
Country Top Trumps - web UI server (Flask).

It reuses the functions in tournament.py, so the game logic is the same:
SQL decides every result, the LLM only writes commentary.

Run:  python app.py      then open http://127.0.0.1:5000
"""
import os, random, sqlite3
from types import SimpleNamespace
from flask import Flask, jsonify, request, send_from_directory
import tournament as t

app = Flask(__name__, static_folder="static")

# The current tournament lives in memory (one player, one browser tab).
game = {"rounds": [], "cards": {}, "stats": [], "champion": None, "last": None, "mock": True}


# ISO3 -> ISO2 code, used by the page to load each country's flag image.
FLAGS = dict(zip(
    "PAK IND BGD LKA NPL CHN JPN KOR IDN THA VNM MYS PHL SGP KHM MNG AUS NZL SAU ARE QAT KWT IRN IRQ ISR JOR "
    "EGY MAR DZA TUN GBR FRA DEU ITA ESP PRT NLD BEL CHE AUT SWE NOR DNK FIN ISL IRL LUX POL CZE SVK HUN ROU "
    "BGR GRC HRV SVN LTU EST MLT CYP SRB UKR BLR RUS TUR GEO ARM AZE KAZ UZB USA CAN MEX BRA ARG CHL COL PER "
    "ECU BOL PRY URY CRI PAN GTM SLV DOM JAM NGA ETH ZAF KEN GHA TZA UGA RWA SEN ZMB CMR ZWE".split(),
    "pk in bd lk np cn jp kr id th vn my ph sg kh mn au nz sa ae qa kw ir iq il jo eg ma dz tn gb fr de it es "
    "pt nl be ch at se no dk fi is ie lu pl cz sk hu ro bg gr hr si lt ee mt cy rs ua by ru tr ge am az kz uz "
    "us ca mx br ar cl co pe ec bo py uy cr pa gt sv do jm ng et za ke gh tz ug rw sn zm cm zw".split()))


def card_data(con, countries):
    """Everything the page needs to draw a card for each of the given countries."""
    stats = [dict(r) for r in con.execute(
        "SELECT stat, label, unit, higher_is_better FROM card_stats ORDER BY display_order")]
    cards = {}
    for r in con.execute("SELECT * FROM cards"):
        if r["country"] in countries:
            cards[r["country"]] = {
                "iso3": r["iso3"], "iso2": FLAGS.get(r["iso3"], ""), "region": r["region"],
                "rarity": r["rarity"], "overall_rank": r["overall_rank"], "nickname": r["nickname"],
                "values": {s["stat"]: r[s["stat"]] for s in stats},
                "scores": {s["stat"]: r["score_" + s["stat"]] for s in stats}}
    return stats, cards


def db():
    con = sqlite3.connect(t.DB)
    con.row_factory = sqlite3.Row
    return con


def make_round(names):
    """Pair countries up: [a, b, c, d] -> matches (a vs b), (c vs d)."""
    return [{"a": a, "b": b, "result": None} for a, b in zip(names[0::2], names[1::2])]


def public_state():
    state = dict(game, leaderboard=[])
    if game["champion"]:
        state["leaderboard"] = [dict(r) for r in db().execute("SELECT * FROM v_leaderboard LIMIT 8")]
    return state


@app.get("/")
def home():
    return send_from_directory("static", "index.html")


@app.get("/api/state")
def get_state():
    return jsonify(public_state())


@app.post("/api/new")
def new_tournament():
    mock = bool((request.get_json(silent=True) or {}).get("mock", True))
    if not mock and not os.environ.get("OPENROUTER_API_KEY"):
        return jsonify(error="OPENROUTER_API_KEY is not set. Set it and restart app.py, "
                             "or untick 'AI commentary'."), 400
    con = db()
    cards = con.execute("SELECT country, overall_rank, rarity FROM cards").fetchall()
    picked = random.sample(cards, 16)                    # 16 completely random countries
    con.execute("DELETE FROM matches")
    con.execute("DELETE FROM tournament_field")
    con.executemany("INSERT INTO tournament_field VALUES (?,?,?,?)",
                    [(i + 1, c["country"], c["overall_rank"], c["rarity"]) for i, c in enumerate(picked)])
    con.commit()
    names = [c["country"] for c in picked]
    stats, card_info = card_data(con, set(names))
    game.update(rounds=[make_round(names)], champion=None, last=None, mock=mock,
                stats=stats, cards=card_info)
    return jsonify(public_state())


@app.post("/api/next")
def next_match():
    """Play the next unplayed match, and build the next round when a round is finished."""
    for ri, matches in enumerate(game["rounds"]):
        for i, m in enumerate(matches):
            if m["result"] is None:
                break
        else:
            continue
        break
    else:
        return jsonify(public_state())                   # nothing left to play

    con = db()
    args = SimpleNamespace(mock=game["mock"], verbose=False, model=t.MODEL)
    h = t.head_to_head(con, m["a"], m["b"])              # SQL comparison of all 6 stats
    winner, _, by = t.play_match(con, ri + 1, t.ROUNDS[len(matches) * 2], m["a"], m["b"], args)
    commentary = con.execute("SELECT commentary FROM matches ORDER BY match_id DESC LIMIT 1").fetchone()[0]
    m["result"] = {"winner": winner, "score": h["score"], "rows": h["rows"], "tiebreak": h["tiebreak"],
                   "info": {c: dict(v) for c, v in h["info"].items()},
                   "commentary": commentary, "judged_by": by}
    game["last"] = {"ri": ri, "i": i}

    if all(x["result"] for x in matches):                # round finished
        winners = [x["result"]["winner"] for x in matches]
        if len(winners) > 1:
            game["rounds"].append(make_round(winners))
        else:
            game["champion"] = winners[0]
    return jsonify(public_state())


if __name__ == "__main__":
    app.run(port=5000)
