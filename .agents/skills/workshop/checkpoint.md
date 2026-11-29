# Feature checkpoint template

Place the block below in an approved feature spec. Record the human approval and the real Git checkout and base. List exact candidate paths. Workshop excludes the current spec and the project index from the candidate automatically. Resolve each workflow skill to its approved project instructions or a focused copy approved for this run.

For the supervised path, record `"supervised": true` on the approval and set `provider_sharing` to true for build and review only after Wisdom approves their exact data scopes. See [supervised.md](supervised.md).

<!-- workshop:checkpoint -->
```json
{
  "version": 1,
  "checkout": "<absolute path>",
  "branch": "workshop/<feature>",
  "base": "<full Git commit ID>",
  "landing_ref": "refs/heads/main",
  "task": "<spec or task ID>",
  "stage": "build",
  "next": "Build the approved task.",
  "approval": {"by": "<human>", "at": "<time>", "partial": false},
  "criteria": {"AC-1": "<observable outcome>"},
  "paths": ["src/example.py"],
  "local_records": ["docs/PROJECT.md"],
  "skills": {
    "build": {"name": "/build", "instructions": "docs/skills/build.md"},
    "prove": {"name": "/prove", "instructions": "docs/skills/prove.md"},
    "test": {"name": "/test", "instructions": "docs/skills/test.md"},
    "review": {"name": "/review", "instructions": "docs/skills/review.md"},
    "show": {"name": "/show-me", "instructions": "docs/skills/show-me.md"},
    "memory": {"name": "/project-memory", "instructions": "docs/skills/project-memory.md"}
  },
  "access": {
    "build": {"read_paths": ["src/example.py"], "write_paths": ["src/example.py"], "provider_sharing": false},
    "prove": {"read_paths": ["src/example.py"], "write_paths": [], "provider_sharing": false},
    "test": {"read_paths": ["src/example.py"], "write_paths": [], "provider_sharing": false},
    "review": {"read_paths": [], "write_paths": [], "provider_sharing": false},
    "show": {"read_paths": [], "write_paths": [], "provider_sharing": false}
  },
  "history": [],
  "results": {}
}
```
<!-- /workshop:checkpoint -->
