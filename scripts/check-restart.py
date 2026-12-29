#!/usr/bin/env python3
"""Stops real servers in the middle of long work and checks that another one finishes it.

Two servers share a database. Their model is a slow stand-in for Ollama in this script, which counts
the calls it gets. Takes about 3 minutes, since a server that vanished counts as lost after 60
seconds.

The database has to exist and be a throwaway one: it is migrated, and accounts are left in it.

    cd backend
    TYR_CHECK_DATABASE_URL=postgresql+psycopg://user:password@host/throwaway \
        uv run python ../scripts/check-restart.py             # or name some: kill stop background

On Windows, run it in WSL, since Windows has no polite way to stop a server.
"""

import base64
import json
import os
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import time
import uuid
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import httpx

BACKEND = Path(__file__).resolve().parent.parent / "backend"
MODEL = "llama3.2:latest"
CASES = 12
RUNS = 20
ANSWER_SECONDS = 1.5
# A server counts as lost 60 seconds after its last sign of life, which can be 5 seconds old. Others
# look for work every 3 seconds.
SOONEST_TAKEOVER = 50
LATEST_TAKEOVER = 75
# After a polite stop, the next server may go on at once.
LATEST_HANDOVER = 10
STOP_SECONDS = 30


class Failed(Exception):
    """A check did not hold."""


def step(text: str) -> None:
    print(f"\n== {text}", flush=True)


def say(text: str) -> None:
    print(text, flush=True)


def check(holds: bool, text: str) -> None:
    if not holds:
        raise Failed(text)


def until[T](probe: Callable[[], T | None], seconds: float, what: str) -> T:
    """What the probe finds, once it finds something."""
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if found := probe():
            return found
        time.sleep(0.2)
    raise Failed(f"{what} did not happen within {seconds:.0f} seconds")


@dataclass
class Call:
    server: str
    message: str
    at: float
    going: bool = True


class StandIn(ThreadingHTTPServer):
    """Answers like Ollama, slowly. The first part of the path says which server is calling."""

    daemon_threads = True

    def __init__(self) -> None:
        super().__init__(("127.0.0.1", 0), Handler)
        self.calls: list[Call] = []
        threading.Thread(target=self.serve_forever, daemon=True).start()

    def handle_error(self, request: Any, client_address: Any) -> None:
        """A server that was killed does not read its answer."""

    def of(self, messages: list[str]) -> list[Call]:
        return [call for call in list(self.calls) if call.message in messages]


class Handler(BaseHTTPRequestHandler):
    server: StandIn

    def do_POST(self) -> None:
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        caller, _, path = self.path.strip("/").partition("/")
        self.send_response(200)
        self.end_headers()
        if path == "api/show":
            info = {"general.architecture": "llama", "llama.context_length": 131_072}
            self._send({"model_info": info})
            return
        message = body["messages"][-1]["content"]
        call = Call(caller, message, time.monotonic())
        self.server.calls.append(call)
        try:
            time.sleep(ANSWER_SECONDS)
            self._send({"message": {"content": answer_to(message)}, "done": False})
            end = {"done_reason": "stop", "prompt_eval_count": 42, "eval_count": 7}
            self._send({"message": {"content": ""}, "done": True, **end})
        finally:
            call.going = False

    def _send(self, part: object) -> None:
        self.wfile.write(json.dumps(part).encode() + b"\n")

    def log_message(self, format: str, *args: object) -> None:
        pass


def answer_to(message: str) -> str:
    return f"Answer to {message}"


class Server:
    """One process of Tyrantera, as the README starts it."""

    def __init__(self, name: str, env: dict[str, str], stand_in: StandIn, logs: Path) -> None:
        with socket.socket() as free:
            free.bind(("127.0.0.1", 0))
            port = free.getsockname()[1]
        self.name = name
        self.url = f"http://127.0.0.1:{port}"
        self.log = logs / f"{name}.log"
        command = [sys.executable, "-m", "uvicorn", "tyrantera.app:create_app", "--factory"]
        command += ["--loop", "tyrantera.core.loop:new_event_loop", "--port", str(port)]
        with self.log.open("w") as log:
            self.process = subprocess.Popen(
                command,
                cwd=BACKEND,
                env={**env, "TYR_OLLAMA_URL": f"http://127.0.0.1:{stand_in.server_port}/{name}"},
                stdout=log,
                stderr=subprocess.STDOUT,
            )

    def wait_until_ready(self) -> None:
        def ready() -> bool:
            check(self.process.poll() is None, f"Server {self.name} did not start")
            try:
                return httpx.get(f"{self.url}/readyz", trust_env=False).is_success
            except httpx.TransportError:
                return False

        until(ready, 60, f"The start of server {self.name}")
        say(f"Server {self.name} is ready, process {self.process.pid}")

    def send(self, sent: signal.Signals) -> float:
        """When it was sent."""
        self.process.send_signal(sent)
        at = time.monotonic()
        try:
            code = self.process.wait(STOP_SECONDS)
        except subprocess.TimeoutExpired:
            raise Failed(f"Server {self.name} went on for {STOP_SECONDS} seconds") from None
        took = time.monotonic() - at
        say(f"{sent.name} to server {self.name}, which ended after {took:.1f} s with code {code}")
        check(code in (0, -sent), f"Server {self.name} ended with code {code}")
        return at


