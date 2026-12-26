#!/usr/bin/env python3
"""Hook tmux-resurrect (post-save-layout) : chaque pane reprend SA conversation Claude.

Réécrit la commande des panes Claude du fichier de sauvegarde en
`claude <options> --resume <id>`, d'après ~/.claude/sessions/<pid>.json (format
interne à Claude Code). En cas de problème, la sauvegarde reste inchangée.
"""
import json
import os
import shlex
import subprocess
import sys
from pathlib import Path

CLAUDE_DIR = Path(os.environ.get("CLAUDE_CONFIG_DIR", Path.home() / ".claude"))

# Seules ces options sont conservées : on ne veut pas rejouer un prompt initial.
FLAGS = {"--allow-dangerously-skip-permissions", "--dangerously-skip-permissions"}
FLAGS_WITH_VALUE = {"--model", "--permission-mode", "--effort", "--settings"}


def proc_stat(pid):
    """(ppid, starttime) du processus, ou None s'il n'existe plus."""
    try:
        # Le nom du processus peut contenir des espaces : on coupe après ')'.
        fields = Path(f"/proc/{pid}/stat").read_text().rpartition(")")[2].split()
        return int(fields[1]), fields[19]
    except (OSError, IndexError, ValueError):
        return None


def kept_options(pid):
    raw = Path(f"/proc/{pid}/cmdline").read_bytes().decode(errors="replace")
    args = raw.rstrip("\0").split("\0")[1:]
    kept = []
    for i, arg in enumerate(args):
        if arg in FLAGS or arg.partition("=")[0] in FLAGS_WITH_VALUE and "=" in arg:
            kept.append(arg)
        elif arg in FLAGS_WITH_VALUE and i + 1 < len(args):
            kept += [arg, args[i + 1]]
    return kept


def commands_by_pane_pid(pane_pids):
    best = {}  # pane_pid -> (profondeur, commande)
    for path in (CLAUDE_DIR / "sessions").glob("*.json"):
        try:
            info = json.loads(path.read_text())
            pid, session_id = int(info["pid"]), info["sessionId"]
            stat = proc_stat(pid)
            # Processus mort, ou PID réutilisé par un autre programme
            if not stat or str(info.get("procStart", stat[1])) != stat[1]:
                continue
            if info.get("kind", "interactive") != "interactive":
                continue
            command = ["claude", *kept_options(pid)]
        except (OSError, ValueError, KeyError, TypeError):
            continue
        # Une session sans aucun message n'a pas de transcript à reprendre
        if any((CLAUDE_DIR / "projects").glob(f"*/{session_id}.jsonl")):
            command += ["--resume", session_id]

        depth, current = 0, pid
        while current > 1 and current not in pane_pids:
            parent = proc_stat(current)
            current, depth = (parent[0] if parent else 0), depth + 1
        if current in pane_pids and (current not in best or depth < best[current][0]):
            best[current] = (depth, shlex.join(command))
    return {pid: command for pid, (_, command) in best.items()}


def main(save_file):
    out = subprocess.run(
        ["tmux", "list-panes", "-a", "-F",
         "#{session_name}\t#{window_index}\t#{pane_index}\t#{pane_pid}"],
        capture_output=True, text=True, check=True).stdout
    panes = {}
    for line in out.splitlines():
        session, window, pane, pid = line.split("\t")
        panes[session, window, pane] = int(pid)
    commands = commands_by_pane_pid(set(panes.values()))

    path = Path(save_file)
    lines = path.read_text().split("\n")
    for i, line in enumerate(lines):
        f = line.split("\t")
        # pane, session, fenêtre, active, flags, index, titre, dir, actif, cmd, :commande
        if f[0] == "pane" and len(f) >= 11:
            command = commands.get(panes.get((f[1], f[2], f[5])))
            if command:
                lines[i] = "\t".join([*f[:-1], ":" + command])
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text("\n".join(lines))
    tmp.replace(path)


if __name__ == "__main__":
    main(sys.argv[1])
