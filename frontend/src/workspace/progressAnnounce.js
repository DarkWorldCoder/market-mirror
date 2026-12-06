// Decides when a running stage's progress is read out to screen readers.
// The visible counter updates on every poll; the spoken update is sparse:
// when progress first reaches 25, 50, 75 or 100 percent, or at most every 30 seconds.
export const PROGRESS_MILESTONES = [25, 50, 75, 100]
export const PROGRESS_ANNOUNCE_MS = 30000

export function progressMilestone(done, total) {
  if (!(total > 0)) return 0
  const pct = Math.min(100, Math.floor((done * 100) / total))
  return PROGRESS_MILESTONES.filter((m) => pct >= m).pop() || 0
}

// `last` is the state from the previous call, or null when no stage is running.
// Returns { due, state }: `due` is true when the caller should announce now.
export function progressUpdate(last, done, total, now) {
  const milestone = progressMilestone(done, total)
  if (!last) return { due: false, state: { milestone, at: now } }
  const due =
    milestone > last.milestone || now - last.at >= PROGRESS_ANNOUNCE_MS
  return { due, state: due ? { milestone, at: now } : last }
}
