"""
Country Top Trumps - tournament runner.

How a match works:
  1. SQL compares all 6 stats of the two countries (the database decides every winner).
  2. Python adds up the stat wins to get the match winner.
  3. ONE call to the Nemotron model (via OpenRouter) writes the commentary.
  4. Python checks the commentary (right winner, no invented numbers).
     It retries up to 3 times, then falls back to a plain factual sentence.

Run:  python load_db.py            (once, builds countries.db)
      python tournament.py         (needs the OPENROUTER_API_KEY environment variable)
      python tournament.py --mock  (no API, for testing)
"""
import argparse, json, os, random, re, sqlite3, time
import pandas as pd
import requests

DB = "countries.db"
URL = "https://openrouter.ai/api/v1/chat/completions"
MODEL = "nvidia/nemotron-3.5-super-vl:free"
ROUNDS = {16: "Round of 16", 8: "Quarter-final", 4: "Semi-final", 2: "Final"}

# One query compares every card stat for countries :a and :b.
# (va > vb) = higher_is_better is true when the bigger value is the good one (or the smaller, if lower is better).
SQL = """
SELECT c.label, c.unit, c.stat, sa.value AS va, sb.value AS vb,
       CASE WHEN sa.value = sb.value THEN 'tie'
            WHEN (sa.value > sb.value) = c.higher_is_better THEN :a ELSE :b END AS winner
FROM card_stats c
JOIN country_stats sa ON sa.stat = c.stat AND sa.country = :a
JOIN country_stats sb ON sb.stat = c.stat AND sb.country = :b
ORDER BY c.display_order"""

PROMPT = """You are the commentator of the Country Top Trumps tournament.
You get the FINAL result of one match; the database already compared all six stats.
Write 2-3 lively sentences announcing it. Rules:
- Name the match winner given in the result, never a different one.
- Use ONLY numbers that appear in the result. Never invent or estimate numbers.
- Mention the final score and one or two striking stats.
- Output only the commentary."""

HINTS = {401: "Invalid or missing API key.", 402: "Out of credits.", 404: "Unknown model name.",
         429: "Rate limited.", 502: "Provider failed upstream."}


# ---------------------------------------------------------------- the LLM call
def ask_llm(messages, model, max_tokens=None):
    """Send a chat to OpenRouter and return the reply text. Retries temporary errors."""
    key = os.environ.get("OPENROUTER_API_KEY")
    if not key:
        raise SystemExit('Set your key first. PowerShell:  $env:OPENROUTER_API_KEY = "your-key"')
    body = {"model": model, "messages": messages, "temperature": 0.3}
    if max_tokens:
        body["max_tokens"] = max_tokens
    for attempt in range(4):
        r = requests.post(URL, json=body, headers={"Authorization": f"Bearer {key}"}, timeout=120)
        if r.status_code in (429, 500, 502, 503, 504) and attempt < 3:
            time.sleep(2 ** (attempt + 1))          # wait 2s, 4s, 8s, then try again
            continue
        break
    if r.status_code != 200 or not r.json().get("choices"):
        raise RuntimeError(f"HTTP {r.status_code}: {HINTS.get(r.status_code, 'request failed')} {r.text[:200]}")
    return (r.json()["choices"][0]["message"].get("content") or "").strip()


# ------------------------------------------------------------------ one match
def head_to_head(con, a, b):
    """Run the SQL comparison and work out the match winner."""
    rows = [dict(r) for r in con.execute(SQL, {"a": a, "b": b})]
    score = {a: sum(r["winner"] == a for r in rows), b: sum(r["winner"] == b for r in rows)}
    info = {r["country"]: r for r in con.execute(
        "SELECT country, rarity, overall_rank FROM cards WHERE country IN (?, ?)", (a, b))}
    tiebreak = score[a] == score[b]                      # level on stats: better overall rank wins
    if tiebreak:
        winner = min((a, b), key=lambda c: (info[c]["overall_rank"], c))
    else:
        winner = max(score, key=score.get)
    return {"rows": rows, "score": score, "winner": winner, "tiebreak": tiebreak, "info": info}


def result_text(a, b, h):
    """The text sent to the LLM: everything it is allowed to talk about."""
    lines = [f"Match: {a} ({h['info'][a]['rarity']}, overall rank {h['info'][a]['overall_rank']}) vs "
             f"{b} ({h['info'][b]['rarity']}, overall rank {h['info'][b]['overall_rank']})"]
    for r in h["rows"]:
        lines.append(f"- {r['label']} ({r['unit']}): {a} {r['va']:g} vs {b} {r['vb']:g} -> {r['winner']}")
    lines.append(f"Final score: {a} {h['score'][a]} - {h['score'][b]} {b}")
    lines.append(f"MATCH WINNER: {h['winner']}" + (" (level on stats, won on overall rank)" if h["tiebreak"] else ""))
    return "\n".join(lines)


def commentary_problem(text, h, a, b):
    """Return why the commentary is unacceptable, or None if it is fine."""
    winner = h["winner"]
    loser = b if winner == a else a
    if winner.lower() not in text.lower():
        return f"It must name the match winner, {winner}."
    if re.search(rf"{re.escape(loser)}\s+(wins|won|advances|takes the match|triumphs)", text, re.I):
        return f"{loser} lost this match."
    allowed = {100, 16} | {r["va"] for r in h["rows"]} | {r["vb"] for r in h["rows"]} \
              | {h["info"][c]["overall_rank"] for c in (a, b)}
    for n in re.findall(r"\d+(?:\.\d+)?", text.replace(",", "")):
        x = float(n)
        if (x != int(x) or x > 5) and not any(abs(x - v) <= 0.051 for v in allowed):
            return f"It contains a number that is not in the result: {n}."
    return None


