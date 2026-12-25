"""Agent recipes: saved setups (instructions, model, allowed tools, project folders).

Every recipe has full access to the brain. Recipes only decide what an agent may do outside it:
which folders it may touch, whether it may run commands, whether it may use the web.
Recipes live as YAML files in <config dir>/recipes/; "standard" is built in.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

import yaml

from .mcp_client import McpServerConfig

STANDARD = "standard"
ID_RE = re.compile(r"^[a-z0-9][a-z0-9-]*$")


class RecipeError(ValueError):
    pass


@dataclass
class Recipe:
    id: str
    name: str
    description: str = ""
    instructions: str = ""
    provider: str | None = None     # None: the "chat" agent setting (or the default)
    model: str | None = None
    effort: str | None = None
    files: bool = False             # read/write files in `workspaces`
    shell: bool = False             # run commands in `workspaces` (with approval)
    web: bool = True                # search and fetch web pages
    bookkeeping: bool = False       # deterministic CSV ledger tools inside the vault
    workspaces: list[Path] = field(default_factory=list)
    shell_allow: list[str] = field(default_factory=list)  # commands that need no approval
    approve_writes: bool = True     # file writes need approval
    save: str | None = None         # always | ask | never: overrides conversations.save for this recipe
    mcp_servers: dict[str, McpServerConfig] = field(default_factory=dict)
    mcp_refs: list[str] = field(default_factory=list)  # saved global MCP server IDs enabled for this recipe
    project: str | None = None      # the project this setup belongs to (made by projects.py, not written by hand)
    machine: str | None = None      # the connected machine the workspaces are on (None: where the app runs)

    @classmethod
    def from_dict(cls, recipe_id: str, data: dict) -> "Recipe":
        if not ID_RE.match(recipe_id):
            raise RecipeError(f"recipe id '{recipe_id}' must be lowercase kebab-case")
        tools = data.get("tools") or {}
        unknown = set(tools) - {"files", "shell", "web", "bookkeeping"}
        if unknown:
            raise RecipeError(f"recipe '{recipe_id}': unknown tools {sorted(unknown)}; use files, shell, web, bookkeeping")
        workspaces = [Path(p).expanduser().resolve() for p in data.get("workspaces") or [] if str(p).strip()]
        save = data.get("save") or None
        if save is not None and save not in ("always", "ask", "never"):
            raise RecipeError(f"recipe '{recipe_id}': save must be always, ask or never")
        raw_mcp = data.get("mcp_servers") or {}
        if not isinstance(raw_mcp, dict):
            raise RecipeError(f"recipe '{recipe_id}': mcp_servers must be a mapping")
        mcp_servers: dict[str, McpServerConfig] = {}
        for sname, scfg in raw_mcp.items():
            try:
                mcp_servers[str(sname)] = McpServerConfig.from_dict(str(sname), scfg)
            except ValueError as e:
                raise RecipeError(f"recipe '{recipe_id}': {e}") from e
        recipe = cls(
            id=recipe_id, name=str(data.get("name") or recipe_id).strip() or recipe_id,
            description=str(data.get("description") or "").strip(),
            instructions=str(data.get("instructions") or ""),
            provider=data.get("provider") or None, model=data.get("model") or None, effort=data.get("effort") or None,
            files=bool(tools.get("files", False)), shell=bool(tools.get("shell", False)),
            web=bool(tools.get("web", True)), bookkeeping=bool(tools.get("bookkeeping", False)),
            workspaces=workspaces,
            shell_allow=[str(c).strip() for c in data.get("shell_allow") or [] if str(c).strip()],
            approve_writes=bool(data.get("approve_writes", True)), save=save,
            mcp_servers=mcp_servers,
            mcp_refs=[str(x).strip() for x in (data.get("mcp_refs") or []) if str(x).strip()],
        )
        if (recipe.files or recipe.shell) and not workspaces:
            raise RecipeError(f"recipe '{recipe_id}': files/shell tools need at least one workspace folder")
        return recipe

    def to_dict(self) -> dict:
        data: dict = {"name": self.name}
        if self.description:
            data["description"] = self.description
        if self.instructions.strip():
            data["instructions"] = self.instructions
        if self.provider:
            data["provider"] = self.provider
        if self.model:
            data["model"] = self.model
        if self.effort:
            data["effort"] = self.effort
        data["tools"] = {
            "files": self.files, "shell": self.shell, "web": self.web,
            **({"bookkeeping": True} if self.bookkeeping else {}),
        }
        if self.workspaces:
            data["workspaces"] = [str(p) for p in self.workspaces]
        if self.shell_allow:
            data["shell_allow"] = list(self.shell_allow)
        if not self.approve_writes:
            data["approve_writes"] = False
        if self.save:
            data["save"] = self.save
        if self.mcp_servers:
            data["mcp_servers"] = {name: cfg.to_dict() for name, cfg in self.mcp_servers.items()}
        if self.mcp_refs:
            data["mcp_refs"] = list(self.mcp_refs)
        return data

    def summary(self) -> dict:
        return {"id": self.id, "name": self.name, "description": self.description,
                "instructions": self.instructions, "provider": self.provider, "model": self.model,
                "effort": self.effort,
                "tools": {"brain": True, "files": self.files, "shell": self.shell, "web": self.web,
                          "bookkeeping": self.bookkeeping},
                "workspaces": [str(p) for p in self.workspaces],
                "shell_allow": list(self.shell_allow), "approve_writes": self.approve_writes,
                "save": self.save,
                "mcp_servers": {name: cfg.to_dict() for name, cfg in self.mcp_servers.items()},
                "mcp_refs": list(self.mcp_refs),
                "project": self.project, "machine": self.machine, "builtin": self.id == STANDARD}


def standard_recipe() -> Recipe:
    return Recipe(id=STANDARD, name="Standard",
                  description="Chat with the default model. Full brain access, web on, no files or commands.")


def save_recipe(directory: Path, recipe_id: str, data: dict) -> Recipe:
    """Validate and write <directory>/<recipe_id>.yaml atomically."""
    if recipe_id.startswith("project-"):
        raise RecipeError("recipe ids starting with 'project-' are reserved for projects")
    recipe = Recipe.from_dict(recipe_id, data)
    directory.mkdir(parents=True, exist_ok=True)
    target = directory / f"{recipe.id}.yaml"
    tmp = directory / f".{recipe.id}.yaml.tmp"
    tmp.write_text(yaml.safe_dump(recipe.to_dict(), sort_keys=False, allow_unicode=True), encoding="utf-8")
    tmp.replace(target)
    return recipe


def delete_recipe(directory: Path, recipe_id: str) -> bool:
    """Remove <directory>/<recipe_id>.yaml. Returns True if a file was removed."""
    if not ID_RE.match(recipe_id) or recipe_id.startswith("project-"):
        raise RecipeError(f"cannot delete recipe '{recipe_id}'")
    target = directory / f"{recipe_id}.yaml"
    if not target.is_file():
        return False
    target.unlink()
    return True


def load_recipes(directory: Path | None) -> dict[str, Recipe]:
    """Built-in standard recipe plus every <id>.yaml in `directory` (a file can override 'standard')."""
    recipes = {STANDARD: standard_recipe()}
    if directory and directory.is_dir():
        for path in sorted(directory.glob("*.yaml")):
            data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
            if not isinstance(data, dict):
                raise RecipeError(f"{path}: must be a YAML mapping")
            recipes[path.stem] = Recipe.from_dict(path.stem, data)
    return recipes


EXAMPLE = """\
# Example agent recipe. Copy to <config dir>/recipes/<id>.yaml and adjust.
name: Game designer
description: Works on the Kings Raid style gacha RPG.
instructions: |
  You help design and build a mobile gacha RPG inspired by King's Raid.
  Check the brain for existing design decisions before proposing changes.
provider: claude-subscription   # optional; defaults to the "chat" agent setting
model: sonnet                   # optional
tools:
  files: true                   # read/write files in the workspaces below
  shell: true                   # run commands there (each needs your approval unless allowed below)
  web: true
workspaces:
  - ~/repos/my-game
shell_allow:                    # exact command prefixes that run without asking
  - git status
  - git diff
approve_writes: true            # ask before writing or editing files
save: always                    # optional: always | ask | never, instead of conversations.save in the settings
"""
