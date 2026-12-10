import React, { useEffect, useState } from 'react';
import { GlassCard } from '@/components/ui';
import AIProviderPanel from '@/components/settings/AIProviderPanel';
import VoiceClonePanel from '@/components/voice/VoiceClonePanel';
import { Dot, NotAvailable, Row, buttonStyle, gridStyle, mutedText } from './parts';
import type { DiscordStatus, LocalAiStatus, VoiceGenConfig } from './lib';

export interface ConnectionsProps {
  localAi: LocalAiStatus | null;
  discord: DiscordStatus | null;
  /** null when the managed OpenCode server is not running. */
  opencodeUrl: string | null;
  delegationCount: number | null;
  voiceConfig: VoiceGenConfig | null;
  /** Local routing flags from /system/inference-config; null until the first fetch. */
  routing: { local_mode_enabled: boolean; sglang_enabled: boolean } | null;
  onToggleLocal: () => void;
  onToggleSglang: () => void;
  onApplyVoice: (cfg: VoiceGenConfig) => void;
}

function Slider({ label, value, min, max, step, onChange, disabled }: {
  label: string; value: number; min: number; max: number; step: number; onChange: (v: number) => void; disabled?: boolean;
}) {
  return (
    <label style={{ display: 'grid', gridTemplateColumns: '70px 1fr 48px', alignItems: 'center', gap: 'var(--space-3)', fontSize: 13 }}>
      <span style={{ color: 'var(--text-muted)' }}>{label}</span>
      <input type="range" min={min} max={max} step={step} value={value} disabled={disabled}
        onChange={(e) => onChange(parseFloat(e.target.value))} style={{ minWidth: 0 }} />
      <span className="tabular-nums" style={{ textAlign: 'right' }}>{Number.isInteger(step) ? value : value.toFixed(2)}</span>
    </label>
  );
}

export function VoiceCard({ localAi, config, onApply }: { localAi: LocalAiStatus | null; config: VoiceGenConfig | null; onApply: (c: VoiceGenConfig) => void }) {
  const [cfg, setCfg] = useState<VoiceGenConfig>(config ?? { temperature: 0.9, top_p: 1.0, top_k: 50 });
  useEffect(() => { if (config) setCfg(config); }, [config]);
  const qwenUp = !!localAi?.qwen3_tts_available;
  return (
    <GlassCard title="Voice" accent="emotion">
      <div style={{ display: 'flex', gap: 'var(--space-5)', flexWrap: 'wrap' }} data-field="voice-availability">
        <Dot ok label="Edge (cloud)" />
        <Dot ok={localAi ? qwenUp : null} label="Qwen3" />
        <Dot ok={localAi ? !!localAi.fishaudio_available : null} label="FishAudio" />
      </div>
      <div style={{ ...mutedText, margin: 'var(--space-3) 0' }}>
        Generation config for Qwen3-TTS. The voice picker lives in /chat.
      </div>
      <div style={{ display: 'flex', flexDirection: 'column', gap: 'var(--space-2)' }}>
        <Slider label="Temp" value={cfg.temperature} min={0.1} max={2} step={0.05} disabled={!qwenUp} onChange={(v) => setCfg({ ...cfg, temperature: v })} />
        <Slider label="Top-p" value={cfg.top_p} min={0.1} max={1} step={0.05} disabled={!qwenUp} onChange={(v) => setCfg({ ...cfg, top_p: v })} />
        <Slider label="Top-k" value={cfg.top_k} min={1} max={200} step={1} disabled={!qwenUp} onChange={(v) => setCfg({ ...cfg, top_k: v })} />
      </div>
      <div style={{ marginTop: 'var(--space-3)' }}>
        <button type="button" data-action="apply-voice" disabled={!qwenUp} onClick={() => onApply(cfg)} style={{ ...buttonStyle('emotion'), opacity: qwenUp ? 1 : 0.5 }}>Apply</button>
        {!qwenUp && <span style={{ ...mutedText, marginLeft: 'var(--space-3)' }}>Qwen3-TTS server not reachable</span>}
      </div>
    </GlassCard>
  );
}

