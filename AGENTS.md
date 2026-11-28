# Boltagon's Hoard

Follow the workspace criteria in CRITERIOS.md, MEMORY.md and AGENTS.md in the development root. Use an isolated worktree and explicit Agora path locks. Do not add evidence or private data to Git.

The versioned entry point is POST /api/dictation/understand. Keep its schema, HTTP route, agent tools and Python and JavaScript clients compatible. Keep dictation stateless and leave application actions to the caller. Feature-specific parsing belongs in the rules package. Vendor Hoard Link with the Hub's sync_vendored.py. Use temporary data, isolated transcription doubles and the approved hidden launcher for live checks.
