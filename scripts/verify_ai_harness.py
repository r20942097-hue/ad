#!/usr/bin/env python3
"""
verify_ai_harness.py (v5 — 2026-12-01)
Zero-dependency deterministic verifier for:
  1. Hardened AI environment configs (--env-home):
     - Claude Code (incl. .git/hooks deny, sandbox, disableSkillShellExecution)
     - Codex CLI (workspace-write, network_access=false, review read-only, default.rules guards)
     - Antigravity MCP (strictly ['context7']; OAuth URL or version-pinned package, never unpinned npx -y)
     - Zed (OS-aware path: %APPDATA%\\Zed or ~/.config/zed; telemetry off, auto_generate_thread_titles off)
     - ~/.npmrc (ignore-scripts=true, min-release-age >= 3)
     - ~/.gitconfig (transfer.fsckObjects=true)
  2. 4-repo Instruction Hygiene, Shadow-Rule Prevention & Invariants (--repo <path>):
     - Shadow/stale rule-file detector (.cursorrules, .windsurfrules, .clinerules, .rules)
     - Invisible Unicode / BiDi / Tag-block scanner (Rules File Backdoor defense)
     - AGENTS.md <= 100 lines & <= 32 KiB, NO_CHANGES_NEEDED, UNVERIFIED
     - CLAUDE.md strictly 1 line `@AGENTS.md` (when present)
     - .agents/skills/*/SKILL.md strict YAML frontmatter (name + description only),
       zero load-time `!` backtick shell execution, Verified Pitfalls <= 10 items
     - .github/workflows/*.yml/.yaml security audit (no pull_request_target,
       no write-all, explicit permissions, 40-char SHA pinning, no untrusted event expr)
     - manifest.json audit (DNR=0 permission check)
     - Fast JS/TS/HTML smoke scan: DNR=0, GainNode/createGain=0, zero DOM-XSS sinks,
       zero trailing whitespace

Exit code 0 = ALL CHECKS PASSED. Non-zero = FAIL (never claim verified).
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
from pathlib import Path

try:
    import tomllib  # Python 3.11+
except ImportError:
    tomllib = None

FORBIDDEN_CODE_PATTERNS = [
    ("DNR=0 violation", re.compile(r"\bdeclarativeNetRequest(?:Feedback)?\b")),
    ("GainNode=0 violation", re.compile(r"\b(?:GainNode|createGain)\b")),
    (
        "DOM-XSS sink violation",
        re.compile(r"\b(?:innerHTML|outerHTML|insertAdjacentHTML|document\.write)\b"),
    ),
]
SHELL_INJECT_RE = re.compile(r"!\s*`[^`]+`")
USES_RE = re.compile(r"^\s*(?:-\s*)?uses:\s*([^\s#]+)")
SHA_PIN_RE = re.compile(r"@[0-9a-f]{40}$")
UNTRUSTED_EVENT_EXPR_RE = re.compile(
    r"\$\{\{\s*github\.event\.(?:"
    r"(?:issue|pull_request|discussion)\.(?:title|body|head\.ref|head\.label)"
    r"|(?:comment|review|review_comment)\.body"
    r"|head_commit\.(?:message|author\.(?:name|email))"
    r"|commits\[\d+\]\.(?:message|author\.(?:name|email))"
    r"|pages\[\d+\]\.page_name"
    r")\b"
)
INVISIBLE_UNICODE_RE = re.compile(
    r"[\u200B-\u200F\u202A-\u202E\u2060-\u2069\uFEFF\U000E0000-\U000E007F]"
)
SHADOW_RULE_FILES = (".cursorrules", ".windsurfrules", ".clinerules", ".rules")
CODEX_MAX_BYTES = 32 * 1024
SCAN_EXTS = {".js", ".mjs", ".cjs", ".ts", ".tsx", ".jsx", ".html", ".htm"}
SKIP_DIRS = {".git", "node_modules", "dist", "build", ".venv", "__pycache__"}
MAX_PER_FILE_REPORTS = 5


def check_invisible_unicode(text: str, label: str) -> list[str]:
    errors: list[str] = []
    for idx, line in enumerate(text.splitlines(), 1):
        m = INVISIBLE_UNICODE_RE.search(line)
        if m:
            cp = f"U+{ord(m.group(0)):04X}"
            errors.append(
                f"{label}:{idx}: invisible/BiDi Unicode character {cp} detected (Rules File Backdoor risk)"
            )
            if len(errors) >= MAX_PER_FILE_REPORTS:
                break
    return errors


def _find_zed_config(home: Path) -> Path | None:
    candidates = [
        home / "AppData" / "Roaming" / "Zed" / "settings.recommended.json",
        home / ".config" / "zed" / "settings.recommended.json",
    ]
    appdata = os.environ.get("APPDATA")
    if appdata and home.resolve() == Path(os.environ.get("USERPROFILE", str(home))).resolve():
        candidates.insert(0, Path(appdata) / "Zed" / "settings.recommended.json")
    for p in candidates:
        if p.is_file():
            return p
    return None


def _check_gitconfig_fsck(gitconfig: Path) -> list[str]:
    errors: list[str] = []
    if not gitconfig.is_file():
        return [f"Missing {gitconfig} (expected transfer.fsckObjects = true)"]
    text = gitconfig.read_text(encoding="utf-8", errors="ignore")
    in_transfer = False
    found_fsck = False
    for line in text.splitlines():
        m = re.match(r"^\s*\[([^\]]+)\]\s*$", line)
        if m:
            in_transfer = m.group(1).strip().lower() == "transfer"
            continue
        if in_transfer and re.match(r"^\s*fsckObjects\s*=\s*true\b", line, re.IGNORECASE):
            found_fsck = True
            break
    if not found_fsck:
        errors.append(f"{gitconfig}: missing [transfer] fsckObjects = true")
    return errors


def _check_npmrc(npmrc: Path) -> list[str]:
    errors: list[str] = []
    if not npmrc.is_file():
        return [f"Missing {npmrc} (expected ignore-scripts=true and min-release-age)"]
    kv: dict[str, str] = {}
    for line in npmrc.read_text(encoding="utf-8", errors="ignore").splitlines():
        s = line.strip()
        if not s or s.startswith(("#", ";")) or "=" not in s:
            continue
        k, v = s.split("=", 1)
        kv[k.strip()] = v.strip()
    if kv.get("ignore-scripts", "").lower() != "true":
        errors.append(f"{npmrc}: ignore-scripts must be true")
    age_raw = kv.get("min-release-age", "")
    m_age = re.match(r"^(\d+)", age_raw)
    if not m_age or int(m_age.group(1)) < 3:
        errors.append(f"{npmrc}: min-release-age must be >= 3 (got '{age_raw}')")
    return errors


def valid_context7_transport(config: object) -> bool:
    """Allow only documented, non-ambiguous Context7 transport shapes."""
    if not isinstance(config, dict):
        return False
    if set(config) == {"serverUrl"}:
        return config["serverUrl"] in (
            "https://mcp.context7.com/mcp",
            "https://mcp.context7.com/mcp/oauth",
        )
    if set(config) != {"command", "args"} or config.get("command") != "npx":
        return False
    args = config.get("args")
    if not isinstance(args, list) or not all(isinstance(arg, str) for arg in args):
        return False
    if args and args[0] in ("-y", "--yes"):
        args = args[1:]
    return len(args) == 1 and re.fullmatch(
        r"@upstash/context7-mcp@\d+\.\d+\.\d+", args[0]
    ) is not None


def check_env_home(home: Path) -> list[str]:
    errors: list[str] = []

    claude_cfg = home / ".claude" / "settings.json"
    if not claude_cfg.is_file():
        errors.append(f"Missing {claude_cfg}")
    else:
        try:
            data = json.loads(claude_cfg.read_text(encoding="utf-8"))
            if data.get("disableDirectMcpSkills") is not True:
                errors.append("claude settings.json: disableDirectMcpSkills must be true")
            if data.get("disableSkillShellExecution") is not True:
                errors.append("claude settings.json: disableSkillShellExecution must be true")
            deny = data.get("permissions", {}).get("deny", [])
            for req in ("Read(./.env)", "Edit(./.git/hooks/**)", "Write(./.git/hooks/**)"):
                if req not in deny:
                    errors.append(f"claude settings.json: permissions.deny must block {req}")
        except (OSError, ValueError, KeyError, TypeError) as exc:
            errors.append(f"Invalid JSON in {claude_cfg}: {exc}")

    claude_ro = home / ".claude" / "readonly.settings.json"
    if not claude_ro.is_file():
        errors.append(f"Missing {claude_ro}")
    else:
        try:
            data = json.loads(claude_ro.read_text(encoding="utf-8"))
            deny = data.get("permissions", {}).get("deny", [])
            for required in ("Edit", "Write", "Read(./.env)"):
                if required not in deny:
                    errors.append(f"claude readonly.settings.json: deny missing {required}")
        except (OSError, ValueError, KeyError, TypeError) as exc:
            errors.append(f"Invalid JSON in {claude_ro}: {exc}")

    mcp_cfg = home / ".gemini" / "config" / "mcp_config.json"
    if not mcp_cfg.is_file():
        errors.append(f"Missing {mcp_cfg}")
    else:
        try:
            data = json.loads(mcp_cfg.read_text(encoding="utf-8"))
            servers = data.get("mcpServers", {})
            if list(servers.keys()) != ["context7"]:
                errors.append(
                    f"mcp_config.json: global mcpServers must be strictly ['context7'], got {list(servers.keys())}"
                )
            else:
                if not valid_context7_transport(servers.get("context7")):
                    errors.append(
                        "mcp_config.json: context7 must use the official HTTPS serverUrl or an exact pinned npx package"
                    )
        except (OSError, ValueError, KeyError, TypeError) as exc:
            errors.append(f"Invalid JSON in {mcp_cfg}: {exc}")

    zed_cfg = _find_zed_config(home)
    if zed_cfg is None:
        errors.append(f"Missing Zed settings.recommended.json under {home}/.config/zed or AppData/Roaming/Zed")
    else:
        try:
            data = json.loads(zed_cfg.read_text(encoding="utf-8"))
            if data.get("telemetry", {}).get("diagnostics") is not False:
                errors.append("zed settings: telemetry.diagnostics must be false")
            if data.get("agent", {}).get("auto_generate_thread_titles") is not False:
                errors.append("zed settings: agent.auto_generate_thread_titles must be false")
        except (OSError, ValueError, KeyError, TypeError) as exc:
            errors.append(f"Invalid JSON in {zed_cfg}: {exc}")

    codex_cfg = home / ".codex" / "config.toml"
    codex_rev = home / ".codex" / "review.config.toml"
    codex_rules = home / ".codex" / "rules" / "default.rules"
    for p in (codex_cfg, codex_rev, codex_rules):
        if not p.is_file():
            errors.append(f"Missing {p}")

    if codex_rules.is_file():
        rtext = codex_rules.read_text(encoding="utf-8", errors="ignore")
        if "--force" not in rtext or "forbidden" not in rtext:
            errors.append(f"{codex_rules}: must explicitly forbid force-push (--force)")

    if tomllib is not None:
        if codex_cfg.is_file():
            try:
                t = tomllib.loads(codex_cfg.read_text(encoding="utf-8"))
                if t.get("sandbox_mode") != "workspace-write":
                    errors.append("codex config.toml: sandbox_mode must be 'workspace-write'")
                if t.get("sandbox_workspace_write", {}).get("network_access") is not False:
                    errors.append("codex config.toml: network_access must be false")
            except (OSError, ValueError, KeyError, TypeError) as exc:
                errors.append(f"Invalid TOML in {codex_cfg}: {exc}")
        if codex_rev.is_file():
            try:
                t = tomllib.loads(codex_rev.read_text(encoding="utf-8"))
                if t.get("sandbox_mode") != "read-only":
                    errors.append("codex review.config.toml: sandbox_mode must be 'read-only'")
                if t.get("approval_policy") != "on-request":
                    errors.append("codex review.config.toml: approval_policy must be 'on-request'")
            except (OSError, ValueError, KeyError, TypeError) as exc:
                errors.append(f"Invalid TOML in {codex_rev}: {exc}")

    errors.extend(_check_npmrc(home / ".npmrc"))
    errors.extend(_check_gitconfig_fsck(home / ".gitconfig"))

    return errors


def parse_frontmatter(text: str) -> tuple[dict[str, str] | None, str]:
    lines = text.splitlines()
    if not lines or lines[0].strip() != "---":
        return None, text
    end_idx = None
    for i in range(1, len(lines)):
        if lines[i].strip() == "---":
            end_idx = i
            break
    if end_idx is None:
        return None, text
    fm: dict[str, str] = {}
    for raw in lines[1:end_idx]:
        if not raw.strip() or raw.strip().startswith("#"):
            continue
        if ":" in raw:
            k, v = raw.split(":", 1)
            fm[k.strip()] = v.strip()
    body = "\n".join(lines[end_idx + 1 :])
    return fm, body


def check_workflows(repo: Path) -> list[str]:
    errors: list[str] = []
    wf_dir = repo / ".github" / "workflows"
    if not wf_dir.is_dir():
        return errors

    for wf in sorted(list(wf_dir.glob("*.yml")) + list(wf_dir.glob("*.yaml"))):
        rel = wf.relative_to(repo)
        text = wf.read_text(encoding="utf-8")
        lines = text.splitlines()
        errors.extend(check_invisible_unicode(text, f"{repo.name}/{rel}"))

        if re.search(r"^\s*pull_request_target\s*:", text, re.MULTILINE):
            errors.append(f"{repo.name}/{rel}: forbidden trigger pull_request_target")
        if re.search(r"^\s*permissions\s*:\s*write-all\b", text, re.MULTILINE):
            errors.append(f"{repo.name}/{rel}: forbidden permissions: write-all")
        if not re.search(r"^\s*permissions\s*:", text, re.MULTILINE):
            errors.append(f"{repo.name}/{rel}: missing explicit least-privilege permissions block")

        for idx, line in enumerate(lines, 1):
            if line.endswith((" ", "\t")):
                errors.append(f"{repo.name}/{rel}:{idx}: trailing whitespace")
            m = USES_RE.match(line)
            if m:
                ref = m.group(1).strip("'\"")
                if not ref.startswith(("./", "docker://")) and not SHA_PIN_RE.search(ref):
                    errors.append(
                        f"{repo.name}/{rel}:{idx}: external action '{ref}' is not pinned to a 40-char commit SHA"
                    )
            if UNTRUSTED_EVENT_EXPR_RE.search(line):
                errors.append(
                    f"{repo.name}/{rel}:{idx}: untrusted github.event expression detected (pass via env:)"
                )

    return errors


def check_repo(repo: Path) -> list[str]:
    errors: list[str] = []
    if not repo.is_dir():
        return [f"Repo path does not exist: {repo}"]

    for shadow in SHADOW_RULE_FILES:
        if (repo / shadow).exists():
            errors.append(
                f"{repo.name}: stale shadow rule file '{shadow}' overrides AGENTS.md in Zed (remove and consolidate into AGENTS.md)"
            )

    agents_md = repo / "AGENTS.md"
    if not agents_md.is_file():
        errors.append(f"{repo.name}: missing AGENTS.md")
    else:
        raw_bytes = agents_md.read_bytes()
        if len(raw_bytes) > CODEX_MAX_BYTES:
            errors.append(
                f"{repo.name}: AGENTS.md is {len(raw_bytes)} bytes (exceeds Codex 32 KiB cap)"
            )
        content = raw_bytes.decode("utf-8")
        errors.extend(check_invisible_unicode(content, f"{repo.name}/AGENTS.md"))
        lines = content.splitlines()
        if len(lines) > 100:
            errors.append(f"{repo.name}: AGENTS.md has {len(lines)} lines (limit <= 100)")
        if "NO_CHANGES_NEEDED" not in content:
            errors.append(f"{repo.name}: AGENTS.md missing Bounded-Stop token NO_CHANGES_NEEDED")
        if "UNVERIFIED" not in content:
            errors.append(f"{repo.name}: AGENTS.md missing L2 Evidence Gate token UNVERIFIED")
        ws_count = 0
        for idx, line in enumerate(lines, 1):
            if line.endswith((" ", "\t")):
                errors.append(f"{repo.name}: AGENTS.md:{idx} has trailing whitespace")
                ws_count += 1
                if ws_count >= MAX_PER_FILE_REPORTS:
                    break

    claude_md = repo / "CLAUDE.md"
    if claude_md.is_file():
        ctext = claude_md.read_text(encoding="utf-8")
        errors.extend(check_invisible_unicode(ctext, f"{repo.name}/CLAUDE.md"))
        clines = [l for l in ctext.splitlines() if l.strip()]
        if clines != ["@AGENTS.md"]:
            errors.append(f"{repo.name}: CLAUDE.md must be strictly 1 line '@AGENTS.md'")

    skills_root = repo / ".agents" / "skills"
    if skills_root.is_dir():
        for skill_md in sorted(skills_root.glob("*/SKILL.md")):
            text = skill_md.read_text(encoding="utf-8")
            rel = skill_md.relative_to(repo)
            errors.extend(check_invisible_unicode(text, f"{repo.name}/{rel}"))
            fm, body = parse_frontmatter(text)
            if fm is None:
                errors.append(f"{repo.name}/{rel}: missing YAML frontmatter")
                continue
            keys = set(fm.keys())
            if keys != {"name", "description"}:
                errors.append(
                    f"{repo.name}/{rel}: frontmatter keys must be strictly {{'name', 'description'}}, got {sorted(keys)}"
                )
            if SHELL_INJECT_RE.search(body):
                errors.append(f"{repo.name}/{rel}: forbidden load-time shell syntax `!` detected")
            in_pitfalls = False
            pitfall_count = 0
            for line in body.splitlines():
                if line.startswith("## ") and "Verified Pitfalls" in line:
                    in_pitfalls = True
                    continue
                if in_pitfalls and line.startswith("## "):
                    break
                if in_pitfalls and re.match(r"^\s*[-*]\s+", line):
                    pitfall_count += 1
            if pitfall_count > 10:
                errors.append(
                    f"{repo.name}/{rel}: Verified Pitfalls has {pitfall_count} items (cap <= 10)"
                )

    errors.extend(check_workflows(repo))

    for root, dirs, files in os.walk(repo):
        dirs[:] = [d for d in dirs if d not in SKIP_DIRS]
        for fname in files:
            fpath = Path(root) / fname
            rel = fpath.relative_to(repo)
            if fname == "manifest.json":
                try:
                    mtext = fpath.read_text(encoding="utf-8")
                    errors.extend(check_invisible_unicode(mtext, f"{repo.name}/{rel}"))
                    mdata = json.loads(mtext)
                    perms = mdata.get("permissions", []) + mdata.get("optional_permissions", [])
                    if any("declarativeNetRequest" in str(p) for p in perms):
                        errors.append(f"{repo.name}/{rel}: DNR=0 violation in manifest permissions")
                except (OSError, ValueError, KeyError, TypeError) as exc:
                    errors.append(f"{repo.name}/{rel}: invalid manifest JSON ({exc})")
                continue

            if fpath.suffix.lower() not in SCAN_EXTS:
                continue
            try:
                text = fpath.read_text(encoding="utf-8")
            except UnicodeDecodeError:
                continue
            errors.extend(check_invisible_unicode(text, f"{repo.name}/{rel}"))
            file_errs = 0
            for idx, line in enumerate(text.splitlines(), 1):
                if line.endswith((" ", "\t")):
                    errors.append(f"{repo.name}/{rel}:{idx}: trailing whitespace")
                    file_errs += 1
                for label, pattern in FORBIDDEN_CODE_PATTERNS:
                    if pattern.search(line):
                        errors.append(f"{repo.name}/{rel}:{idx}: {label}")
                        file_errs += 1
                if file_errs >= MAX_PER_FILE_REPORTS:
                    break

    return errors


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Deterministic AI harness, shadow-rule, Rules File Backdoor & 4-repo verifier (v5)"
    )
    parser.add_argument("--env-home", type=Path, help="HOME directory to verify AI configs")
    parser.add_argument(
        "--repo",
        type=Path,
        action="append",
        default=[],
        help="Repository path to audit (repeatable)",
    )
    args = parser.parse_args()

    if not args.env_home and not args.repo:
        parser.print_help()
        return 2

    all_errors: list[str] = []
    if args.env_home:
        errs = check_env_home(args.env_home)
        if not errs:
            print(f"[PASS] env-home verified: {args.env_home}")
        all_errors.extend(errs)

    for repo in args.repo:
        errs = check_repo(repo)
        if not errs:
            print(f"[PASS] repo verified: {repo}")
        all_errors.extend(errs)

    if all_errors:
        print(f"[FAIL] {len(all_errors)} violation(s) detected:")
        for err in all_errors:
            print(f"  - {err}")
        return 1

    print("[OK] All deterministic harness checks passed (exit code 0).")
    return 0


if __name__ == "__main__":
    sys.exit(main())
