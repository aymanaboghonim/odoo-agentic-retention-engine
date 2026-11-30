---
name: architecture-diagrams
description: 'Use when adding, changing or reviewing an architecture diagram (C1 context, C2 container, C3 component, deployment, or a run flow) in docs/architecture or the README, or when a change adds a process, data store, external system, or connection that a diagram shows. Gives the C4 level rules, the Mermaid notation, and the check of every arrow against code or Terraform.'
---

# Architecture diagrams

C4 levels drawn as Mermaid `flowchart` diagrams ([ADR-0011](../../../docs/adr/0011-flowchart-diagrams-in-mermaid.md)). Notation facts: `F-109` in the [facts register](../../../docs/facts-register.md).

## Levels

| Diagram | Scope | Shows | Never shows |
| :-- | :-- | :-- | :-- |
| C1 context | The engine | People, the engine as one box, external systems | Processes, databases, modules |
| C2 container | The engine | Applications and data stores (a C4 container is not a Docker container) | Modules, AWS resources |
| C3 component | One container | Modules inside that container, and what they touch directly | Components of another container; a person as a component |
| Deployment | One environment | Nodes, container instances, infrastructure | Modules |
| Run flow (C4 dynamic) | One use case | Steps in order, and who starts each | Static structure |

## Notation

- Heading: diagram type and scope. Inside the diagram: one titled outer subgraph, and under it a `Key` subgraph with one box per color used, linked with `~~~`, so it shows in fullscreen. Do not set `linkStyle default` (it makes `~~~` links visible). Give subgraphs a transparent fill, and check the light and dark themes.
- Element: `"<b>Name</b><br/>[Type: technology]<br/>short purpose"`. People and software systems need no technology. Types: `[Person]`, `[Software system]` (ours), `[External system]`, `[Container: ...]`, `[Component]`. One element per system.
- Arrow: one direction, from the caller, with a verb and the protocol, for example `reads carts<br/>[SQL, read-only]`.
- `flowchart TB` with `direction LR` or `TB` in the outer subgraph, about ten nodes. Split before it gets crowded. Start with the same compact `%%{init}%%` line as the existing diagrams, and aim for landscape: C1, C2 and the run flow should fit one laptop screen; C3 and deployment may scroll.
- Planned parts never mix with built ones. Put them in a separate diagram whose title says "planned, not built".

## Check before you commit

1. Every element exists: a module in `src/engine/`, or a container in `deploy/terraform/mvp/ecs.tf`.
2. Every arrow has a source: a call, an import, a `links` entry, an environment variable or a secret. A container without the secret does not make the call.
3. Names match the code and the other diagrams.
4. The prose around the diagram says the same thing.
5. It renders in the GitHub preview.
