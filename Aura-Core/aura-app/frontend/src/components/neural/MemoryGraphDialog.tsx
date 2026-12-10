import React, { useEffect } from 'react';
import { X } from 'lucide-react';
import { Constellation } from '@/components/inspector/Constellation';

interface MemoryGraphDialogProps {
  open: boolean;
  onClose: () => void;
}

/** Chat pop-up for the memory constellation (P2-16 replaces the old D3 memory graph). */
export default function MemoryGraphDialog({ open, onClose }: MemoryGraphDialogProps) {
  useEffect(() => {
    const handler = (e: KeyboardEvent) => { if (e.key === 'Escape') onClose(); };
    if (open) window.addEventListener('keydown', handler);
    return () => window.removeEventListener('keydown', handler);
  }, [open, onClose]);

  if (!open) return null;

  return (
    <div
      className="fixed inset-0 z-[9999] flex items-center justify-center"
      style={{ background: 'rgba(0,0,0,0.6)', backdropFilter: 'blur(8px)' }}
      onClick={(e) => { if (e.target === e.currentTarget) onClose(); }}
    >
      <div
        role="dialog"
        aria-label="Memory constellation"
        className="glass-panel overflow-auto"
        style={{ width: 'min(1200px, calc(100vw - 64px))', maxHeight: 'calc(100vh - 64px)', padding: 'var(--space-5)' }}
      >
        <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: 'var(--space-4)' }}>
          <a href="/inspector" style={{ color: 'var(--text-muted)', fontSize: 12 }}>Open in the Mind Inspector</a>
          <button onClick={onClose} className="glass-btn-icon w-8 h-8" title="Close"><X size={14} /></button>
        </div>
        <Constellation />
      </div>
    </div>
  );
}
