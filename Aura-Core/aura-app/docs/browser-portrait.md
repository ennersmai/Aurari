# Browser portrait integration

The chat page passes the current cognitive state into `frontend/src/avatar/AvatarStage.tsx`. Three.js renders the portrait on the client through WebGL. The stage stays off by default. This is a browser asset path for a prepared MetaHuman export. It does not execute Unreal Engine, RigLogic, DNA files or strand grooms in the browser.

## Local preview

1. Place an authorized, self-contained GLB in `frontend/public/avatars/portrait.glb`. This directory is ignored by Git. Files under public are served to anyone who can reach the frontend.
2. Add the following lines to `frontend/.env.local` and restart the frontend or rebuild it for production.

```dotenv
NEXT_PUBLIC_AVATAR_STAGE=1
NEXT_PUBLIC_AVATAR_GLB=/avatars/portrait.glb
```

3. Open chat. With no GLB, the procedural head remains available. A failed asset load keeps that head and logs a warning. A renderer failure or lost graphics context restores a static SVG spiral. Small message icons also use SVG to avoid one WebGL context per message. Set the stage flag to 0 and restart to disable 3D.

## Export contract

Use a front-facing head or bust, Y up, facing the positive Z camera. Bake the facial deformation needed by the browser to named morph targets. Use ARKit names from `src/avatar/controller/channels.ts` or set scene extras `arkitMap` to a dictionary mapping each canonical name to one exported name. For example, `{"arkitMap":{"jawOpen":"JawOpenExport"}}`. Identical targets on multiple meshes receive the same weight. Unmapped targets retain their exported values. Use standard glTF materials and embedded textures. No Draco, KTX2 or external resource setup is provided.

The stage centers and scales the whole model. Export only the portrait and exclude distant scene geometry. The pivot approximates tilt and gaze. A rig-specific adapter is still needed for separate neck and eye joints. The stage consumes cognitive state and controller defaults. Live speech visemes, emotion deviations, gestures and calibrated eye tracking still need integration.

## Acceptance checks for the real asset

Validate neutral, blink, jaw and asymmetric brows. Check hair and skin under the stage lighting. Measure frame times and GPU memory on the intended hardware, test repeated chat navigation and background tabs, and test a missing asset and unavailable WebGL. The chat portrait currently occupies 64 CSS pixels in width. Choose the final portrait framing and size with the real asset. Evaluate WebGPU separately if profiling warrants a second renderer.
