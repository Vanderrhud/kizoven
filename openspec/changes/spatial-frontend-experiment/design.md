## Context

See the product and architecture documents. This is a reversible experiment, not a production redesign.

## Goals / Non-Goals

Validate the centered portal, Midnight Blue, Fluid Glass, and event-driven flow. Do not replace existing routes or adopt permanent dependencies without validation.

## Decisions

Use a procedural WebGL 2 shader for the first proof of concept, with React DOM controls and a CSS fallback. This temporary approach avoids changing the dependency lockfile before package installation can be verified. The hub and station scenes are placeholders; the intended Three.js pipeline, production models, and camera movement remain future work.

## Risks / Trade-offs

Shader performance and browser compatibility need real-device testing. The fallback preserves navigation but not the 3D effect.
