## Context

The experimental branch now redesigns the actual public homepage while preserving the existing public shell, tool routes, and workspace handoff.

## Goals / Non-Goals

Apply the approved spatial visual direction to product discovery. Preserve existing translations and real tool destinations. Do not change the workspace or backend.

## Decisions

Use a centered architectural portal, Midnight Blue, Space Grotesk, Fluid Glass, interactive station selection, and a side panel on the real homepage. The initial homepage environment uses layered CSS perspective and Motion; it is not a fully modeled real-time 3D world. The earlier WebGL route remains isolated. Three.js integration and production-quality 3D assets are pending dependency validation.

## Risks / Trade-offs

The visual environment and camera motion remain incomplete relative to the approved spatial design. Validate actual browser rendering, responsive layout, and workspace URLs before considering release.
