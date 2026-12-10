import { describe, it, expect } from 'vitest';
import { shouldAppendChatMessage } from './chatMessageEvent';

const ev = {
  id: 'message:afterthought_abc',
  conversationId: 'conversation:c1',
  content: 'Thinking about it more: one more point.',
  role: 'assistant',
  timestamp: '2026-12-10T10:00:00Z',
  meta: { afterthought: 'abc', kind: 'correction', late: false },
};

describe('shouldAppendChatMessage (FU-06)', () => {
  it('accepts a matching new message', () => {
    expect(shouldAppendChatMessage(ev, 'conversation:c1', ['message:other'])).toBe(true);
  });
  it('rejects another conversation', () => {
    expect(shouldAppendChatMessage(ev, 'conversation:c2', [])).toBe(false);
    expect(shouldAppendChatMessage(ev, undefined, [])).toBe(false);
  });
  it('rejects an id already shown', () => {
    expect(shouldAppendChatMessage(ev, 'conversation:c1', ['x', ev.id])).toBe(false);
  });
  it('rejects malformed events', () => {
    expect(shouldAppendChatMessage(null, 'conversation:c1', [])).toBe(false);
    expect(shouldAppendChatMessage({}, 'conversation:c1', [])).toBe(false);
    expect(shouldAppendChatMessage({ ...ev, content: '' }, 'conversation:c1', [])).toBe(false);
    expect(shouldAppendChatMessage({ ...ev, id: 5 }, 'conversation:c1', [])).toBe(false);
    expect(shouldAppendChatMessage({ ...ev, conversationId: undefined }, 'conversation:c1', [])).toBe(false);
  });
});