def play_match(con, rnd_no, rnd, a, b, args):
    t0 = time.time()
    h = head_to_head(con, a, b)                          # the database decides the winner
    table = result_text(a, b, h)
    if args.verbose:
        print("      " + table.replace("\n", "\n      "))
    commentary, judged_by, calls = None, "llm", 0
    messages = [{"role": "system", "content": PROMPT}, {"role": "user", "content": table}]
    if args.mock:
        commentary, judged_by = f"{h['winner']} wins {max(h['score'].values())}-{min(h['score'].values())}!", "mock"
    else:
        for attempt in range(3):                         # up to 3 tries for acceptable commentary
            calls += 1
            print(f"   asking the LLM (attempt {attempt + 1})...", end="", flush=True)
            t = time.time()
            try:
                text = ask_llm(messages, args.model)
            except RuntimeError as e:
                print(f"\n   LLM error: {e}")
                break
            print(f" done ({time.time() - t:.1f}s)")
            problem = commentary_problem(text, h, a, b)
            if problem is None:
                commentary = text
                break
            print(f"   rejected: {problem}")
            messages += [{"role": "assistant", "content": text},
                         {"role": "user", "content": f"Rejected. {problem} Write it again."}]
    if commentary is None:                               # LLM failed: plain sentence from the database
        w = h["winner"]
        commentary = f"{w} wins {h['score'][w]}-{min(h['score'].values())}. (auto-generated from database values)"
        judged_by = "fallback"
    con.execute("""INSERT INTO matches (round_no, round, country_a, country_b, stats_compared, winner,
                   commentary, judged_by, llm_steps, seconds) VALUES (?,?,?,?,?,?,?,?,?,?)""",
                (rnd_no, rnd, a, b, json.dumps({r["stat"]: r["winner"] for r in h["rows"]}),
                 h["winner"], commentary, judged_by, calls, round(time.time() - t0, 2)))
    con.commit()
    return h["winner"], f"[{h['score'][a]}-{h['score'][b]}] {commentary}", judged_by


# ----------------------------------------------------------------- tournament
def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--model", default=MODEL)
    ap.add_argument("--mock", action="store_true", help="no API calls, template commentary")
    ap.add_argument("--seed", type=int, default=None, help="repeat a previous tournament exactly")
    ap.add_argument("--verbose", action="store_true", help="show the SQL comparison for each match")
    ap.add_argument("--one-match", action="store_true", dest="one_match", help="play one match, then stop")
    args = ap.parse_args()

    if not os.path.exists(DB):
        raise SystemExit("countries.db not found. Run: python load_db.py")
    con = sqlite3.connect(DB)
    con.row_factory = sqlite3.Row
    con.execute("DELETE FROM matches")                   # fresh tournament each run

    if not args.mock:                                    # quick test call so key/model problems show up now
        print(f"Checking {args.model} ...", flush=True)
        try:
            t = time.time()
            ask_llm([{"role": "user", "content": "Reply with OK."}], args.model, max_tokens=20)
            print(f"API reachable ({time.time() - t:.1f}s).\n")
        except RuntimeError as e:
            raise SystemExit(f"\n{e}")

    seed = args.seed if args.seed is not None else random.randrange(1_000_000)
    print(f"Tournament seed: {seed}   (rerun with --seed {seed} to repeat it exactly)")
    rng = random.Random(seed)

    cards = con.execute("SELECT country, overall_rank, rarity FROM cards").fetchall()
    picked = rng.sample(cards, 16)                       # 16 completely random countries = the bracket
    con.execute("DELETE FROM tournament_field")
    con.executemany("INSERT INTO tournament_field VALUES (?,?,?,?)",
                    [(i + 1, c["country"], c["overall_rank"], c["rarity"]) for i, c in enumerate(picked)])
    con.commit()
    field = [c["country"] for c in picked]
    print("Bracket draw:", ", ".join(f"{c['country']} ({c['rarity']})" for c in picked), "\n")

    rnd_no = 0
    while len(field) > 1:                                # 16 -> 8 -> 4 -> 2 -> 1
        rnd_no += 1
        rnd = ROUNDS[len(field)]
        print(f"=== {rnd} ===")
        winners = []
        for a, b in zip(field[0::2], field[1::2]):
            w, text, by = play_match(con, rnd_no, rnd, a, b, args)
            print(f" {a} vs {b} -> {w}  [{by}]\n    {text}")
            winners.append(w)
            if args.one_match:
                return print("\n(--one-match: stopped after the first match)")
        field = winners
        print()

    print("CHAMPION:", field[0], "\n\nLeaderboard (SQL view v_leaderboard):")
    for r in con.execute("SELECT * FROM v_leaderboard LIMIT 8"):
        print(" ", tuple(r))
    pd.read_sql("SELECT * FROM matches", con).to_csv("matches.csv", index=False)
    print("\nSaved matches.csv")


if __name__ == "__main__":
    main()