// Runs one chat-agent turn into an assistant message of ChatWorkspace. The message must be the reactive copy
// (messages.value.at(-1)) so every event re-renders its cards.
import { agentHistory, compareFromCards, newTurnState, reduceAgentEvent, streamAgent } from '../../../workspace/agentChat.js'

export { agentChatEnabled, markAnswered } from '../../../workspace/agentChat.js'

export function agentReply(id) {
  return { id, role: 'assistant', content: '', agent: newTurnState() }
}

function interruptRunningTools(turn) {
  for (const card of turn?.cards || []) {
    if (card.type === 'tool' && card.status === 'running') card.status = 'interrupted'
  }
}

// A saved turn has no stream to finish it. Don't infer that a server job was cancelled.
export function interruptAgentReply(message) {
  const turn = message?.agent
  if (message?.role !== 'assistant' || turn?.status !== 'working') return false
  turn.status = 'error'
  turn.error = { message: 'This response was interrupted. Jobs already started may still be running.', actions: [] }
  turn.pending = null
  interruptRunningTools(turn)
  return true
}

// Keep the original turn for metadata saves in a browser that doesn't own the stream.
const recoveredTurns = new WeakMap()
export function recoverAgentReply(message) {
  if (message?.role !== 'assistant' || message.agent?.status !== 'working') return
  const original = message.agent
  recoveredTurns.set(message, original)
  message.agent = { ...original, cards: original.cards?.map(card => ({ ...card })) }
  interruptAgentReply(message)
}

export function messageForSave(message) {
  const original = recoveredTurns.get(message)
  return original ? { ...message, agent: original } : message
}

export function agentBody({ sessionId, messages, model, run, project, userMessage, resume }) {
  const files = !resume && userMessage?.attachedFiles
  return {
    session_id: sessionId,
    messages: agentHistory(messages),
    ...(model ? { model } : {}),
    ...(run ? { run } : {}),
    ...(project ? { project } : {}),
    ...(files?.length ? { files: files.map(({ name, text }) => ({ name, text })) } : {}),
    ...(resume ? { resume } : {})
  }
}

export async function runAgentTurn({ message, body, signal, onChange }) {
  try {
    const done = await streamAgent(body, { signal, onEvent: (name, data) => {
      if (signal?.aborted) return
      reduceAgentEvent(message.agent, name, data)
      onChange?.()
    } })
    if (signal?.aborted) return null
    if (done.message) message.content = done.message
    if (done.suggestions?.length) message.suggestions = done.suggestions
    const compare = compareFromCards(message.agent.cards)
    if (compare) message.compare = compare      // rendered by the chat's embedded CompareRuns
    return done
  } catch (error) {
    if (message.agent.status !== 'error') {
      let explanation = error.message || 'Could not complete this response.'
      if (error.name === 'AbortError') {
        explanation = 'Stopped waiting for this response. Jobs already started keep running.'
      } else if (error instanceof TypeError && (
        error.message === 'Failed to fetch' ||
        error.message === 'NetworkError when attempting to fetch resource.'
      )) {
        explanation = 'The connection was interrupted. Try again.'
      }
      message.agent.status = 'error'
      message.agent.error = { message: explanation, actions: error.actions || [] }
      interruptRunningTools(message.agent)
    }
    return null
  } finally {
    onChange?.()
  }
}
