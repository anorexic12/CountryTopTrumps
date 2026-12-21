"""Build countries.db: load countries.csv, then run build_cards.sql."""
import sqlite3
import pandas as pd

con = sqlite3.connect("countries.db")
pd.read_csv("countries.csv").to_sql("countries", con, if_exists="replace", index=False)
con.executescript(open("build_cards.sql", encoding="utf-8").read())
con.commit()

print("Cards built:", con.execute("SELECT COUNT(*) FROM cards").fetchone()[0])
print("\nTop 5 cards:")
for r in con.execute("""SELECT overall_rank, country, rarity, overall_score, best_stat, weakest_stat
                        FROM cards ORDER BY overall_rank LIMIT 5"""):
    print(" ", r)
con.close()
