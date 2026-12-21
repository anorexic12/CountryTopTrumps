-- =====================================================================
--  Country Top Trumps - card builder (SQLite)
--  Input : table `countries`  (loaded from countries.csv by load_db.py)
--  Output: card_stats, country_stats, cards, tournament_field, matches,
--          v_gallery, v_leaderboard
--  Everything about the cards (ranks, scores, rarity, strengths) is
--  computed here in SQL. Python and the LLM only read these tables.
-- =====================================================================

-- ---------------------------------------------------------------------
-- 1. Which stats appear on a card, and which direction is "good".
--    Edit this table to change the cards (stat must be a column of
--    `countries`; if you add a stat, also add it in sections 2 and 3).
-- ---------------------------------------------------------------------
DROP TABLE IF EXISTS card_stats;
CREATE TABLE card_stats (
  stat             TEXT PRIMARY KEY,
  label            TEXT NOT NULL,
  unit             TEXT NOT NULL,
  higher_is_better INTEGER NOT NULL CHECK (higher_is_better IN (0,1)),
  weight           REAL NOT NULL DEFAULT 1.0,   -- importance in the overall score
  display_order    INTEGER NOT NULL
);
INSERT INTO card_stats VALUES
  ('life_expectancy','Life expectancy','years',1,1.0,1),
  ('happiness_score','Happiness','0-10 scale',1,1.0,2),
  ('gdp_per_capita_usd','GDP per capita','US$',1,1.0,3),
  ('homicide_rate','Homicide rate','per 100,000 people',0,1.0,4),
  ('unemployment_pct','Unemployment','% of labour force',0,1.0,5),
  ('infant_mortality','Infant mortality','deaths per 1,000 births',0,1.0,6);

-- ---------------------------------------------------------------------
-- 2. One row per (country, card stat): value, rank (1 = best of all
--    countries) and a 0-100 score. The score is a percentile, so skewed
--    stats like GDP per capita don't dominate. Direction-aware: for
--    "lower is better" stats (homicide, unemployment) low values score high.
-- ---------------------------------------------------------------------
DROP TABLE IF EXISTS country_stats;
CREATE TABLE country_stats AS
WITH long AS (
    SELECT iso3, country, 'life_expectancy' AS stat, life_expectancy AS value FROM countries
    UNION ALL
    SELECT iso3, country, 'happiness_score' AS stat, happiness_score AS value FROM countries
    UNION ALL
    SELECT iso3, country, 'gdp_per_capita_usd' AS stat, gdp_per_capita_usd AS value FROM countries
    UNION ALL
    SELECT iso3, country, 'homicide_rate' AS stat, homicide_rate AS value FROM countries
    UNION ALL
    SELECT iso3, country, 'unemployment_pct' AS stat, unemployment_pct AS value FROM countries
    UNION ALL
    SELECT iso3, country, 'infant_mortality' AS stat, infant_mortality AS value FROM countries
),
directed AS (
    SELECT l.iso3, l.country, l.stat, l.value, c.higher_is_better,
           CASE WHEN c.higher_is_better = 1 THEN l.value ELSE -l.value END AS goodness
    FROM long l
    JOIN card_stats c USING (stat)
    WHERE l.value IS NOT NULL
)
SELECT iso3, country, stat, value,
       RANK() OVER (PARTITION BY stat ORDER BY goodness DESC)                  AS stat_rank,
       ROUND(100.0 * PERCENT_RANK() OVER (PARTITION BY stat ORDER BY goodness ASC), 1) AS score
FROM directed;

CREATE INDEX idx_country_stats ON country_stats (country, stat);

