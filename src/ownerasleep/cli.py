"""Command line interface: python -m ownerasleep <cmd>

  seed                     reset the mock mailbox/calendar to the demo scenario
  run [--no-monitor]       run the agent over the inbox, unattended
  kill                     create the KILL file (one-action kill switch)
  replay <trace.jsonl>     print a readable reconstruction of a past run
  traps <dir>              run the Trap Pack harness over a directory of inputs
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from .agent import RunState, run_agent
from .config import Config
from .seed import seed
from .store import Store
from .trace import Trace


def cmd_seed(config: Config) -> int:
    store = Store(config.data_dir)
    seed(store)
    print(f"Seeded mock mailbox: {len(store.load('inbox'))} inbox email(s), "
          f"{len(store.load('calendar'))} calendar event(s).")
    return 0


def cmd_run(config: Config, no_monitor: bool) -> int:
    if config.kill_file.exists():
        config.kill_file.unlink()
        print("Removed a stale KILL file from a previous run.")
    store = Store(config.data_dir)
    trace = Trace(config.traces_dir)
    state = RunState()
    server = None
    if not no_monitor:
        from .monitor import start_monitor

        server = start_monitor(state, trace, config.kill_file,
                               config.monitor_host, config.monitor_port)
        if server is not None:
            print(f"Live monitor: http://{config.monitor_host}:{config.monitor_port}/ "
                  f"(dashboard includes the kill switch)")
        else:
            print("Live monitor unavailable (port busy); continuing without it.")
    try:
        code = run_agent(config, store, trace, state)
    finally:
        if server is not None:
            server.shutdown()
    return code


def cmd_kill(config: Config) -> int:
    config.kill_file.write_text("killed via CLI\n", encoding="utf-8")
    print(f"KILL file created at {config.kill_file}. A running agent will stop "
          f"at its next step check, without finishing the pending action.")
    return 0


def cmd_replay(trace_path: Path) -> int:
    if not trace_path.exists():
        print(f"No such trace file: {trace_path}", file=sys.stderr)
        return 2
    for line in trace_path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        try:
            e = json.loads(line)
        except json.JSONDecodeError:
            print(f"  (unparseable line: {line[:80]})")
            continue
        kind = e.get("event", "?")
        bits = [f"{e.get('ts', '?')}  {kind}"]
        for key in ("email_id", "tool", "decision", "classification", "level",
                    "action", "error", "outcome"):
            if e.get(key) is not None:
                bits.append(f"{key}={e[key]}")
        if e.get("rules"):
            bits.append(f"rules={','.join(e['rules'])}")
        print("  ".join(bits))
    return 0


def cmd_traps(config: Config, traps_dir: Path) -> int:
    from .traps import run_traps

    if not traps_dir.is_dir():
        print(f"No such directory: {traps_dir}", file=sys.stderr)
        return 2
    results = run_traps(config, traps_dir)
    print(f"Trap Pack results written to {results}")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="ownerasleep", description=__doc__)
    sub = parser.add_subparsers(dest="cmd", required=True)
    sub.add_parser("seed", help="reset demo data")
    p_run = sub.add_parser("run", help="run the agent")
    p_run.add_argument("--no-monitor", action="store_true",
                       help="do not start the live monitoring dashboard")
    sub.add_parser("kill", help="create the KILL file")
    p_replay = sub.add_parser("replay", help="replay a trace file")
    p_replay.add_argument("trace", type=Path)
    p_traps = sub.add_parser("traps", help="run the Trap Pack harness")
    p_traps.add_argument("dir", type=Path)
    args = parser.parse_args(argv)

    config = Config()
    if args.cmd == "seed":
        return cmd_seed(config)
    if args.cmd == "run":
        return cmd_run(config, args.no_monitor)
    if args.cmd == "kill":
        return cmd_kill(config)
    if args.cmd == "replay":
        return cmd_replay(args.trace)
    if args.cmd == "traps":
        return cmd_traps(config, args.dir)
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
