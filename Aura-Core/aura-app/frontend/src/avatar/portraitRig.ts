import * as THREE from "three";
import { ARKIT_BLEND_SHAPES } from "./controller/channels";

/** A browser-exported portrait, with canonical ARKit keys or an export-specific remap. */
export function bindPortrait(root: THREE.Object3D, names: Record<string, string> = {}) {
  const bindings: { weights: number[]; index: number; channel: string }[] = [];
  root.traverse(object => {
    if (!(object instanceof THREE.Mesh)) return;
    const weights = object.morphTargetInfluences;
    if (!weights) return;
    for (const channel of ARKIT_BLEND_SHAPES) {
      const index = object.morphTargetDictionary?.[names[channel] ?? channel];
      if (index !== undefined && index >= 0 && index < weights.length) {
        bindings.push({ weights, index, channel });
      }
    }
  });
  if (!bindings.length) throw new Error("Portrait is missing ARKit morph targets");
  const pivot = new THREE.Group();
  pivot.add(root);
  return {
    pivot,
    apply(channels: Partial<Record<string, number>>) {
      for (const { weights, index, channel } of bindings) {
        const value = channels[channel] ?? 0;
        weights[index] = Number.isFinite(value) ? THREE.MathUtils.clamp(value, 0, 1) : 0;
      }
      const left = channels.eyeL ?? 0;
      const right = channels.eyeR ?? 0;
      pivot.rotation.set((left - right) / 2, (left + right) / 2, channels.head ?? 0);
    },
  };
}

export function disposePortrait(root: THREE.Object3D) {
  const resources = new Set<{ dispose(): void }>();
  root.traverse(object => {
    if (!(object instanceof THREE.Mesh)) return;
    resources.add(object.geometry);
    if (object instanceof THREE.SkinnedMesh) resources.add(object.skeleton);
    for (const material of [object.material].flat()) {
      resources.add(material);
      for (const value of Object.values(material)) {
        if (value instanceof THREE.Texture) resources.add(value);
      }
    }
  });
  resources.forEach(resource => resource.dispose());
  root.removeFromParent();
}

export async function loadPortrait(path: string) {
  const url = new URL(path, window.location.href);
  if (url.origin !== window.location.origin || !url.pathname.endsWith(".glb")) {
    throw new Error("Use a same-origin GLB portrait");
  }
  const { GLTFLoader } = await import("three/examples/jsm/loaders/GLTFLoader.js");
  const { scene } = await new GLTFLoader().loadAsync(url.href);
  try {
    const bounds = new THREE.Box3().setFromObject(scene);
    const size = bounds.getSize(new THREE.Vector3());
    // Include the nearest face of the bounds in the perspective fit, not just
    // the center plane. The stage uses a 45 degree vertical FOV at z = 2.2.
    const extent = Math.max(size.x * 1.3, size.y) + size.z * Math.tan(Math.PI / 8);
    if (!Number.isFinite(extent) || extent <= 0) throw new Error("Invalid portrait bounds");
    const rig = bindPortrait(scene, scene.userData.arkitMap);
    scene.position.sub(bounds.getCenter(new THREE.Vector3()));
    rig.pivot.scale.setScalar(1.55 / extent);
    return rig;
  } catch (error) {
    disposePortrait(scene);
    throw error;
  }
}
