---
description: Swarm-like pattern — broad work split into independent parallel pieces
agent: orchestrator
---

Treat this as a **Swarm-like** pattern request: split the work into independent pieces with disjoint file ownership, run workers in parallel against one shared progress board, integrate sequentially at a single owner, and finish with a verifier pass.

$ARGUMENTS
