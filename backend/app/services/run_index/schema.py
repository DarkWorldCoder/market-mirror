"""The run index's tables (one SQLite file per run). Bump SCHEMA_VERSION whenever a table or a derived value changes,
so every cached index is rebuilt on its next read."""

SCHEMA_VERSION = 4

DDL = """
CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT);
CREATE TABLE sources (file TEXT PRIMARY KEY, size INTEGER, mtime_ns INTEGER, status TEXT, rows INTEGER, note TEXT);

CREATE TABLE people (
  agent_id INTEGER PRIMARY KEY, name TEXT, kind TEXT, segment TEXT, country TEXT, city TEXT, age INTEGER,
  age_band TEXT, gender TEXT, income TEXT, occupation TEXT, life_stage TEXT, traits TEXT, communities TEXT,
  model_provider TEXT, weight REAL, interview_summary TEXT);
CREATE TABLE communities (name TEXT PRIMARY KEY, kind TEXT, norms TEXT, size INTEGER);
CREATE TABLE memberships (agent_id INTEGER, community TEXT);

CREATE TABLE survey (
  agent_id INTEGER, name TEXT, segment TEXT, country TEXT, age_band TEXT, gender TEXT, community TEXT,
  wording TEXT, assigned_message INTEGER, noticed INTEGER, interest REAL, trust REAL, would_click TEXT,
  verdict TEXT, purchase_ssr REAL, recommend REAL, objection_type TEXT, objection TEXT, would_change_mind TEXT,
  quote TEXT, best_message TEXT, reason TEXT, price_cheap REAL, price_expensive REAL);
CREATE TABLE messages (idx INTEGER PRIMARY KEY, text TEXT);

CREATE TABLE objections (
  agent_id INTEGER, source TEXT, type TEXT, label TEXT, text TEXT, segment TEXT, country TEXT, verdict TEXT,
  community TEXT);

CREATE TABLE posts (
  post_id INTEGER, platform TEXT, agent_id INTEGER, round INTEGER, content TEXT, likes INTEGER, dislikes INTEGER,
  shares INTEGER, is_brand INTEGER, original_post_id INTEGER, quote TEXT, sentiment TEXT, segment TEXT,
  country TEXT);
CREATE TABLE comments (
  comment_id INTEGER, platform TEXT, post_id INTEGER, agent_id INTEGER, round INTEGER, content TEXT,
  likes INTEGER, dislikes INTEGER, sentiment TEXT, segment TEXT, country TEXT);
CREATE TABLE reactions (
  agent_id INTEGER, platform TEXT, kind TEXT, target_type TEXT, target_id INTEGER, round INTEGER,
  segment TEXT, country TEXT);
CREATE TABLE rounds (
  round INTEGER PRIMARY KEY, actions INTEGER, active INTEGER, posts INTEGER, comments INTEGER, likes INTEGER,
  dislikes INTEGER, pos INTEGER, neu INTEGER, neg INTEGER);

CREATE TABLE creatives (id TEXT PRIMARY KEY, name TEXT, platform TEXT, headline TEXT, text TEXT, format TEXT,
  cta TEXT);
CREATE TABLE feed_sessions (
  agent_id INTEGER, name TEXT, segment TEXT, country TEXT, creative_id TEXT, platform TEXT, exposure INTEGER,
  noticed INTEGER, stopped INTEGER, clicked INTEGER, hid INTEGER, reaction TEXT, shared INTEGER, saved INTEGER,
  dwell REAL, watched_pct REAL, thought TEXT, comment TEXT, landed INTEGER, loaded INTEGER, started_form INTEGER,
  converted INTEGER, drop_reason TEXT, friction_gate TEXT, model_provider TEXT);
CREATE TABLE landing_steps (creative_id TEXT, step_order INTEGER, step TEXT, n INTEGER);

CREATE TABLE pitch_turns (
  agent_id INTEGER, name TEXT, segment TEXT, country TEXT, turn INTEGER, verdict TEXT, objection_type TEXT,
  text TEXT, moved TEXT);
CREATE TABLE focus_turns (
  idx INTEGER, question INTEGER, speaker TEXT, agent_id INTEGER, segment TEXT, kind TEXT, verdict TEXT, text TEXT);

CREATE TABLE reports (
  file TEXT PRIMARY KEY, kind TEXT, title TEXT, size INTEGER, rows INTEGER, headline TEXT, numbers TEXT);

CREATE TABLE texts (
  id INTEGER PRIMARY KEY, source TEXT, ref TEXT, agent_id INTEGER, name TEXT, segment TEXT, country TEXT,
  round INTEGER, verdict TEXT, objection_type TEXT, text TEXT);
CREATE VIRTUAL TABLE texts_fts USING fts5(text, content='texts', content_rowid='id',
  tokenize='unicode61 remove_diacritics 2');

CREATE TABLE nodes (id TEXT PRIMARY KEY, type TEXT, label TEXT, props TEXT);
CREATE TABLE edges (src TEXT, dst TEXT, type TEXT, props TEXT, weight REAL DEFAULT 1);
"""

INDEXES = """
CREATE INDEX people_segment ON people(segment);
CREATE INDEX people_country ON people(country);
CREATE INDEX memberships_agent ON memberships(agent_id);
CREATE INDEX memberships_community ON memberships(community);
CREATE INDEX survey_agent ON survey(agent_id);
CREATE INDEX survey_verdict ON survey(verdict);
CREATE INDEX objections_type ON objections(type);
CREATE INDEX posts_id ON posts(platform, post_id);
CREATE INDEX comments_post ON comments(platform, post_id);
CREATE INDEX comments_agent ON comments(agent_id);
CREATE INDEX reactions_target ON reactions(target_type, target_id);
CREATE INDEX feed_creative ON feed_sessions(creative_id);
CREATE INDEX texts_source ON texts(source);
CREATE INDEX texts_agent ON texts(agent_id);
CREATE INDEX nodes_type ON nodes(type);
CREATE INDEX edges_src ON edges(src, type);
CREATE INDEX edges_dst ON edges(dst, type);
CREATE INDEX edges_type ON edges(type);
"""
