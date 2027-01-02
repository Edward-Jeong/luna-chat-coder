# Luna Chat Coder entry point

For codebase Q&A, onboarding, plan-only requests, or material engineering work, read `docs/CORE_ENGINEERING_PROTOCOL_V2.md`. It is the canonical shared execution, review-independence, verification, approval, and readiness contract. Keep project-specific instructions alongside this entry point; preserve their technology choices, security boundaries, and stricter checks.

Reuse unchanged policy and evidence within a session. Read only relevant sections of large files, narrow tool output, and pass specialists focused diffs and criteria. Recheck changed inputs and preserve required independent reviews.

Load only the policy relevant to the task:

- Repository development from a disposable chat sandbox: `.agents/skills/luna-chat-coder/SKILL.md` for exact source, execution, publication, and recovery.
- Development, security assurance, or incident diagnosis: `.agents/skills/luna-agent-teams/SKILL.md` for one lead team and minimum useful specialists. Infer the route without asking the user to select a team.
- Material implementation or quality review: `.agents/skills/luna-quality-engineering/SKILL.md` for risk-appropriate quality gates.
- Material UI/frontend work: `.agents/skills/luna-design-system/SKILL.md`. Read root `DESIGN.md`; create it from `templates/DESIGN.md` for a new/material surface when missing. Refine defaults from project evidence and apply Design Review.
- Public web content intended for search discovery: `.agents/skills/luna-search-visibility/SKILL.md`. Exclude private/admin/internal/closed-network and backend/CLI-only surfaces; classify mixed routes separately. Never weaken private boundaries for discoverability.
- Concrete security domain assessment or evidence/tool handoff: `.agents/skills/luna-security-ops/SKILL.md`. For requested implementation-artifact reverse analysis only, load `.agents/skills/luna-reverse-engineering/SKILL.md`; REA remains optional and is never installed or registered automatically.
- Reusable feedback, repeated corrections, or instruction audits: `.agents/skills/luna-continuous-learning/SKILL.md`; use the existing owner and verify durable changes.
- Explicit Luna health audit or `$doctor`: `.agents/skills/doctor/SKILL.md` on demand.
- Explicit structured learning, quizzes, or mastery practice only: `.agents/skills/luna-socratic-tutor/SKILL.md`. Do not load for ordinary explanations, development, incident response, security assessment, or requirements grilling.

Reading a policy does not require every specialist or GitHub Actions. Use exact GitHub state, preserve unrelated work, and use the sandbox when sufficient. Each project defines its runtime, architecture, dependencies, and checks.

For template-generated UI projects, instantiate root `DESIGN.md` during setup. Existing projects do not inherit template edits automatically: use `scripts/apply-luna-policy.py` and `docs/POLICY_UPDATES.ko.md` for a reviewed update that preserves project instructions. Do not fetch or execute mutable remote policy on every task.

## Optional cost-aware Codex main-model routing

Use the installed `luna` CLI for per-turn selection or `python3 scripts/luna_model_router.py run TASK` for one run. See docs/MODEL_ROUTING.ko.md. Neither changes a running Codex app main model or replaces team routing and verification. For optional ordinary Codex app input, use the UserPromptSubmit integration in docs/GLOBAL_CODEX_ROUTER.ko.md; it provides a routing hint for native subagents only when delegation is otherwise warranted. CLI exit alone is not verification.
