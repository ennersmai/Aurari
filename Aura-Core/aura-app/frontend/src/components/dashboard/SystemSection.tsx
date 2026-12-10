import React, { useState } from 'react';
import { GlassCard } from '@/components/ui';
import SystemConsole from '@/components/system/SystemConsole';
import SettingsPanel from '@/components/settings/SettingsPanel';
import type { SystemStateResponse } from '@/services/auraApiService';
import { NotAvailable, Row, buttonStyle, gridStyle, mutedText } from './parts';

export interface SystemProps {
  state: SystemStateResponse | null;
  busy: boolean;
  message: string | null;
  onSleep: () => void;
  onWake: () => void;
  onRestart: () => void;
}

export function SystemSection({ state, busy, message, onSleep, onWake, onRestart }: SystemProps) {
  const [confirming, setConfirming] = useState(false);
  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 'var(--space-4)', minWidth: 0 }} data-section="system">
      <div style={gridStyle(340)}>
        <GlassCard title="State" accent="decisions">
          <div className="tabular-nums" style={{ fontSize: 24, fontWeight: 600 }} data-field="system-state">{state ? state.state : 'unknown'}</div>
          <div style={{ display: 'flex', gap: 'var(--space-2)', marginTop: 'var(--space-4)', flexWrap: 'wrap' }}>
            <button type="button" data-action="sleep" disabled={busy} onClick={onSleep} style={buttonStyle('decisions')}>Sleep</button>
            <button type="button" data-action="wake" disabled={busy} onClick={onWake} style={buttonStyle('decisions')}>Wake</button>
            {!confirming ? (
              <button type="button" data-action="restart" disabled={busy} onClick={() => setConfirming(true)} style={buttonStyle('emotion')}>Restart</button>
            ) : (
              <Row>
                <span style={mutedText}>Restart the backend?</span>
                <button type="button" data-action="restart-confirm" disabled={busy} style={buttonStyle('emotion', true)}
                  onClick={() => { setConfirming(false); onRestart(); }}>Confirm</button>
                <button type="button" data-action="restart-cancel" style={buttonStyle()} onClick={() => setConfirming(false)}>Cancel</button>
              </Row>
            )}
          </div>
          {message && <div style={{ ...mutedText, marginTop: 'var(--space-3)' }} data-field="system-message">{message}</div>}
        </GlassCard>
        <NotAvailable label="Feature flags" note="needs an endpoint listing the *_enabled settings" />
      </div>

      <GlassCard title="Logs" accent="learning">
        <div style={{ ...mutedText, marginBottom: 'var(--space-3)' }}>
          Streams from the launcher log server on localhost:9876. Empty in a plain browser: launcher only.
        </div>
        <div style={{ height: 320, minWidth: 0 }} data-field="logs"><SystemConsole /></div>
      </GlassCard>

      <GlassCard title="Preferences (this browser)" accent="goals"><SettingsPanel defaultOpen /></GlassCard>
    </div>
  );
}
