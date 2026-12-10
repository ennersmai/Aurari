/**
 * FU-06: decide whether a pushed `chat_message` owner-channel event (Afterthought follow-up,
 * orchestrator/afterthought.py) should be appended to the open conversation.
 */
export interface ChatMessageEvent {
  id: string;
  conversationId: string;
  content: string;
  role?: string;
  timestamp?: string;
  meta?: Record<string, unknown> | null;
}

export function isChatMessageEvent(event: unknown): event is ChatMessageEvent {
  if (!event || typeof event !== 'object') return false;
  const e = event as Record<string, unknown>;
  return (
    typeof e.id === 'string' && e.id !== '' &&
    typeof e.conversationId === 'string' && e.conversationId !== '' &&
    typeof e.content === 'string' && e.content !== ''
  );
}

export function shouldAppendChatMessage(
  event: unknown,
  conversationId: string | null | undefined,
  shownIds: Iterable<string>,
): boolean {
  if (!conversationId || !isChatMessageEvent(event)) return false;
  if (event.conversationId !== conversationId) return false;
  for (const id of shownIds) if (id === event.id) return false;
  return true;
}