export function ConnectionsSection(p: ConnectionsProps) {
  const { localAi, discord } = p;
  const guilds = discord?.connected_guilds.length ?? 0;
  const discordUp = discord ? discord.status === 'connected' || discord.status === 'online' || guilds > 0 : null;
  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 'var(--space-4)', minWidth: 0 }} data-section="connections">
      <div style={gridStyle(320)}>
        <div style={{ display: 'flex', flexDirection: 'column', gap: 'var(--space-4)', minWidth: 0 }}>
          <NotAvailable label="Cloud providers" note="needs a provider health probe" />
          <GlassCard title="OpenCode" accent="tools">
            <Row>
              <Dot ok={p.opencodeUrl !== null} label={p.opencodeUrl ? 'running' : 'not running'} />
              <a href="/workbench" style={{ fontSize: 12, color: 'var(--text-muted)', textDecoration: 'none' }}>Workbench &rsaquo;</a>
            </Row>
            <div className="tabular-nums" style={{ ...mutedText, marginTop: 'var(--space-2)' }} data-field="opencode-detail">
              {p.opencodeUrl ?? 'no managed server'}{p.delegationCount !== null ? ` · ${p.delegationCount} delegations` : ''}
            </div>
          </GlassCard>
          <NotAvailable label="MCP servers" note="needs an MCP status endpoint" />
          <GlassCard title="Discord" accent="decisions">
            <Row>
              <Dot ok={discordUp} label={discord ? discord.status : 'unknown'} />
              <a href="/discord" style={{ fontSize: 12, color: 'var(--text-muted)', textDecoration: 'none' }}>Discord page &rsaquo;</a>
            </Row>
            <div style={{ ...mutedText, marginTop: 'var(--space-2)' }} data-field="discord-detail">
              {discord ? `${discord.bot_user ?? 'no bot user'} · ${guilds} guilds · ${discord.config.enabled ? 'enabled' : 'disabled'}` : 'no data'}
            </div>
          </GlassCard>
        </div>

        <div style={{ display: 'flex', flexDirection: 'column', gap: 'var(--space-4)', minWidth: 0 }}>
          <GlassCard title="Local inference (Ollama)" accent="memory">
            <Row>
              <Dot ok={localAi ? localAi.ollama_available : null} label={localAi ? (localAi.ollama_available ? 'up' : 'down') : 'checking'} />
              <span style={{ ...mutedText, overflowWrap: 'anywhere' }}>{localAi?.ollama_url}</span>
            </Row>
            <div style={{ display: 'flex', gap: 'var(--space-2)', marginTop: 'var(--space-3)', flexWrap: 'wrap' }}>
              <button type="button" data-action="toggle-local" disabled={!p.routing} onClick={p.onToggleLocal}
                style={buttonStyle('memory', !!p.routing?.local_mode_enabled)} aria-pressed={!!p.routing?.local_mode_enabled}>LOCAL</button>
              <button type="button" data-action="toggle-sglang" disabled={!p.routing} onClick={p.onToggleSglang}
                style={buttonStyle('goals', !!p.routing?.sglang_enabled)} aria-pressed={!!p.routing?.sglang_enabled}>SGLANG</button>
              <span style={{ ...mutedText, alignSelf: 'center' }}>runtime only, lost on restart</span>
            </div>
            <div className="tabular-nums" style={{ ...mutedText, marginTop: 'var(--space-3)' }} data-field="local-models">
              {localAi && localAi.ollama_models.length > 0
                ? localAi.ollama_models.map((m) => `${m.name}${m.size ? ` ${(m.size / 1073741824).toFixed(1)}GB` : ''}`).join('   ')
                : 'no local models'}
            </div>
          </GlassCard>
          <VoiceCard localAi={localAi} config={p.voiceConfig} onApply={p.onApplyVoice} />
        </div>
      </div>
      <GlassCard title="Models and pull" accent="memory"><AIProviderPanel defaultOpen /></GlassCard>
      <GlassCard title="Clone lab" accent="emotion"><VoiceClonePanel /></GlassCard>
    </div>
  );
}
