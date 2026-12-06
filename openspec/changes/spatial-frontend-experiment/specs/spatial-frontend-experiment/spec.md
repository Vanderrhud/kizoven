## ADDED Requirements

### Requirement: Isolated spatial experiment
The public website SHALL expose an experimental route without replacing the existing homepage.

#### Scenario: Enter the experiment
- **WHEN** a visitor opens the experimental route
- **THEN** the portal and an activation control are presented

### Requirement: Accessible navigation
The experiment SHALL offer HTML controls for station selection and workspace access independent of the graphics renderer.

#### Scenario: Graphics unavailable
- **WHEN** WebGL is unavailable
- **THEN** the visitor can still activate the portal and access the workspace

#### Scenario: Reduced motion
- **WHEN** the visitor prefers reduced motion
- **THEN** the activation delay and animated shader motion are reduced