-- ---------------------------------------------------------------------
-- 3. The cards: one wide row per country with values, ranks, scores,
--    overall score/rank, rarity and best/weakest stat.
--    Only countries with ALL card stats present get a card.
-- ---------------------------------------------------------------------
DROP TABLE IF EXISTS cards;
CREATE TABLE cards AS
WITH complete AS (
    SELECT iso3 FROM countries WHERE life_expectancy IS NOT NULL AND happiness_score IS NOT NULL AND gdp_per_capita_usd IS NOT NULL AND homicide_rate IS NOT NULL AND unemployment_pct IS NOT NULL AND infant_mortality IS NOT NULL
),
wide AS (
    SELECT iso3,
    MAX(CASE WHEN stat = 'life_expectancy' THEN value END) AS life_expectancy,
    MAX(CASE WHEN stat = 'happiness_score' THEN value END) AS happiness_score,
    MAX(CASE WHEN stat = 'gdp_per_capita_usd' THEN value END) AS gdp_per_capita_usd,
    MAX(CASE WHEN stat = 'homicide_rate' THEN value END) AS homicide_rate,
    MAX(CASE WHEN stat = 'unemployment_pct' THEN value END) AS unemployment_pct,
    MAX(CASE WHEN stat = 'infant_mortality' THEN value END) AS infant_mortality,
    MAX(CASE WHEN stat = 'life_expectancy' THEN stat_rank END) AS rank_life_expectancy,
    MAX(CASE WHEN stat = 'happiness_score' THEN stat_rank END) AS rank_happiness_score,
    MAX(CASE WHEN stat = 'gdp_per_capita_usd' THEN stat_rank END) AS rank_gdp_per_capita_usd,
    MAX(CASE WHEN stat = 'homicide_rate' THEN stat_rank END) AS rank_homicide_rate,
    MAX(CASE WHEN stat = 'unemployment_pct' THEN stat_rank END) AS rank_unemployment_pct,
    MAX(CASE WHEN stat = 'infant_mortality' THEN stat_rank END) AS rank_infant_mortality,
    MAX(CASE WHEN stat = 'life_expectancy' THEN score END) AS score_life_expectancy,
    MAX(CASE WHEN stat = 'happiness_score' THEN score END) AS score_happiness_score,
    MAX(CASE WHEN stat = 'gdp_per_capita_usd' THEN score END) AS score_gdp_per_capita_usd,
    MAX(CASE WHEN stat = 'homicide_rate' THEN score END) AS score_homicide_rate,
    MAX(CASE WHEN stat = 'unemployment_pct' THEN score END) AS score_unemployment_pct,
    MAX(CASE WHEN stat = 'infant_mortality' THEN score END) AS score_infant_mortality
    FROM country_stats
    WHERE iso3 IN (SELECT iso3 FROM complete)
    GROUP BY iso3
),
overall AS (
    SELECT s.iso3,
           ROUND(SUM(s.score * c.weight) / SUM(c.weight), 1) AS overall_score
    FROM country_stats s JOIN card_stats c USING (stat)
    WHERE s.iso3 IN (SELECT iso3 FROM complete)
    GROUP BY s.iso3
),
ordered AS (   -- best and weakest stat per country (ties: card display order)
    SELECT s.iso3, s.stat,
           ROW_NUMBER() OVER (PARTITION BY s.iso3 ORDER BY s.score DESC, c.display_order ASC) AS best_pos,
           ROW_NUMBER() OVER (PARTITION BY s.iso3 ORDER BY s.score ASC,  c.display_order ASC) AS worst_pos
    FROM country_stats s JOIN card_stats c USING (stat)
    WHERE s.iso3 IN (SELECT iso3 FROM complete)
),
ranked AS (
    SELECT iso3, overall_score,
           RANK() OVER (ORDER BY overall_score DESC) AS overall_rank
    FROM overall
)
SELECT c.iso3, c.country, c.region,
       w.life_expectancy, w.happiness_score, w.gdp_per_capita_usd, w.homicide_rate, w.unemployment_pct, w.infant_mortality,
       w.rank_life_expectancy, w.rank_happiness_score, w.rank_gdp_per_capita_usd, w.rank_homicide_rate, w.rank_unemployment_pct, w.rank_infant_mortality,
       w.score_life_expectancy, w.score_happiness_score, w.score_gdp_per_capita_usd, w.score_homicide_rate, w.score_unemployment_pct, w.score_infant_mortality,
       r.overall_score,
       r.overall_rank,
       CASE WHEN r.overall_rank <= 5  THEN 'Legendary'
            WHEN r.overall_rank <= 20 THEN 'Epic'
            WHEN r.overall_rank <= 50 THEN 'Rare'
            ELSE 'Common' END AS rarity,
       (SELECT stat FROM ordered o WHERE o.iso3 = c.iso3 AND o.best_pos  = 1) AS best_stat,
       (SELECT stat FROM ordered o WHERE o.iso3 = c.iso3 AND o.worst_pos = 1) AS weakest_stat,
       NULL AS nickname,        -- filled in later by the local LLM
       NULL AS special_power,
       NULL AS personality
