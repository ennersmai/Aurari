import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import SpiralAvatar from "../../components/SpiralAvatar";
import { expect, it, vi } from "vitest";
import * as THREE from "three";
import { bindPortrait, disposePortrait } from "../portraitRig";
import { PlaceholderHead } from "../placeholderHead";

it("renders a spiral without a graphics context for message icons and GPU fallback", () => {
  const html = renderToStaticMarkup(createElement(SpiralAvatar, { size: 34, staticIcon: true }));
  expect(html).toContain("<svg");
  expect(html).toContain("<polyline");
  expect(html).not.toContain("<canvas");
});

it("returns the placeholder to neutral when a channel disappears", () => {
  const head = new PlaceholderHead();
  const rig = bindPortrait(head.getMesh());
  rig.apply({ browInnerUp: 0.8 });
  expect(head.getShape("browInnerUp")).toBe(0.8);
  rig.apply({});
  expect(head.getShape("browInnerUp")).toBe(0);
  disposePortrait(rig.pivot);
});

it("remaps, clamps and releases a shared multi-mesh portrait", () => {
  const group = new THREE.Group();
  const a = new THREE.Mesh();
  const b = new THREE.Mesh(a.geometry, a.material);
  const dispose = vi.spyOn(a.geometry, "dispose");
  group.add(a, b);
  expect(() => bindPortrait(group)).toThrow(/ARKit/);
  for (const mesh of [a, b]) {
    mesh.morphTargetDictionary = { JawOpenExport: 0 };
    mesh.morphTargetInfluences = [0];
  }
  const rig = bindPortrait(group, { jawOpen: "JawOpenExport" });
  rig.apply({ jawOpen: 2 });
  expect(a.morphTargetInfluences).toEqual([1]);
  expect(b.morphTargetInfluences).toEqual([1]);
  disposePortrait(rig.pivot);
  expect(dispose).toHaveBeenCalledOnce();
});
