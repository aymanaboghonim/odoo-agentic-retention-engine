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
- `flowchart TB`: one titled outer subgraph, and the `Key` under it. CI-10 (`scripts/check_diagrams.py`) enforces the pinned layout, the key, at most 14 nodes and 12 arrows.
- Planned parts never mix with built ones. Put them in a separate diagram whose title says "planned, not built".

## Layout that a reader can scan

The reader sees GitHub, not your renderer. GitHub scales a diagram to its column and never reflows it, and it does not publish its Mermaid version (`F-110`). Mermaid 12 changed the default layout, look and text wrapping, so a diagram tuned in Mermaid 11 can double in height. Lesson from #213: do not trust one renderer.

1. **Pin.** Copy the front matter from `scripts/check_diagrams.py` (`PIN`). Do not use `%%{init}%%`.
2. **Budget.** Rendered at about 784 px wide: at most about 600 px high, with text still readable. Fitting by shrinking the text is not a fix.
3. **Shapes that work.** A fan (one box in the middle, neighbors in one column), or rows of three boxes that link row to row (the README run flow). No arrow may pass behind a box.
4. **Split by purpose** before adding a tenth arrow or a second hub. Details that do not change the picture go into a table or a sentence below.
5. **Direction trap.** A subgraph's `direction` is ignored when its nodes link outside it. Link subgraph to subgraph.
6. **Short text.** A purpose of about 25 characters, one line.
7. **Render in both versions**, dark and light, and look at each picture:

   ```bash
   npx -y @mermaid-js/mermaid-cli@12.2.0 -i docs/architecture/system-overview.md -o <dir>/out.md -e png -t dark -b "#0d1117"
   npx -y @mermaid-js/mermaid-cli@11.17.1 -i docs/architecture/system-overview.md -o <dir>/out.md -e png
   ```

   Then check the GitHub preview on a laptop before merge. It is the only real test.

## Check before you commit

1. Every element exists: a module in `src/engine/`, or a container in `deploy/terraform/mvp/ecs.tf`.
2. Every arrow has a source: a call, an import, a `links` entry, an environment variable or a secret. A container without the secret does not make the call.
3. Names match the code and the other diagrams.
4. The prose around the diagram says the same thing.
5. It renders in the GitHub preview.
