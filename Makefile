# Forwards to tasks.py, so the commands are the same on Windows without make: uv run tasks.py <command>
.PHONY: doctor db-role up down logs test check smoke
doctor db-role up down logs test check smoke:
	uv run tasks.py $@
