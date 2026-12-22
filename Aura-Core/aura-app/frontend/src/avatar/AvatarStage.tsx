"use client";

/**
 * AvatarStage — the cognitive-layer avatar rendered with Three.js.
 *
 * Renders a GLB portrait or a code-built placeholder with ARKit morph targets driven
 * by the avatar controller each frame. Falls back to the spiral on any error.
 * Only renders when NEXT_PUBLIC_AVATAR_STAGE=1.
 */

import React, { useRef, useEffect, useState } from 'react';
import * as THREE from 'three';
import SpiralAvatar from '@/components/SpiralAvatar';
import { bindPortrait, disposePortrait, loadPortrait } from './portraitRig';
import { PlaceholderHead } from './placeholderHead';
import { AvatarController, CognitiveLayer } from '@/avatar/controller/index';

interface AvatarStageProps {
  size?: number;
  className?: string;
  cognitiveState?: string;
}

/** Check whether the avatar stage feature flag is enabled. */
function isAvatarStageEnabled(): boolean {
  if (typeof process === "undefined" || typeof process.env === "undefined") {
    return false;
  }
  return process.env.NEXT_PUBLIC_AVATAR_STAGE === "1";
}

/** Pixel ratio cap: 1.5 on narrow screens, 2.0 otherwise. */
function getPixelRatioCap(): number {
  if (typeof window === "undefined") return 1.5;
  return window.innerWidth < 640 ? 1.5 : 2.0;
}

export default function AvatarStage({ size = 200, className = "", cognitiveState = "attending" }: AvatarStageProps) {
  const [error, setError] = useState<Error | null>(null);
  const mountRef = useRef<HTMLDivElement>(null);
  const state = useRef(cognitiveState);
  state.current = cognitiveState;
  const enabled = isAvatarStageEnabled();

  useEffect(() => {
    const mount = mountRef.current;
    if (!enabled || !mount || error) return;
    let active = true;
    let frame = 0;
    let renderer: THREE.WebGLRenderer | undefined;
    let rig: ReturnType<typeof bindPortrait> | undefined;
    const lost = () => setError(new Error("WebGL context lost"));
    const fail = (cause: unknown) => setError(cause instanceof Error ? cause : new Error(String(cause)));
    try {
      const scene = new THREE.Scene();
      const camera = new THREE.PerspectiveCamera(45, 1 / 1.3, 0.1, 100);
      camera.position.z = 2.2;
      renderer = new THREE.WebGLRenderer({ antialias: true, alpha: true });
      renderer.setPixelRatio(Math.min(window.devicePixelRatio, getPixelRatioCap()));
      renderer.setSize(size, size * 1.3);
      renderer.domElement.addEventListener("webglcontextlost", lost);
      mount.appendChild(renderer.domElement);
      const light = new THREE.DirectionalLight(0xffffff, 0.8);
      light.position.set(1, 1, 1);
      scene.add(light, new THREE.AmbientLight(0xffffff, 0.6));
      rig = bindPortrait(new PlaceholderHead().getMesh());
      scene.add(rig.pivot);
      const path = process.env.NEXT_PUBLIC_AVATAR_GLB;
      if (path) {
        loadPortrait(path).then(next => {
          if (!active || !rig) return disposePortrait(next.pivot);
          disposePortrait(rig.pivot);
          rig = next;
          scene.add(next.pivot);
        }).catch(cause => console.warn("Keeping placeholder portrait", cause));
      }
      const controller = new AvatarController({ noiseSeed: 42 });
      controller.registerLayer(new CognitiveLayer());
      let last = performance.now();
      const animate = (now: number) => {
        if (!active || !renderer || !rig) return;
        try {
          const dt = Math.min(0.1, Math.max(0, (now - last) / 1000));
          last = now;
          rig.apply(controller.update(dt, { cognitiveState: state.current }).channels);
          renderer.render(scene, camera);
          frame = requestAnimationFrame(animate);
        } catch (cause) {
          fail(cause);
        }
      };
      frame = requestAnimationFrame(animate);
    } catch (cause) {
      fail(cause);
    }
    return () => {
      active = false;
      cancelAnimationFrame(frame);
      if (rig) disposePortrait(rig.pivot);
      renderer?.domElement.removeEventListener("webglcontextlost", lost);
      renderer?.domElement.remove();
      renderer?.dispose();
    };
  }, [enabled, size, error]);

  if (!enabled) return null;
  // If error, render the spiral fallback
  if (error) {
    console.error("AvatarStage error, falling back to spiral:", error);
    return <SpiralAvatar size={size} className={className} staticIcon />;
  }

  return (
    <div
      ref={mountRef}
      className={`avatar-stage ${className}`}
      style={{
        width: size,
        height: size * 1.3,
        borderRadius: '12px',
        overflow: 'hidden',
        background: '#0f0f14',
        display: 'flex',
        alignItems: 'center',
        justifyContent: 'center',
      }}
    />
  );
}