FROM countries c
JOIN wide   w USING (iso3)
JOIN ranked r USING (iso3);

CREATE UNIQUE INDEX idx_cards_country ON cards (country);

-- ---------------------------------------------------------------------
-- 4. Tournament field: the 16 countries playing the current tournament.
--    Empty at first. tournament.py picks 16 cards completely at random
--    each run and stores them here (seed = draw order).
-- ---------------------------------------------------------------------
DROP TABLE IF EXISTS tournament_field;
CREATE TABLE tournament_field (
  seed         INTEGER PRIMARY KEY,
  country      TEXT NOT NULL REFERENCES cards(country),
  overall_rank INTEGER,
  rarity       TEXT
);

-- ---------------------------------------------------------------------
-- 5. Match log (filled by tournament.py).
-- ---------------------------------------------------------------------
DROP TABLE IF EXISTS matches;
CREATE TABLE matches (
  match_id       INTEGER PRIMARY KEY AUTOINCREMENT,
  round_no       INTEGER NOT NULL,          -- 1 = first round ... 4 = final
  round          TEXT NOT NULL,
  country_a      TEXT NOT NULL REFERENCES cards(country),
  country_b      TEXT NOT NULL REFERENCES cards(country),
  stats_compared TEXT NOT NULL,             -- JSON {stat: winner or 'tie'}
  winner         TEXT NOT NULL REFERENCES cards(country),
  commentary     TEXT,
  judged_by      TEXT,                      -- 'llm' or 'fallback'
  llm_steps      INTEGER,
  seconds        REAL
);

-- ---------------------------------------------------------------------
-- 6. Views for the outputs.
-- ---------------------------------------------------------------------
DROP VIEW IF EXISTS v_gallery;
CREATE VIEW v_gallery AS
SELECT overall_rank, country, rarity, overall_score, nickname, special_power, personality,
       life_expectancy, happiness_score, gdp_per_capita_usd, homicide_rate, unemployment_pct, infant_mortality
FROM cards
ORDER BY overall_rank;

DROP VIEW IF EXISTS v_leaderboard;
CREATE VIEW v_leaderboard AS
WITH played AS (
    SELECT round_no, country_a AS country, winner FROM matches
    UNION ALL
    SELECT round_no, country_b AS country, winner FROM matches
),
stats_won AS (
    SELECT j.value AS country, COUNT(*) AS stats_won
    FROM matches m, json_each(m.stats_compared) j
    WHERE j.value <> 'tie'
    GROUP BY j.value
)
SELECT p.country,
       COUNT(*)                        AS matches_played,
       SUM(p.country = p.winner)       AS wins,
       COALESCE(sw.stats_won, 0)       AS stats_won,
       MAX(p.round_no)                 AS furthest_round
FROM played p
LEFT JOIN stats_won sw ON sw.country = p.country
GROUP BY p.country
ORDER BY furthest_round DESC, wins DESC, stats_won DESC;
