import { describe, expect, it } from 'vitest';
import reducer, { addMessage } from './chatSlice';

describe('chatSlice addMessage (FU-06)', () => {
  it('ignores a message whose id is already shown', () => {
    let state = reducer(undefined, { type: '@@init' });
    const msg = { id: 'message:afterthought_x', role: 'assistant', content: 'Thinking about it more: ...' };
    state = reducer(state, addMessage({ ...msg }));
    state = reducer(state, addMessage({ ...msg }));
    expect(state.messages.filter((m: { id?: string }) => m.id === msg.id)).toHaveLength(1);
  });

  it('still adds messages without an id', () => {
    let state = reducer(undefined, { type: '@@init' });
    state = reducer(state, addMessage({ role: 'user', content: 'a' }));
    state = reducer(state, addMessage({ role: 'user', content: 'a' }));
    expect(state.messages).toHaveLength(2);
  });
});