class Check:
    def __init__(self, database_url: str, logs: Path) -> None:
        self.logs = logs
        self.env = {
            **os.environ,
            "TYR_DATABASE_URL": database_url,
            "TYR_ENVIRONMENT": "development",
            "TYR_COOKIE_SECURE": "false",
            "TYR_ALLOW_SIGNUP": "true",
            "TYR_MAX_CONCURRENT_RUNS": "4",
            "TYR_LOG_LEVEL": "WARNING",
            # Only for this throwaway database.
            "TYR_SECRET_KEY": base64.b64encode(b"check-restart".ljust(32, b"-")).decode(),
        }
        self.stand_in = StandIn()
        self.servers: list[Server] = []
        self.started = 0
        self.http = httpx.Client(trust_env=False, timeout=30)
        self.workspace = ""

    def set_up(self) -> None:
        step("Migrate the database and start two servers")
        subprocess.run(
            [sys.executable, "-m", "alembic", "upgrade", "head"],
            cwd=BACKEND,
            env=self.env,
            check=True,
            capture_output=True,
        )
        self.fill_up()
        account = {
            "name": "Ada",
            "email": f"ada-{uuid.uuid4()}@example.com",
            "password": f"correct horse {uuid.uuid4()}",
        }
        me = self.ask("POST", "/v1/auth/register", account)
        self.workspace = f"/v1/workspaces/{me['workspaces'][0]['id']}"

    def fill_up(self) -> None:
        """Back to two servers."""
        new = []
        while len(self.servers) < 2:
            self.started += 1
            new.append(Server(f"s{self.started}", self.env, self.stand_in, self.logs))
            self.servers.append(new[-1])
        for server in new:
            server.wait_until_ready()

    def close(self) -> None:
        self.http.close()
        for server in self.servers:
            server.process.kill()
            server.process.wait()
        self.stand_in.shutdown()

    def ask(
        self,
        method: str,
        path: str,
        body: object = None,
        *,
        server: Server | None = None,
        status: int | None = None,
        headers: dict[str, str] | None = None,
    ) -> Any:
        """Asks the public API of a server, the first one unless another is named."""
        url = (server or self.servers[0]).url + path
        response = self.http.request(method, url, json=body, headers=headers)
        good = response.is_success if status is None else response.status_code == status
        wanted = f" and not {status}" if status else ""
        check(
            good, f"{method} {path} answered {response.status_code}{wanted}: {response.text[:500]}"
        )
        return response.json()

    def harness(self, name: str) -> str:
        """The id of a new harness that has the stand-in as its model."""
        config = {
            "instructions": {"system": "Be brief."},
            "models": {"bindings": [{"id": "main", "provider": "ollama", "model": MODEL}]},
        }
        body = {"name": name, "config": config}
        made: str = self.ask("POST", f"{self.workspace}/harnesses", body)["id"]
        return made

    def interrupt(self, server: Server, sent: signal.Signals) -> float:
        at = server.send(sent)
        self.servers.remove(server)
        return at

    def evaluation(self, sent: signal.Signals) -> None:
        """An evaluation whose server ends in the middle is finished by the other one."""
        harness = f"{self.workspace}/harnesses/{self.harness(f'Evaluated until {sent.name}')}"
        mark = uuid.uuid4().hex[:8]
        messages = [f"case {number} of {mark}" for number in range(CASES)]
        cases = [
            {
                "name": message,
                "values": {"user_message": message},
                "checks": [{"kind": "contains", "text": answer_to(message)}],
            }
            for message in messages
        ]
        self.ask("POST", f"{harness}/cases", {"cases": cases})
        path = f"{harness}/evaluations/{self.ask('POST', f'{harness}/evaluations', {})['id']}"

        def done(evaluation: Any) -> dict[str, Any]:
            return {r["case"]["name"]: r for r in evaluation["results"] if r["status"] != "pending"}

        def look() -> Any:
            found = self.ask("GET", path)
            going = found["status"] in ("running", "completed")
            check(
                going,
                f"The evaluation is {found['status']} with {len(done(found))} of {CASES} cases",
            )
            return found

        until(lambda: len(done(look())) >= CASES // 3, 60, "A third of the evaluation")
        until(lambda: any(c.going for c in self.stand_in.of(messages)), 10, "The next model call")
        working = {call.server for call in self.stand_in.of(messages)}
        check(len(working) == 1, f"Servers {sorted(working)} worked on one evaluation")
        victim = next(s for s in self.servers if s.name in working)
        at = self.interrupt(victim, sent)
        before = done(look())
        check(0 < len(before) < CASES, f"{len(before)} cases were done, which is not the middle")
        say(f"{len(before)} of {CASES} cases were done")

        def taken_over() -> Call | None:
            look()
            calls = self.stand_in.of(messages)
            return next((call for call in calls if call.server != victim.name), None)

        killed = sent == signal.SIGKILL
        took = until(taken_over, LATEST_TAKEOVER if killed else LATEST_HANDOVER, "Going on").at - at
        say(f"Server {self.servers[0].name} went on after {took:.1f} s")
        if killed:
            check(took >= SOONEST_TAKEOVER, "That is before the first server counts as lost")

        def completed() -> Any:
            found = look()
            return found if found["status"] == "completed" else None

        after = done(until(completed, CASES * ANSWER_SECONDS * 2 + 10, "The end"))
        check(
            sorted(after) == sorted(messages), f"Only {len(after)} of {CASES} cases have a result"
        )
        wrong = [name for name, result in after.items() if result["status"] != "passed"]
        check(not wrong, f"These did not pass: {wrong}")
        changed = [name for name in before if before[name] != after[name]]
        check(not changed, f"These were done before and changed: {changed}")
        self.count_calls(messages, done_before=list(before), repeats=1)

    def count_calls(self, messages: list[str], *, done_before: list[str], repeats: int) -> None:
        """Every message went to the model, and at most so many of them twice."""
        calls = Counter(call.message for call in self.stand_in.of(messages))
        missing = [message for message in messages if not calls[message]]
        check(not missing, f"The model was never asked for {missing}")
        again = {message: times for message, times in calls.items() if times > 1}
        say(f"{calls.total()} model calls for {len(messages)}, repeated: {sorted(again) or 'none'}")
        check(all(times == 2 for times in again.values()), f"Asked more than twice: {again}")
        check(not set(again) & set(done_before), f"Asked again after it was done: {again}")
        check(len(again) <= repeats, f"{len(again)} were repeated, and {repeats} may be")

    def background(self) -> None:
        """Background runs all end, each once, although a server is killed."""
        harness_id = self.harness("Called in the background")
        harness = f"{self.workspace}/harnesses/{harness_id}"
        release = {"stage": "staging", "revision": 1, "replaces": None}
        self.ask("POST", f"{harness}/releases", release)
        key = {
            "name": "Check",
            "stage": "staging",
            "expires_in_days": None,
            "runs_per_minute": 6_000,
        }
        secret = self.ask("POST", f"{harness}/access-keys", key)["secret"]
        auth = {"Authorization": f"Bearer {secret}"}
        runs = f"/v1/harnesses/{harness_id}/runs"
        mark = uuid.uuid4().hex[:8]
        messages = [f"run {number} of {mark}" for number in range(RUNS)]

        def start(message: str, server: Server) -> str:
            headers = {**auth, "Idempotency-Key": message.replace(" ", "-")}
            body = {"values": {"user_message": message}, "background": True}
            run = self.ask("POST", runs, body, server=server, status=202, headers=headers)
            started: str = run["id"]
            return started

        def look(run_id: str) -> Any:
            return self.ask("GET", f"{runs}/{run_id}", headers=auth)

        ids = {message: start(message, self.servers[n % 2]) for n, message in enumerate(messages)}
        check(len(set(ids.values())) == RUNS, "Two runs have the same id")
        say(f"{RUNS} runs started")

        def busy() -> Server | None:
            """A server in the middle of at least two runs, once some have ended."""
            calls = self.stand_in.of(messages)
            going = Counter(call.server for call in calls if call.going)
            if sum(not call.going for call in calls) < 4:
                return None
            return next((s for s in self.servers if going[s.name] >= 2), None)

        victim = until(busy, 60, "A server with runs in the middle")
        at = self.interrupt(victim, signal.SIGKILL)
        found = {message: look(run_id) for message, run_id in ids.items()}
        before = {m: run for m, run in found.items() if run["status"] == "completed"}
        odd = [r for r in found.values() if r["status"] not in ("queued", "running", "completed")]
        check(not odd, f"Unexpected after the kill: {odd}")
        begun = {call.message for call in self.stand_in.of(messages) if call.server == victim.name}
        lost = begun - set(before)
        say(f"{len(before)} of {RUNS} were done, and {len(lost)} were lost with the server")
        check(bool(lost), "Nothing was going on in the server that was killed")
        repeated = start(messages[0], self.servers[0])
        check(repeated == ids[messages[0]], "Starting a run again with its key made another one")

        def ended() -> Any:
            now = {message: look(run_id) for message, run_id in ids.items()}
            going = any(run["status"] in ("queued", "running") for run in now.values())
            return None if going else now

        # The lost ones come after what was still waiting, four at a time.
        rest = RUNS * ANSWER_SECONDS / 4 * 2 + 10
        after = until(ended, LATEST_TAKEOVER + rest, "The end of all runs")
        wrong = [
            r for m, r in after.items() if (r["status"], r["output"]) != ("completed", answer_to(m))
        ]
        check(not wrong, f"These did not complete as they should: {wrong}")
        changed = [message for message in before if before[message] != after[message]]
        check(not changed, f"These were done before and changed: {changed}")
        self.count_calls(messages, done_before=list(before), repeats=len(lost))
        first = min(c.at - at for c in self.stand_in.of(list(lost)) if c.server != victim.name)
        say(f"The first lost run began again after {first:.1f} s")
        check(first >= SOONEST_TAKEOVER, "That is before the first server counts as lost")

        recorded = [run["id"] for run in self.ask("GET", f"{harness}/runs?limit=100")["items"]]
        say(f"{len(recorded)} runs are recorded")
        check(sorted(recorded) == sorted(ids.values()), f"Recorded are {Counter(recorded)}")


def main() -> int:
    if os.name == "nt":
        print("Run this in WSL. Windows cannot stop a server politely.", file=sys.stderr)
        return 2
    database_url = os.environ.get("TYR_CHECK_DATABASE_URL")
    if not database_url:
        print("Set TYR_CHECK_DATABASE_URL to a throwaway database.", file=sys.stderr)
        return 2
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(143))
    with tempfile.TemporaryDirectory() as logs:
        checks = Check(database_url, Path(logs))
        parts: dict[str, tuple[str, Callable[[], None]]] = {
            "kill": (
                "An evaluation goes on after its server is killed",
                lambda: checks.evaluation(signal.SIGKILL),
            ),
            "stop": (
                "An evaluation goes on at once after its server is stopped",
                lambda: checks.evaluation(signal.SIGTERM),
            ),
            "background": ("Background runs outlive a server that is killed", checks.background),
        }
        chosen = sys.argv[1:] or list(parts)
        if unknown := set(chosen) - set(parts):
            print(f"There is no {sorted(unknown)}. Choose from {list(parts)}.", file=sys.stderr)
            return 2
        failures = []
        try:
            checks.set_up()
            for name in chosen:
                title, part = parts[name]
                checks.fill_up()
                step(title)
                try:
                    part()
                    say("Passed")
                except Failed as failure:
                    failures.append(name)
                    say(f"FAILED: {failure}")
        except Failed as failure:
            failures.append("set-up")
            say(f"FAILED: {failure}")
        except subprocess.CalledProcessError as failure:
            failures.append("set-up")
            say(f"FAILED: the migration. {failure.stderr.decode()[-2_000:]}")
        finally:
            checks.close()
        if failures:
            step("Last lines of the logs, since a check failed")
            for log in sorted(Path(logs).glob("*.log")):
                say(f"-- {log.stem}\n" + "\n".join(log.read_text().splitlines()[-40:]))
            step(f"FAILED: {', '.join(failures)}")
            return 1
        step("All checks passed")
        return 0


if __name__ == "__main__":
    sys.exit(main())
