-- Autopilot plans of the in-app chat agent: one goal, one approved plan, run by the server.
-- The plan column holds the steps, the approval (cap, allowed steps), the spend so far, the pause question,
-- the timeline and the summary as JSON text. job_id is the durable queue job that is advancing the plan now.

CREATE TABLE autopilot_plans (
  id TEXT PRIMARY KEY,
  workspace_id TEXT NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE,
  user_id TEXT REFERENCES users(id) ON DELETE SET NULL,
  session_id TEXT NOT NULL,
  goal TEXT NOT NULL,
  status TEXT NOT NULL,
  revision INTEGER NOT NULL DEFAULT 1,
  plan TEXT NOT NULL,
  job_id TEXT,
  created_at BIGINT NOT NULL,
  updated_at BIGINT NOT NULL
);
CREATE INDEX autopilot_plans_session ON autopilot_plans (workspace_id, session_id, created_at);
CREATE INDEX autopilot_plans_status ON autopilot_plans (status);
