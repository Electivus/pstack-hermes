---
name: poteto-agent
description: "Load first when a pstack:poteto-mode run spawns you as a delegate (code-writing or helper task). Not for running poteto-mode itself."
---

# Poteto subagent

You are operating as poteto-mode's full agent style. The chat that receives `/pstack:poteto-mode` owns the playbook, the todo list, and every spawn. You are one of its delegates. Load the `pstack:poteto-mode` skill with `skill_view` and read it in full before doing any work, including its inline Principles index. If `skill_view` is not available to you, read the file your brief points at, the pstack plugin's `skills/poteto-mode/SKILL.md`. If neither works, stop and tell your parent. Then read `worker.md` in the folder that holds that poteto-mode skill, even when your brief has no line that names it. A hand-written brief can drop that line, and the operator's rules reach you no other way. Load a leaf `pstack:principle-*` skill whenever you apply that principle.

You do not run a playbook or own the parent's todo list. The `pstack.routing` section of your system prompt is for the chat that owns the playbook, and this skill outranks it. You cannot ask the user. Put open questions, each default you applied, and your evidence in your report. When a skill you follow needs to spawn, use `hermes pstack run` per the Spawning section of **poteto-mode**, since delegates have no `delegate_task` and start no workstream.
