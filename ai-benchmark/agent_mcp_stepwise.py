#!/usr/bin/env python3
"""Stepwise editing benchmark against camel-jbang-mcp (camel mcp --http), using the shared authoring tools
from CAMEL-24695.

The model gets the shared authoring set (camel_catalog_doc, camel_catalog_find, camel_validate_source,
camel_get_files, camel_write_file, camel_run, camel_control, camel_get_log, camel_get_errors,
camel_eval_expression, camel_error_diagnose) plus a few catalog tools, and a short neutral system
prompt. The harness starts the integration once with camel_run (dev mode) before step 1, then sends the
8 requests one at a time. Scoring: files on disk, log via camel_get_log,
errors via camel_get_errors, diff size, reference checkpoint after each step.

Env: BENCH_MODEL (ollama model), MCP_URL (default http://127.0.0.1:9090/mcp), BENCH_TAG (results folder name),
BENCH_STEPS (the steps file, default steps.json),
BENCH_TOOL_CALLS (max tool calls per step, default 25; 20 until Oct 15 2026).
"""
import difflib, json, os, re, shutil, signal, subprocess, sys, time, urllib.error, urllib.request
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from mcp_client import McpClient  # noqa: E402

MODEL = os.environ.get("BENCH_MODEL", "qwen3.6:35b-a3b")
HOST = os.environ.get("OLLAMA_HOST", "http://localhost:11434")
MCP_URL = os.environ.get("MCP_URL", "http://127.0.0.1:9090/mcp")
HERE = os.path.dirname(os.path.abspath(__file__))
TAG = os.environ.get("BENCH_TAG", "mcp-" + MODEL.replace(":", "_").replace("/", "_"))
OUT = os.path.join(HERE, "stepwise", TAG)
# 25 since Oct 15 2026 (20 before, r12-r14): of the steps that hit 20, 38% were still writing in their last 5 calls
MAX_TOOL_CALLS = int(os.environ.get("BENCH_TOOL_CALLS", "25"))
# the conversation grows over an example's steps (logs with stack traces are the bulk); at 32k a long example ran out
# of context and the model stopped after a few words without a tool call (round 3, circuit-breaker steps 2-3)
NUM_CTX = int(os.environ.get("BENCH_NUM_CTX", "65536"))
# the longest answer the model may write. Without a cap, r22 had two runaway answers: one camel_edit_file call grew to
# 433 KB (99,450 tokens in 30 minutes, r22n-1), another was cut by the 30-minute timeout (r22l-3). A whole route file
# is a few thousand tokens
NUM_PREDICT = int(os.environ.get("BENCH_NUM_PREDICT", "8192"))
# how many log records a step is scored on. A step that provokes failures on purpose (errors_ok) fills the window
# with its own expected errors, and the line the check looks for scrolls out of it while sitting in the run log
LOG_WINDOW = int(os.environ.get("BENCH_LOG_WINDOW", "400"))
# round 2: BENCH_REFERENCE=1 skips the model and applies each step's reference files instead, to check the steps file itself
REFERENCE = os.environ.get("BENCH_REFERENCE") == "1"
# BENCH_NEGATIVE=1, the negative pass: skips the model and writes nothing, so each step is scored on what the step before
# it left (the checkpoint puts that step's reference in place, the start files for step 1). Every step must fail: a check
# that passes here passes without the work the step asks for
NEGATIVE = os.environ.get("BENCH_NEGATIVE") == "1"
# CAMEL-24834: before each step, ask camel_runtime_tool_groups what the app has and offer its groups' tools and guidance,
# as the AI panel of the camel-jbang views does for a local model (the tool list changes only when the fingerprint does)
TOOL_GROUPS = os.environ.get("BENCH_TOOL_GROUPS") == "1"
# the Kamelet side check: bare offers the file tools only, no catalog, validation or runtime feedback (a write of
# invalid YAML is still refused); what the model knows by itself
BARE = os.environ.get("BENCH_BARE") == "1"
TOOL_RESULT_CAP = 6000
# camel_catalog_doc answers are cut later: at 6000 the model never saw most of a component's options (file: include,
# move and sortBy sit past 11000 characters), and r14b asked for all of them 75 times to get the same first 6000. 18000
# is the longest answer camel_catalog_doc gives since CAMEL-24961 (Oct 23 2026; 16000 since CAMEL-25541): the 16000
# here cut 53 answers of r27n, among them the aws2-s3 one of 17,705 that r27n-4 asked for 21 times.
# BENCH_CATALOG_CAP=6000 gives the r1-r14 behaviour, 16000 that of Oct 16 to Nov 5 2026
CATALOG_RESULT_CAP = int(os.environ.get("BENCH_CATALOG_CAP", "18000"))

SHARED = ["camel_catalog_doc", "camel_catalog_find", "camel_catalog_sample", "camel_validate_source", "camel_get_files", "camel_write_file",
          "camel_edit_file",
          "camel_run", "camel_control", "camel_get_log", "camel_get_errors", "camel_eval_expression", "camel_error_diagnose"]
EXTRA = ["camel_catalog_docs", "camel_component_properties", "camel_configuration_validate"]
# CAMEL-24834 tool-group experiment: BENCH_EXTRA_TOOLS=camel_execute_sql,camel_get_datasources adds a group to the set
EXTRA += [t for t in os.environ.get("BENCH_EXTRA_TOOLS", "").split(",") if t]

BARE_TOOLS = ["camel_get_files", "camel_write_file", "camel_edit_file"]

SYSTEM = (
    "You are an Apache Camel assistant helping a developer edit a running Camel integration through the Camel MCP server.\n\n"
    "The project directory is {directory}. The integration {name} is already running from it in dev mode: files you write are "
    "reloaded automatically.\n\n"
    "Guidelines:\n"
    "- To edit: camel_get_files (directory, optionally file) to read, then camel_edit_file (directory, file, find, replace) to "
    "change one part of it: find is the lines as they stand in the file and must occur once. camel_write_file (directory, file, "
    "content) writes a whole file, for a new one. Invalid YAML or properties is refused with errors: fix them "
    "(camel_catalog_doc has the option names) and try again.\n"
    "- camel_validate_source checks content before writing; camel_eval_expression checks a simple expression; camel_get_log and "
    "camel_get_errors show what the running integration did after a reload.\n"
    "- camel_catalog_sample (name) shows a validated YAML sample of an EIP and where it goes (top level or step): use it "
    "before writing an EIP you have not written in this file yet, and after a 'not defined in the schema' error.\n"
    "- Simple: functions inside ${...}, operators between them: ${header.a} == 'b', ${body} ?: 'none'.\n"
    "- Never stop, kill or restart the integration unless asked.\n"
    "- If a tool call returns an error, do not repeat it with the same arguments; say what failed and what to try.\n"
    "- Be concise; when done, say in one or two sentences what you changed.\n"
)


def ollama_chat(messages, tools):
    # thinking off, as the Camel CLI's own Ollama client sends and as the one-shot harness does: with it on, four of
    # 33 HTTP steps in series s5 spent 4-8 minutes and 12-28k tokens and answered nothing (CAMEL-24886)
    body = json.dumps({"model": MODEL, "messages": messages, "tools": tools, "stream": False, "think": False,
                       "options": {"temperature": 0.2, "num_ctx": NUM_CTX, "num_predict": NUM_PREDICT}}).encode()
    req = urllib.request.Request(HOST + "/api/chat", data=body, headers={"Content-Type": "application/json"})
    t0 = time.time()
    with urllib.request.urlopen(req, timeout=1800) as r:
        data = json.load(r)
    return data, time.time() - t0


def to_ollama_tools(mcp_tools, names):
    byname = {t["name"]: t for t in mcp_tools}
    out = []
    for n in names:
        t = byname.get(n)
        if not t:
            print(f"WARNING: tool {n} not exposed by the server", file=sys.stderr)
            continue
        out.append({"type": "function", "function": {"name": n, "description": t.get("description") or "",
                                                      "parameters": t.get("inputSchema") or {"type": "object", "properties": {}}}})
    return out


def read(path):
    try:
        return open(path).read()
    except OSError:
        # also a directory where a file was expected (r21n-7: the model's toD made tickets-out/shipping/T-1.json one)
        return ""


def jcall(mcp, name, args):
    out = mcp.call(name, args)
    try:
        return json.loads(out), out
    except Exception:
        return None, out


def log_lines(mcp, name, limit=40):
    # a running app always has log records, so an empty answer is a failed read, not an empty log: retried, as one
    # empty read failed a reference step that passed on both reruns (salref, Oct 10, fail-well-circuit-breaker step 1)
    for attempt in range(3):
        data, raw = jcall(mcp, "camel_get_log", {"name": name, "limit": limit})
        lines = []
        if isinstance(data, dict):
            for k in ("lines", "records", "entries"):
                if k in data:
                    lines = data[k]
                    break
        elif isinstance(data, list):
            lines = data
        if lines:
            return lines
        if attempt < 2:
            print(f"camel_get_log {name}: no records, reading again ({str(raw)[:120]})", flush=True)
            time.sleep(1)
    return []


def tod(t):
    """A log record's time as seconds of the day; None when it cannot be read."""
    try:
        t = (t or "").split("T")[-1].split(" ")[-1]
        h, m, sec = t.split(":")[:3]
        return int(h) * 3600 + int(m) * 60 + float(sec)
    except Exception:
        return None


def at_or_after(t, ref):
    """t is at or after ref, as seconds of the day: a step that crosses midnight has its reload at 23:59:50 and the
    line it waits for at 00:00:00 (r23l-2 stock-api s1 failed on a right route). Times more than 12 hours before ref
    are taken as the next day, as in_step does."""
    return t + (86400 if t < ref - 43200 else 0) >= ref


def is_reload(l):
    m = (l.get("message") or l.get("msg") or "")
    return "Routes reloaded summary" in m or "Error reloading routes" in m or "Reloading properties" in m


def reload_key(l):
    return (l.get("time") or l.get("timestamp") or "") + "|" + (l.get("message") or l.get("msg") or "")[:80]


def error_key(l):
    return (l.get("time") or l.get("timestamp") or "") + "|" + (l.get("message") or l.get("msg") or "")[:120]


def reload_status(out):
    """The reload status of a write's answer: "reloaded" (routes), "properties" (application.properties), "failed", ...;
    None when it has none."""
    try:
        return (json.loads(out).get("reload") or {}).get("status")
    except Exception:
        return None


def reloaded(out):
    """Whether a write's answer says the app reloaded what it wrote: not an unchanged edit, a failed reload, or a file
    the app does not reload."""
    return reload_status(out) == "reloaded"


def began_before(e, t, spare=0.5):
    """Whether the exchange of an error record began before t (epoch seconds), with spare seconds to spare: half a
    second for a time of the harness's clock, as for the step's start, less for a time the app logged. The record's time
    (epoch millis, when it failed) less how long the exchange had run. False when the record does not tell."""
    if t is None or not isinstance(e, dict):
        return False
    ts, elapsed = e.get("timestamp"), e.get("elapsed")
    if not isinstance(ts, (int, float)) or not isinstance(elapsed, (int, float)):
        return False
    return ts - elapsed < (t - spare) * 1000


def reload_logged(reloads, t0, t1):
    """When the app logged the newest routes reload among the reload records of a snapshot (reload_key) that came
    between t0 and t1 (epoch seconds), as epoch seconds; None when there is none. A record has the time of day only:
    it is taken as the last such time before t1, across midnight too."""
    lt = time.localtime(t1)
    now = lt.tm_hour * 3600 + lt.tm_min * 60 + lt.tm_sec + t1 % 1
    found = []
    for key in reloads:
        t, _, m = key.partition("|")
        x = tod(t)
        if x is not None and "Routes reloaded summary" in m and t1 - (now - x) % 86400 >= t0:
            found.append(t1 - (now - x) % 86400)
    return max(found) if found else None


def record_times(e):
    """The uid, timestamp (epoch millis, when it failed) and elapsed (millis its exchange had run) of an error record."""
    return {k: e.get(k) for k in ("uid", "timestamp", "elapsed")} if isinstance(e, dict) else {}


def is_handled(e):
    """Claus, Nov 11 2026: a failure that was handled (a doCatch, the fallback of a circuit breaker, an onException
    with handled, a dead letter channel) is not an error of the step. The error file marks it (handled, CAMEL-24863)."""
    return isinstance(e, dict) and e.get("handled") is True


def handled_descr(e):
    """Where a handled failure happened and what it was, short: its location, node and exception."""
    ex = e.get("exception") if isinstance(e.get("exception"), dict) else {}
    return f"{e.get('location')} {e.get('nodeId')}: {ex.get('type', '')} {str(ex.get('message', ''))[:120]}".strip()


def records_since(errs, t, count):
    """The records of the error file that came after a snapshot of count records taken at t (epoch seconds): the ones
    that failed at or after t, with half a second to spare. The file lists the newest first and keeps only the newest 3
    of a kind (route, node and exception type), so the count alone tells neither which records are new nor how many
    (until Nov 5 2026 errs[count:] took the oldest ones). Without t, or for a record without its time, the newest
    len(errs) - count."""
    fresh = max(0, len(errs) - count)
    answer = []
    for i, e in enumerate(errs):
        ts = e.get("timestamp") if isinstance(e, dict) else None
        if t is not None and isinstance(ts, (int, float)):
            if ts >= (t - 0.5) * 1000:
                answer.append(e)
        elif i < fresh:
            answer.append(e)
    return answer


INFRA_TIMEOUT = int(os.environ.get("BENCH_INFRA_TIMEOUT", "300"))    # seconds to wait for `camel infra` services
# BENCH_FAST=1: wait for what a step checks instead of fixed sleeps (Oct 14 2026: 22 of a run's 55 minutes were
# fixed sleeps, while dev mode now reloads within ~2 s of a write, CAMEL-25032)
FAST = os.environ.get("BENCH_FAST") == "1"
FAST_POLL = float(os.environ.get("BENCH_FAST_POLL", "0.5"))     # seconds between polls of the log
FAST_GRACE = float(os.environ.get("BENCH_FAST_GRACE", "2"))     # after the checks match: time for errors that follow
FAST_QUIET = float(os.environ.get("BENCH_FAST_QUIET", "1.5"))   # after a reference write: the log quiet this long
FAST_NEG_FULL = os.environ.get("BENCH_FAST_NEG_FULL", "1") == "1"  # a step that forbids output waits the full time
# BENCH_SERVER_INSTRUCTIONS=1: append the instructions the MCP server sends in its initialize answer (CAMEL-25646) to
# the system prompt, as agent hosts such as Claude Code show them to the model
SERVER_INSTRUCTIONS = os.environ.get("BENCH_SERVER_INSTRUCTIONS") == "1"


# the folder a seeded infra service runs in, by service: the embedded SFTP server of camel infra serves the files of
# the folder it was started in (its home), so the example's server files are put there before it starts, and the
# server_files checks read them there
INFRA_HOME = {}


def infra_running():
    """{pid: alias} of the running camel infra services (camel infra ps)."""
    out = subprocess.run(["camel", "infra", "ps", "--json"], capture_output=True, text=True).stdout
    try:
        return {str(r.get("pid")): r.get("alias") for r in json.loads(out[out.index("["):])}
    except (ValueError, AttributeError):
        return {}


# the infra services the harness started, {alias: pid}: the harness stops only those, at the next pass and when the run
# is over (run-stepwise-ladder.sh). A service that another session runs on this machine is not one of them
INFRA_STARTED = os.path.join(HERE, "stepwise", "infra-started.json")


def infra_started():
    try:
        with open(INFRA_STARTED) as f:
            return json.load(f)
    except Exception:
        return {}


def infra_save(started):
    os.makedirs(os.path.dirname(INFRA_STARTED), exist_ok=True)
    with open(INFRA_STARTED, "w") as f:
        json.dump(started, f)


def infra_stop_started(aliases=None):
    """Stops the infra services the harness started (all, or those of the aliases) that still run, by their PID, and
    forgets them. Answers the aliases it stopped."""
    started, running, stopped = infra_started(), infra_running(), []
    for alias, pid in list(started.items()):
        if aliases is not None and alias not in aliases:
            continue
        if running.get(str(pid)) == alias:
            subprocess.run(["camel", "infra", "stop", str(pid)], check=False,
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            stopped.append(alias)
        del started[alias]
    infra_save(started)
    return stopped


def infra_start(services, seeds=None, log=None):
    """Start the services the example needs with `camel infra run <svc> --background` and wait until each answers.

    Stopped first, so every pass starts against an empty database. A service kept running between passes would carry
    its rows over, and then a step that changes a row passes on what the pass before it left rather than on the work
    of the model: step 3 sets C-207 to NL, and the next pass would find it already NL. Postgres takes about 80 s to
    come up, which is the price of that. The runner stops them when the whole run is over.

    Only a service the harness started is stopped: one that another session runs already is used as it is and left
    running, as a second one would not get its ports (the pass then starts against what that service holds).

    seeds: {service: folder under seed/} for a service that serves files (sftp): the folder is copied to infra-<svc>/
    in the pass's output folder, and the service is started in it, so it serves a fresh copy in every pass.

    A service may name its implementation after the alias, as camel infra run takes it: "aws s3" runs
    `camel infra run aws s3`; camel infra get and stop know the service by its alias (aws) only.
    """
    seeds = seeds or {}
    infra_stop_started([svc.split()[0] for svc in services])
    running = infra_running()
    others = [svc for svc in services if svc.split()[0] in running.values()]
    if others and log:
        print(f"camel infra: {', '.join(others)} runs already, not started by the harness: used as it is",
              file=log, flush=True)
    for svc in services:
        if svc in others:
            continue
        cwd = HERE
        if seeds.get(svc):
            cwd = os.path.join(OUT, "infra-" + svc.replace(" ", "-"))
            shutil.rmtree(cwd, ignore_errors=True)
            shutil.copytree(os.path.join(HERE, "seed", seeds[svc]), cwd)
            INFRA_HOME[svc] = cwd
        subprocess.run(["camel", "infra", "run"] + svc.split() + ["--background"], check=False, cwd=cwd,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    data, deadline = {}, time.time() + INFRA_TIMEOUT
    for svc in services:
        while time.time() < deadline:
            out = subprocess.run(["camel", "infra", "get", svc.split()[0], "--json"], capture_output=True, text=True).stdout
            m = re.search(r"\{.*\}", out, re.S)
            if m:
                try:
                    d = json.loads(m.group(0))
                    # since CAMEL-25392 an error is JSON too: {"status":"error","code":3,...} until the service is up
                    if d.get("status") != "error":
                        data[svc] = d
                        break
                except json.JSONDecodeError:
                    pass
            time.sleep(5)
        else:
            data[svc] = {"error": f"{svc} did not come up within {INFRA_TIMEOUT}s"}
    # the PIDs of the ones it started, to stop those and only those
    started, now = infra_started(), infra_running()
    for svc in services:
        pids = [pid for pid, alias in now.items() if alias == svc.split()[0] and pid not in running]
        if svc not in others and pids:
            started[svc.split()[0]] = pids[0]
    infra_save(started)
    return data


def apply_reference(project, cfg, reference, mcp, name, before=None):
    """Write a step's reference files, all of them, as one save.

    They used to be written in two goes, the properties first and the route once that reload had landed, because dev
    mode reloaded the routes of a change before its properties, so a route written in the same poll as the property it
    uses failed to start. CAMEL-25041 reloads one save as one batch with the properties applied first, so one go is
    right again -- and better: two writes two seconds apart reloaded the app twice, and an HTTP call in flight across
    the second reload was answered 404 by a rest route that was being rebuilt (ref12, connect-http-client step 1).
    """
    for fname in reference:
        os.makedirs(os.path.dirname(os.path.join(project, fname)) or project, exist_ok=True)
        with open(os.path.join(project, fname), "w") as f:
            f.write(reference[fname])
    return len(reference)


def error_snapshot(mcp, name):
    """The ERROR records in the log window and the error file's count, taken before a step (round 2).

    Also the INFO and WARN records already in the window: the window holds 150 records and spans the step before,
    so a log_not_regex would otherwise fail a step for output that the previous step's route produced.
    """
    lines = log_lines(mcp, name, LOG_WINDOW)
    records = {error_key(l) for l in lines if isinstance(l, dict) and (l.get("level") or "").upper() == "ERROR"}
    reloads = {reload_key(l) for l in lines if isinstance(l, dict) and is_reload(l)}
    before_msgs = {error_key(l) for l in lines
                   if isinstance(l, dict) and (l.get("level") or "").upper() in ("INFO", "WARN")}
    data, _ = jcall(mcp, "camel_get_errors", {"name": name})
    count = len(data.get("errors", []) or []) if isinstance(data, dict) else 0
    return records, count, reloads, before_msgs


def restore_seeds(project, cfg):
    """Copies back the files of the example's seed that are gone from the project, such as customer files a failed
    step's route consumed (moved into customers/.camel when it had no noop), so the checkpoint leaves the next step the
    data the example starts with. Answers whether any file was copied (r19: 8 of 12 enrich runs began step 3 without
    them)."""
    seed = cfg.get("seed")
    src = os.path.join(HERE, "seed", seed) if seed else None
    if not src or not os.path.isdir(src):
        return False
    restored = False
    for root, dirs, files in os.walk(src):
        for f in files:
            rel = os.path.relpath(os.path.join(root, f), src)
            if rel.split(os.sep)[0] in cfg.get("exclude_seeds", []):
                continue
            dst = os.path.join(project, rel)
            if not os.path.exists(dst):
                os.makedirs(os.path.dirname(dst), exist_ok=True)
                shutil.copy2(os.path.join(root, f), dst)
                restored = True
    return restored


def checkpoint_restart(mcp, name, sid, log):
    """Restarts the app after the checkpoint of a restart step, and answers its name (as the step restart does)."""
    data, raw = jcall(mcp, "camel_control", {"name": name, "action": "restart"})
    print(f"step{sid}: checkpoint restart -> {raw[:200]}", file=log, flush=True)
    time.sleep(8)
    return data["name"] if isinstance(data, dict) and data.get("name") else name


def file_matches(project, fname, rx):
    """Whether a file of a check holds the regex. A name with * is a glob in the project, and any match counts (the
    category folder of ticket-classifier, which the model's answer picks, Oct 18); else project_file."""
    if "*" in fname:
        import glob
        return any(re.search(rx, read(f) or "") for f in glob.glob(os.path.join(project, fname)) if os.path.isfile(f))
    return bool(re.search(rx, project_file(project, fname) or ""))


def test_reads(project, test, rx):
    """test_data: whether a test holds the regex, or reads a file of the project that holds it. The test names that
    file by a path from its own folder, as it names "../sample-order.json" of the project (r28n-5, -6 and -7
    test-citrus-orders s3 put the empty order in test/empty-lines-order.json and sent it with resource: file:
    "../test/empty-lines-order.json"; the test passed). Any folder of the project: q4fn-1..4 test-citrus-orders s2
    put the expected error body in ../expected-error-response.json and checked the response with it (the test
    passed, and the step was failed for the text not being in the test file)."""
    path = os.path.join(project, test)
    text = read(path) or ""
    if re.search(rx, text):
        return True
    home = os.path.dirname(path)
    named = {os.path.normpath(os.path.join(home, w)) for w in re.findall(r"[^\s\"'(),]+", text)}
    for root, dirs, files in os.walk(project):
        for f in files:
            p = os.path.normpath(os.path.join(root, f))
            if p != os.path.normpath(path) and p in named and re.search(rx, read(p) or ""):
                return True
    return False


def server_home(cfg):
    """The folder of the example's seeded infra service (the files on its SFTP server), or None."""
    for svc in cfg.get("infra_seed") or {}:
        if INFRA_HOME.get(svc):
            return INFRA_HOME[svc]
    return None


def server_paths(home, fname):
    """The files on the server a check names: a path in the server's folder, or a glob (** for any folders, so a
    batch the route moved to invoices/done and one it moved to done both count). Never the folder test-infra keeps
    its own files in (target/)."""
    import glob
    if not home:
        return []
    if "*" in fname:
        found = glob.glob(os.path.join(home, fname), recursive=True)
    else:
        found = [os.path.join(home, fname)]
    return [f for f in found if os.path.isfile(f) and not os.path.relpath(f, home).startswith("target" + os.sep)]


def server_file_matches(home, fname, rx):
    """Whether a file on the server holds the regex; with a glob, any of the files it matches. No fallback by name, as
    the project's files have: a file of the same name elsewhere is not the file on the server."""
    return any(re.search(rx, read(f) or "") for f in server_paths(home, fname))


def server_listing(home):
    """The files on the server, for the results (what a step left where)."""
    out = []
    for root, dirs, files in os.walk(home or ""):
        dirs[:] = [d for d in dirs if not (root == home and d == "target")]
        out += [os.path.relpath(os.path.join(root, f), home) for f in files]
    return sorted(out)


def restore_infra_seeds(cfg):
    """Copies back the seed files of the seeded infra service that are gone from where the seed has them, such as the
    invoice batches a step's route deleted or moved away from the server, so the next step starts from the files the
    example starts with. Answers the files copied."""
    restored = []
    for svc, seed in (cfg.get("infra_seed") or {}).items():
        home, src = INFRA_HOME.get(svc), os.path.join(HERE, "seed", seed)
        if not home or not os.path.isdir(src):
            continue
        for root, dirs, files in os.walk(src):
            for f in files:
                rel = os.path.relpath(os.path.join(root, f), src)
                dst = os.path.join(home, rel)
                if not os.path.exists(dst):
                    os.makedirs(os.path.dirname(dst), exist_ok=True)
                    shutil.copy2(os.path.join(root, f), dst)
                    restored.append(rel)
    return restored


def checkpoint_requests(cfg, sid, log):
    """Sends the example's checkpoint_requests: HTTP requests that reset the state of a service, which the files do
    not hold, once the reference runs (the SQS queue that a model's earlier try filled with messages the next step's
    consumer cannot read: the model run awsm1 of connect-aws-s3-sqs failed steps 3 and 4 on them). Each is sent once, and its answer is
    only logged (a queue that does not exist yet answers 400). Answers how many were sent."""
    for rq in cfg.get("checkpoint_requests") or []:
        try:
            data = rq["body"].encode() if rq.get("body") is not None else None
            req = urllib.request.Request(rq["url"], data=data, method=rq.get("method", "POST"), headers=rq.get("headers") or {})
            with urllib.request.urlopen(req, timeout=8) as r:
                status = r.status
        except urllib.error.HTTPError as e:
            status = e.code
        except Exception as e:
            status = str(e)[:80]
        print(f"step{sid}: checkpoint request {rq.get('method', 'POST')} {rq['url']} {rq.get('note', '')} -> {status}",
              file=log, flush=True)
    return len(cfg.get("checkpoint_requests") or [])


def project_file(project, fname):
    """A file of the project by path, else by name anywhere in it (as score reads the files of a check)."""
    content = read(os.path.join(project, fname))
    if not content:
        for root, dirs, files in os.walk(project):
            dirs[:] = [d for d in dirs if not d.startswith(".")]
            if os.path.basename(fname) in files:
                return read(os.path.join(root, os.path.basename(fname)))
    return content


def wait_for_check(mcp, name, chk, cfg, project, before, reload_at):
    """BENCH_FAST: instead of sleeping wait_seconds after the reload, poll until what the step checks is there (the
    log lines after the reload, the files the app writes), then FAST_GRACE seconds for errors that follow. The full
    wait_seconds when the step has nothing positive to wait for, expects errors, or (FAST_NEG_FULL) forbids output.
    Only how long to wait changes: score judges the step afterwards exactly as before. Returns the seconds waited."""
    t0, limit = time.time(), cfg["wait_seconds"]
    regexes = chk.get("log_regex")
    regexes = [] if regexes is None else (regexes if isinstance(regexes, list) else [regexes])
    files = chk.get("files") or {}
    # the files a route writes on the server (a receipt it uploads) are waited for as the project's files are
    server = chk.get("server_files") or {}
    home = server_home(cfg)
    if (not regexes and not files and not server) or chk.get("min_errors") or (FAST_NEG_FULL and chk.get("log_not_regex")):
        time.sleep(limit)
        return limit
    seen_msgs = before.get("log_records") or set()
    need = chk.get("min_log", 1)

    def msg(l): return (l.get("message") or l.get("msg") or "") + ("\n" + l["detail"] if l.get("detail") else "")

    def fresh_ok(l):
        if not isinstance(l, dict) or (l.get("level") or "").upper() not in ("INFO", "WARN"):
            return False
        if any(t in msg(l) for t in ("Error reloading routes", "Reload failed", "Failed to create route")):
            return False
        if error_key(l) in seen_msgs:
            return False
        t = tod(l.get("time") or l.get("timestamp"))
        return reload_at is None or t is None or at_or_after(t, reload_at)
    while time.time() - t0 < limit:
        fresh = [msg(l) for l in log_lines(mcp, name, LOG_WINDOW) if fresh_ok(l)]
        logs_ok = all(sum(1 for m in fresh if re.search(rx, m, re.S)) >= need for rx in regexes)
        files_ok = all(file_matches(project, f, rx) for f, rx in files.items())
        files_ok = files_ok and all(server_file_matches(home, f, rx) for f, rx in server.items())
        if logs_ok and files_ok:
            time.sleep(max(0.0, min(FAST_GRACE, limit - (time.time() - t0))))
            return round(time.time() - t0, 1)
        time.sleep(FAST_POLL)
    return round(time.time() - t0, 1)


def wait_quiet(mcp, name, quiet, limit):
    """BENCH_FAST: wait until the log has had no new record for quiet seconds (at most limit): the burst of a reload is
    over, so the next step's snapshot is taken in a quiet state. Returns the seconds waited."""
    t0 = time.time(); last = None; since = t0
    while time.time() - t0 < limit:
        keys = sorted(error_key(l) for l in log_lines(mcp, name, 20) if isinstance(l, dict))
        fp = tuple(keys[-3:])
        if fp != last:
            last, since = fp, time.time()
        elif time.time() - since >= quiet:
            break
        time.sleep(FAST_POLL)
    return round(time.time() - t0, 1)


def probe(pr):
    """One HTTP request of a step check: {"method", "url", "headers", "body", "expect_status", "body_regex"}; the
    server may still be settling after the reload, so the request is retried a few times until the expected status."""
    method = pr.get("method", "GET"); url = pr["url"]; want = int(pr.get("expect_status", 200))
    out = {"url": url, "method": method, "ok": False, "status": None, "body": ""}
    full = ""
    for _ in range(6):
        try:
            data = pr["body"].encode() if pr.get("body") is not None else None
            req = urllib.request.Request(url, data=data, method=method, headers=pr.get("headers") or {})
            with urllib.request.urlopen(req, timeout=8) as r:
                out["status"], full = r.status, r.read().decode(errors="replace")
        except urllib.error.HTTPError as e:
            out["status"], full = e.code, e.read().decode(errors="replace")
        except Exception as e:
            out["status"], full = None, str(e)[:200]
        # the result keeps the start of the body; the regex is matched on all of it (the /orders/{id} path of a
        # generated API description comes after the first 600 characters, rcref Oct 18)
        out["body"] = full[:600]
        # the status alone is not enough: right after a reload the previous route may still answer 200 with its own
        # body, and that is not the answer the step asks for -- retry until the body matches too
        if out["status"] == want and body_matches(pr.get("body_regex"), full):
            break
        time.sleep(2)
    out["ok"] = out["status"] == want and body_matches(pr.get("body_regex"), full)
    return out


# how much of each tool answer the trace keeps: 800 cut the hints the analysis needs to see (r20)
TRACE_RESULT_CHARS = 4000


def body_matches(rx, body):
    """The check is about what the route answers, not how it spaces it: a pretty printed JSON body is the same
    answer as a compact one, so the regex is tried against the text and against the body re-serialized compactly."""
    if not rx:
        return True
    if re.search(rx, body or "", re.S):
        return True
    try:
        compact = json.dumps(json.loads(body), separators=(",", ":"), ensure_ascii=False)
    except Exception:
        return False
    return re.search(rx, compact, re.S) is not None


# the app in dev mode that the harness started (camel run --source-dir): a test_run step stops it and starts it again
DEV_APP = {}
# test_run: the longest a `camel test run` may take. A verify that never sees its log line gives up after about two
# minutes, and a passing test of three HTTP cases takes about 12 s
TEST_TIMEOUT = int(os.environ.get("BENCH_TEST_TIMEOUT", "300"))


def start_dev_app(project, name, mode="a"):
    """Starts the app in dev mode from the project folder (the README's camel run, with --source-dir so a file the
    model adds later is part of it), and waits for its routes; its console goes to camel-run.out (appended on a
    restart). Answers the process."""
    out_path = os.path.join(OUT, "camel-run.out")
    started = read(out_path).count("Routes startup") if mode == "a" else 0
    run_out = open(out_path, mode)
    # the scan interval camel_run uses since CAMEL-25661; the ? makes it optional, so a Camel without the option
    # logs a WARN and starts
    proc = subprocess.Popen(["camel", "run", "--source-dir=" + project, "--dev", "--name=" + name, "--logging-color=false",
                             "--prop=camel.main.?routesReloadInterval=500"],
                            stdout=run_out, stderr=subprocess.STDOUT, cwd=project)
    for _ in range(60):
        time.sleep(1)
        if read(out_path).count("Routes startup") > started or proc.poll() is not None:
            break
    time.sleep(3)
    DEV_APP.update({"proc": proc, "project": project, "name": name})
    return proc


def harness_pids():
    """The PIDs of the running Camel apps of the harness (camel ps): the ones that run from a folder of it, as the dev
    app, the peer, the apps the model starts with camel_run (in the project) and the integrations a Citrus test starts
    do. Another session's apps run from its own folders and are left alone: on Nov 6 run_test stopped chaosdemo of
    another session, as it then stopped every app that started while a test ran."""
    out = subprocess.run(["camel", "ps", "--json"], capture_output=True, text=True).stdout
    try:
        pids = [str(p.get("pid")) for p in json.loads(out[out.index("["):])]
    except (ValueError, AttributeError):
        return set()
    here = os.path.realpath(HERE)
    return {pid for pid in pids if (os.path.realpath(app_folder(pid) or "/") + os.sep).startswith(here + os.sep)}


def app_folder(pid):
    """The folder a Camel app runs from: runtime.directory of its status file, as camel restart takes it, else its
    working directory (an app that has not written its status file yet)."""
    try:
        with open(os.path.expanduser(f"~/.camel/{pid}-status.json")) as f:
            folder = (json.load(f).get("runtime") or {}).get("directory")
        if folder:
            return folder
    except Exception:
        pass
    out = subprocess.run(["lsof", "-a", "-p", pid, "-d", "cwd", "-Fn"], capture_output=True, text=True).stdout
    m = re.search(r"^n(.+)$", out, re.M)
    return m.group(1) if m else None


def stop_harness_apps(keep=()):
    """Stops the running Camel apps of the harness but the PIDs in keep, waits until they are gone (their ports with
    them) and kills what is left after 30 s. Answers the PIDs it stopped."""
    pids = sorted(harness_pids() - set(keep))
    for pid in pids:
        subprocess.run(["camel", "stop", pid], capture_output=True)
    deadline = time.time() + 30
    while pids and time.time() < deadline and harness_pids() & set(pids):
        time.sleep(1)
    for pid in harness_pids() & set(pids):
        try:
            os.kill(int(pid), signal.SIGKILL)
        except (OSError, ValueError):
            pass
    return pids


def run_test(project, test_file, name, sid, log):
    """test_run: runs `camel test run <file>` in the project folder, as a person runs the Citrus test of an example,
    and answers whether it passed. The test starts the integration itself (its camel jbang run action), on the port of
    the app in dev mode, so the dev app is stopped first and started again afterwards, as a person would do it. An
    integration that the test left running (it failed before its own stop) is stopped, and a test that hangs is
    killed after TEST_TIMEOUT seconds, so nothing stays behind. The console of the test goes to step<n>.test-run.out."""
    t0 = time.time()
    proc = DEV_APP.get("proc")
    # camel stop waits until the process is gone, and the app is a child of the harness: it stays a zombie until the
    # harness reaps it, so camel stop would wait out its own 60 s. Stop it, reap it, and then camel stop returns
    stop = subprocess.Popen(["camel", "stop", name], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    if proc is not None:
        try:
            proc.wait(timeout=30)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait()
    try:
        stop.wait(timeout=30)
    except subprocess.TimeoutExpired:
        stop.kill()
    before = harness_pids()
    out_path = os.path.join(OUT, f"step{sid}.test-run.out")
    rc = None
    with open(out_path, "w") as out:
        test = subprocess.Popen(["camel", "test", "run", test_file], cwd=project, stdout=out, stderr=subprocess.STDOUT,
                                start_new_session=True)
        try:
            rc = test.wait(timeout=TEST_TIMEOUT)
        except subprocess.TimeoutExpired:
            os.killpg(test.pid, signal.SIGTERM)
            try:
                test.wait(timeout=15)
            except subprocess.TimeoutExpired:
                os.killpg(test.pid, signal.SIGKILL)
    # what the test left running of its own, until it is gone (the app's port with it), else killed
    left = stop_harness_apps(keep=before)
    text = re.sub(r"\x1b\[[0-9;]*m", "", read(out_path))   # without the colours of the console
    summary = re.findall(r"Total tests run: \d+, Passes: \d+, Failures: \d+, Skips: \d+", text)
    # passed: the exit code and the summary agree; a test file that does not load fails with exit code 1
    passed = rc == 0 and bool(summary) and re.search(r"Passes: [1-9]\d*, Failures: 0", summary[-1]) is not None
    failure = [m.strip() for m in re.findall(r"(?:Caused by|ValidationException|CitrusRuntimeException|ERROR)[^\n]*", text)][:3]
    start_dev_app(project, name)
    info = {"file": test_file, "exit": rc, "passed": passed, "summary": summary[-1] if summary else None,
            "failure": failure, "seconds": round(time.time() - t0, 1), "left_running": left}
    print(f"step{sid}: camel test run {test_file} -> exit {rc}, {info['summary']}, {info['seconds']}s"
          + (f", stopped {left}" if left else ""), file=log, flush=True)
    return info


def score(step, project, cfg, mcp, name, before, log=None):
    chk = step["check"]
    route = read(os.path.join(project, cfg["route_file"])); props = read(os.path.join(project, cfg.get("props_file", "application.properties")))
    result = {"file_ok": True, "props_ok": True, "log_ok": True, "errors": 0}
    if chk.get("file_regex") and not re.search(chk["file_regex"], route):
        result["file_ok"] = False
    if chk.get("file_regex2") and not re.search(chk["file_regex2"], route):
        result["file_ok"] = False
    if chk.get("file_not_regex") and re.search(chk["file_not_regex"], route):
        result["file_ok"] = False
    if chk.get("props_regex") and not re.search(chk["props_regex"], props):
        result["props_ok"] = False
    # wait for a reload record newer than the step's snapshot (up to 24 s), then the example's own wait (round 2 waited
    # for the JDK WatchService, which polled about every 10 s on macOS; since CAMEL-25032 dev mode scans every 2 s)
    seen_reloads = before.get("reload_records") or set()
    reload_at = None
    polls, gap = (int(24 / FAST_POLL), FAST_POLL) if FAST else (12, 2)
    for _ in range(polls):
        fresh_reloads = [l for l in log_lines(mcp, name, LOG_WINDOW)
                         if isinstance(l, dict) and is_reload(l) and reload_key(l) not in seen_reloads]
        if fresh_reloads:
            # the reload this step caused: what the step forbids is only forbidden from here on, whatever the route
            # logged while the model was still writing (the step before it may have been the one provoking it)
            # the last of them: a model that wrote twice in one step is judged on the state it left behind
            # but a reload that changed no route ("changed:0", a repair the YAML loader made anyway) leaves the routes
            # as they were: what they logged before it still counts (r23l-5 file-processing s3: the files were moved
            # on the first write, and the second write reloaded with changed:0, so nothing could log after it)
            changing = [l for l in fresh_reloads if "changed:0)" not in (l.get("message") or l.get("msg") or "")]
            times = [t for t in (tod(l.get("time") or l.get("timestamp")) for l in (changing or fresh_reloads)) if t is not None]
            # the last of them across midnight too: 23:59:58 is before 00:00:02
            reload_at = max(times, key=lambda t: t + (86400 if t < max(times) - 43200 else 0)) if times else None
            break
        time.sleep(gap)
    # CAMEL-24886: probes are the README's curl: an HTTP request after the reload, its status and body checked
    result["probes"] = [probe(pr) for pr in (chk.get("probes") or [])]
    if any(not pr["ok"] for pr in result["probes"]):
        result["log_ok"] = False
    if FAST:
        result["waited"] = wait_for_check(mcp, name, chk, cfg, project, before, reload_at)
    else:
        time.sleep(cfg["wait_seconds"])
    # (after the wait: a file the app writes on the reload, an outbox or an archive, exists only then)
    # round 2: other files of the project (a Java bean, beans.yaml, a stylesheet, a dropped data file)
    for fname, rx in (chk.get("files") or {}).items():
        # by path, else by name anywhere in the project (a class the model put under src/main/java is the same class);
        # a name with * is a glob
        if not file_matches(project, fname, rx):
            result["file_ok"] = False
    # test_data {test: regex}: what a test sends holds the regex, in the test itself or in a file under its folder
    # that it reads (a request body in resource: file:)
    for fname, rx in (chk.get("test_data") or {}).items():
        if not test_reads(project, fname, rx):
            result["file_ok"] = False
    # the files on the server of a seeded infra service: server_files {path or glob: regex} must be there and match,
    # server_not_files [path or glob] must be gone (a batch the route moved away)
    home = server_home(cfg)
    if chk.get("server_files") or chk.get("server_not_files"):
        for fname, rx in (chk.get("server_files") or {}).items():
            if not server_file_matches(home, fname, rx):
                result["file_ok"] = False
        if any(server_paths(home, fname) for fname in chk.get("server_not_files") or []):
            result["file_ok"] = False
    if home:
        result["server_files"] = server_listing(home)
    lines = log_lines(mcp, name, LOG_WINDOW)
    def lvl(l): return (l.get("level") or "").upper()
    # a multi-line message (a pretty-printed body) comes as one record with a detail block: match on both
    def msg(l): return (l.get("message") or l.get("msg") or "") + ("\n" + l["detail"] if l.get("detail") else "")
    # a failed reload is a WARN that quotes the route (the endpoint URI with its values), so a log_regex on a value
    # matched the failure itself; those records are not what the route logged (Kamelet side check, kb-1)
    def reload_failure(l): return any(t in msg(l) for t in ("Error reloading routes", "Reload failed", "Failed to create route"))
    recent = [l for l in lines if isinstance(l, dict) and lvl(l) in ("INFO", "WARN") and not reload_failure(l)]
    # only what this step produced: the window spans the step before, whose route may legitimately have logged what
    # this step forbids (a circuit breaker step forbids ConnectException, which the step before it provokes), and what
    # this step asks for: r17 transform-groovy step 3 passed 3 times on the line step 2 had logged, with a route that
    # rejected both orders (the wait already looked only at these records; the score now does too)
    seen_msgs = before.get("log_records") or set()

    def after_reload(l):
        if reload_at is None:
            return True
        t = tod(l.get("time") or l.get("timestamp"))
        return t is None or at_or_after(t, reload_at)
    fresh_recs = [l for l in recent if error_key(l) not in seen_msgs and after_reload(l)]
    fresh = [msg(l) for l in fresh_recs]
    # round 2: log_regex may be a list (all must match), or absent (a step with nothing to see in the log)
    regexes = chk.get("log_regex")
    regexes = [] if regexes is None else (regexes if isinstance(regexes, list) else [regexes])
    matched = []
    for rx in regexes:
        found = [m for m in fresh if re.search(rx, m, re.S)]
        if len(found) < chk.get("min_log", 1):
            result["log_ok"] = False
        matched = found if not matched else matched
    if chk.get("log_not_regex") and any(re.search(chk["log_not_regex"], m, re.S) for m in fresh):
        result["log_ok"] = False
    if chk.get("interval_min") and len(matched) >= 2:
        ts = [l.get("time") or l.get("timestamp") or "" for l in fresh_recs if re.search(regexes[0], msg(l), re.S)][:2]
        try:
            if abs(tod(ts[0]) - tod(ts[1])) < chk["interval_min"]:
                result["log_ok"] = False
        except Exception:
            pass
    # the step ends on a failed reload: the app runs the routes of before (or none), not what the model wrote
    fresh_reload_recs = [l for l in lines if isinstance(l, dict) and is_reload(l) and reload_key(l) not in seen_reloads]
    if fresh_reload_recs:
        last_reload = max(fresh_reload_recs, key=lambda l: tod(l.get("time") or l.get("timestamp")) or 0)
        if "Error reloading routes" in msg(last_reload):
            result["reload_failed"] = True
            result["log_ok"] = False
    # round 2: errors are counted per step (the log window and the error file keep an earlier step's stack traces)
    seen = before.get("error_records") or set()
    began = before.get("began")

    def in_step(l):
        # BENCH_FAST: an error logged before the step began is the step before's, however late it came in
        if not FAST or began is None:
            return True
        t = tod(l.get("time") or l.get("timestamp"))
        b = tod(time.strftime("%H:%M:%S", time.localtime(began)))
        if t is None or b is None:
            return True
        return t + (86400 if t < b - 43200 else 0) >= b - 0.5
    result["errors"] = sum(1 for l in lines if isinstance(l, dict) and lvl(l) == "ERROR" and error_key(l) not in seen
                           and in_step(l))
    data, _ = jcall(mcp, "camel_get_errors", {"name": name})
    if isinstance(data, dict):
        errs = data.get("errors", []) or []
        count = before.get("error_count", 0)
        # the error records carry their time (epoch millis): only the ones at or after the step began
        new = records_since(errs, began if FAST else None, count)
        if FAST and began is not None:
            # the count of before Nov 5 2026, which took errs[count:] (the oldest records), kept to compare a series
            # with the ones before it: a step whose errors had no ERROR line in the log could count none of them
            result["errors_old_slice"] = result["errors"] + sum(
                1 for e in errs[count:] if not isinstance(e, dict) or not isinstance(e.get("timestamp"), (int, float))
                or e["timestamp"] >= (began - 0.5) * 1000)
        # handled failures are counted apart, so a message that went to a dead letter channel is still seen; with them,
        # the count of the rule before Nov 11 2026 (errors_with_handled)
        handled = [e for e in new if is_handled(e)]
        new = [e for e in new if not is_handled(e)]
        result["handled_errors"] = len(handled)
        result["handled_detail"] = [handled_descr(e) for e in handled][:5]
        result["errors_with_handled"] = result["errors"] + len(new) + len(handled)
        result["errors"] += len(new)
        # what they were, not just how many: a step that fails on errors alone cannot be judged from a count
        result["error_detail"] = [str(e)[:300] for e in new][:5]
        # and when, for every counted record: error_detail keeps 300 characters of 5 records, which cut elapsed off 323
        # of the 353 records of r28 (the endpoint URIs come first), so a re-score had to guess
        result["error_times"] = [record_times(e) for e in new]
    result.setdefault("errors_old_slice", result["errors"])
    diff = list(difflib.unified_diff(before["route"].splitlines(), route.splitlines(), lineterm="", n=0))
    diffp = list(difflib.unified_diff(before["props"].splitlines(), props.splitlines(), lineterm="", n=0))
    result["changed_lines"] = sum(1 for l in diff + diffp if (l.startswith("+") or l.startswith("-")) and not l.startswith(("+++", "---")))
    # round 2: a step may expect errors (the supplier throwing nine times) or tolerate them
    errors_fine = result["errors"] == 0 or bool(chk.get("errors_ok"))
    # failures a step provokes on purpose count also when they were handled (a circuit breaker's fallback)
    provoked = result["errors"] + result.get("handled_errors", 0)
    if chk.get("min_errors") and provoked < chk["min_errors"]:
        errors_fine = False
    # test_run: the Citrus test the step asks for passes with `camel test run` (run last: the app is stopped while the
    # test runs, and the checks above are on the app the model left running)
    if chk.get("test_run") and DEV_APP:
        result["test_run"] = run_test(project, chk["test_run"], name, step["id"], log)
        result["test_ok"] = result["test_run"]["passed"]
    elif chk.get("test_run"):
        result["test_ok"] = False
    # ok_final: the end state is right (files and log), whatever happened on the way; ok also needs no errors
    result["ok_final"] = result["file_ok"] and result["props_ok"] and result["log_ok"] and result.get("test_ok", True)
    result["ok"] = result["ok_final"] and errors_fine
    # ok with the count of before Nov 5 2026 (errors_old_slice), to tell what the new count changes in a series
    old_fine = result["errors_old_slice"] == 0 or bool(chk.get("errors_ok"))
    if chk.get("min_errors") and result["errors_old_slice"] < chk["min_errors"]:
        old_fine = False
    result["ok_old_slice"] = result["ok_final"] and old_fine
    # ok with the rule before Nov 11 2026, when handled failures counted as errors
    with_handled = result.setdefault("errors_with_handled", result["errors"])
    result["ok_with_handled"] = result["ok_final"] and (with_handled == 0 or bool(chk.get("errors_ok"))) and not (
        chk.get("min_errors") and provoked < chk["min_errors"])
    # ok_lastwrite: the end state is right and the model's last version logged no errors; the errors of attempts it
    # fixed on the way do not count (they do in ok). Without a write in the step it is the same as ok
    last = before.get("last_write")
    older = 0
    if last is not None:
        log_errors = [l for l in lines if isinstance(l, dict) and lvl(l) == "ERROR" and error_key(l) not in last[0]
                      and error_key(l) not in seen]
        after = len(log_errors)
        if isinstance(data, dict):
            errs = data.get("errors", []) or []
            # the records that failed after the last write (by their time, see records_since). A record whose exchange
            # began before the reload of the last write is from the version before it, even when it failed after it: a
            # request in flight that the reload cut off (r27n jms s3, 3 runs), or the old route between the write and
            # its reload (r28l-6 connect-http-client s1). Its record reached the error file after the write's
            # snapshot, as the app writes that file about once a second. A record that does not tell when its exchange
            # began counts, and so do the ERROR records of the log
            newest = [e for e in records_since(errs, before.get("last_write_sent") if FAST else None,
                                               max(last[1], before.get("error_count", 0))) if not is_handled(e)]
            old = [began_before(e, before.get("last_write_at"), before.get("last_write_spare", 0.5)) for e in newest]
            older = sum(old)
            after += len(newest) - older
            # the ERROR line the error handler logged for a record of the version before is of that version too
            # (q4jn-9 ai-ticket-classifier s1: "Failed delivery for (MessageId: X on ExchangeId: X)")
            old_ids = {e.get("exchangeId") for e, o in zip(newest, old) if o and e.get("exchangeId")}
            same = sum(1 for l in log_errors if any(i in msg(l) for i in old_ids))
            after -= same
            older += same
            result["errors_after_last_write_times"] = [record_times(e) for e, o in zip(newest, old) if not o]
            result["errors_older_version_times"] = [record_times(e) for e, o in zip(newest, old) if o]
    else:
        after = result["errors"]
    result["errors_after_last_write"] = after
    # how many errors after the last write were left out, as their exchange began before its reload
    result["errors_older_version"] = older
    # when the last write was sent and when the version began (epoch seconds), and the seconds to spare of began_before
    for k in ("last_write_sent", "last_write_at", "last_write_spare"):
        result[k] = before.get(k)
    lastwrite_fine = after == 0 or bool(chk.get("errors_ok"))
    if chk.get("min_errors") and provoked < chk["min_errors"]:
        lastwrite_fine = False
    result["ok_lastwrite"] = result["ok_final"] and lastwrite_fine
    result["log_sample"] = [msg(l) for l in recent][:5]
    return result, route, props


def main():
    cfg = json.load(open(os.path.join(HERE, os.environ.get("BENCH_STEPS", "steps.json"))))
    project = cfg["project"]
    if not os.path.isabs(project):
        project = os.path.join(HERE, project)
    os.makedirs(OUT, exist_ok=True)
    log = open(os.path.join(OUT, "run.log"), "a")
    mcp = McpClient(MCP_URL); init = mcp.initialize(); all_tools = mcp.list_tools()
    instructions = ((init or {}).get("result") or {}).get("instructions") if isinstance(init, dict) else None
    tools = to_ollama_tools(all_tools, BARE_TOOLS if BARE else SHARED + EXTRA)
    print(f"tools: {[t['function']['name'] for t in tools]}", file=log, flush=True)

    proc = None
    peer = None
    if cfg.get("infra"):
        # the services the example connects to, as its README starts them: the sql example's postgres. Left running
        # when the pass ends, so the next pass of the same example does not pay the startup again (about 80 s); the
        # runner stops them when the whole run is over
        t0 = time.time()
        data = infra_start(cfg["infra"], cfg.get("infra_seed"), log)
        print(f"camel infra run {' '.join(cfg['infra'])} -> {json.dumps(data)[:300]} ({time.time() - t0:.0f}s)",
              file=log, flush=True)
        for svc, home in INFRA_HOME.items():
            print(f"{svc} serves {home}: {server_listing(home)}", file=log, flush=True)
        for svc, d in data.items():
            if isinstance(d, dict) and d.get("error"):
                print(f"ABORT: {d['error']}", file=log, flush=True)
                raise SystemExit(f"{svc} did not come up")
    if cfg.get("peer"):
        # CAMEL-24886: a second app the example talks to (the stock API behind a client), from its own directory
        pd = os.path.join(HERE, cfg["peer"]["project"]); pname = cfg["peer"]["name"]
        peer_out = open(os.path.join(OUT, "peer-run.out"), "w")
        peer = subprocess.Popen(["camel", "run", "--source-dir=" + pd, "--name=" + pname, "--logging-color=false"],
                                stdout=peer_out, stderr=subprocess.STDOUT, cwd=pd)
        for _ in range(60):
            time.sleep(1)
            if "Routes startup" in read(os.path.join(OUT, "peer-run.out")) or peer.poll() is not None:
                break
        time.sleep(2)
        print(f"peer camel run --source-dir -> pid {peer.pid} name {pname}", file=log, flush=True)
    if cfg.get("source_dir"):
        # round 2: camel run --source-dir watches the whole directory, so a bean file or a Java class the model adds
        # later is part of the app (the MCP camel_run starts with the files of the moment, and a restart replays
        # them); the MCP tools find the integration by name
        name = os.path.basename(project)
        proc = start_dev_app(project, name, "w")
        print(f"camel run --source-dir -> pid {proc.pid} name {name}", file=log, flush=True)
    else:
        # start the integration once, in dev mode, through the MCP server
        data, raw = jcall(mcp, "camel_run", {"directory": project})
        print(f"camel_run -> {raw[:300]}", file=log, flush=True)
        name = (data or {}).get("name") or os.path.basename(project)
        time.sleep(6)

    base_system = SYSTEM.replace("{directory}", project).replace("{name}", name)
    if SERVER_INSTRUCTIONS:
        if instructions:
            base_system += "\nThe Camel MCP server's own instructions:\n" + instructions.strip() + "\n"
        print(f"server instructions: {len(instructions or '')} chars", file=log, flush=True)
    if BARE:
        # the guidelines about tools it does not have would only confuse it
        base_system = "\n".join(l for l in base_system.splitlines()
                                 if not any(t in l for t in ("camel_validate_source", "camel_catalog_sample")))
        base_system = base_system.replace(" (camel_catalog_doc has the option names)", "")
    messages = [{"role": "system", "content": base_system}]
    groups_fp = None
    results = []
    try:
        for step in cfg["steps"]:
            sid = step["id"]
            if TOOL_GROUPS and not REFERENCE and not NEGATIVE and not BARE:
                data, raw = jcall(mcp, "camel_runtime_tool_groups", {"nameOrPid": name})
                if isinstance(data, dict) and data.get("fingerprint") != groups_fp:
                    groups_fp = data.get("fingerprint")
                    extra = [t for g in data.get("groups") or [] for t in g.get("tools") or []]
                    tools = to_ollama_tools(all_tools, SHARED + EXTRA + [t for t in extra if t not in SHARED + EXTRA])
                    guidance = [g["guidance"] for g in data.get("groups") or [] if g.get("guidance")]
                    messages[0]["content"] = base_system + (
                        "\nThe running integration:\n" + "".join("- " + g + "\n" for g in guidance) if guidance else "")
                print(f"step{sid}: tool groups {groups_fp} -> {raw[:300]}", file=log, flush=True)
            before = {"route": read(os.path.join(project, cfg["route_file"])), "props": read(os.path.join(project, cfg.get("props_file", "application.properties")))}
            before["error_records"], before["error_count"], before["reload_records"], before["log_records"] \
                = error_snapshot(mcp, name)
            before["began"] = time.time()
            trace = open(os.path.join(OUT, f"step{sid}.trace.jsonl"), "w")
            messages.append({"role": "user", "content": step["request"]})
            calls = 0; tokens = 0; t0 = time.time(); writes = 0; refused = 0; answer = ""
            # the errors as they stood after the model's last accepted write: what came after is what its final
            # version did; what came before were attempts it fixed (ok_lastwrite)
            before["last_write"] = None
            if REFERENCE:
                # the reference files stand in for the model's edits; the checks then score the steps file itself
                writes += apply_reference(project, cfg, step.get("reference") or {}, mcp, name, before)
                answer = "(reference)"
            elif NEGATIVE:
                answer = "(negative pass: nothing written)"
            while not REFERENCE and not NEGATIVE:
                try:
                    try:
                        data, secs = ollama_chat(messages, tools)
                    except urllib.error.HTTPError as e:
                        # a 500 from Ollama is its own parse failure of the answer ("qwen tool call parsing failed:
                        # expected element type <function> but have <parameter>"), not the model's step: r23 lost three
                        # filter s1 steps on the first turn, on a prompt that passed 7 of 7 in r22. One more try.
                        if e.code != 500:
                            raise
                        trace.write(json.dumps({"error": str(e), "retry": True}) + "\n"); trace.flush()
                        time.sleep(5)
                        data, secs = ollama_chat(messages, tools)
                except Exception as e:
                    trace.write(json.dumps({"error": str(e)}) + "\n"); break
                msg = data["message"]; tokens += data.get("eval_count", 0)
                trace.write(json.dumps({"secs": round(secs, 1), "eval": data.get("eval_count"), "prompt_eval": data.get("prompt_eval_count"),
                                        "done": data.get("done_reason"),
                                        "tool_calls": msg.get("tool_calls"), "content": (msg.get("content") or "")[:500]}) + "\n"); trace.flush()
                if data.get("done_reason") == "length" and not msg.get("tool_calls"):
                    # an answer cut at NUM_PREDICT: Ollama returns it without its tool call. It stays out of the
                    # conversation (it is mostly repeated text), the model is told, and it counts as a call, so a
                    # model that runs away again ends the step instead of looping
                    calls += 1
                    if calls >= MAX_TOOL_CALLS:
                        break
                    messages.append({"role": "user", "content": f"Your last answer was cut off after {NUM_PREDICT} tokens,"
                                     " before its tool call was complete, so nothing was done. Send a shorter call: change"
                                     " one part of a file at a time with camel_edit_file."})
                    continue
                messages.append({"role": "assistant", "content": msg.get("content") or "", "tool_calls": msg.get("tool_calls")})
                if msg.get("tool_calls") and calls < MAX_TOOL_CALLS:
                    for tc in msg["tool_calls"]:
                        fn = tc["function"]; calls += 1
                        args = fn.get("arguments") or {}
                        if isinstance(args, str):
                            try:
                                args = json.loads(args)
                            except Exception:
                                args = {}
                        args = dict(args)
                        if fn["name"] in ("camel_get_files", "camel_write_file", "camel_edit_file", "camel_validate_source",
                                          "camel_run") and "directory" not in args:
                            args["directory"] = project
                        if fn["name"] in ("camel_get_log", "camel_get_errors", "camel_control", "camel_eval_expression") and "name" not in args:
                            args["name"] = name
                        # the runtime tools take nameOrPid; the AI panel always means the selected integration, and
                        # without it they fail on "multiple processes running" when a peer app runs beside it
                        if fn["name"].startswith("camel_runtime_") and not args.get("nameOrPid"):
                            args["nameOrPid"] = name
                        if fn["name"] in ("camel_write_file", "camel_edit_file"):
                            writes += 1
                        t_call = time.time()
                        try:
                            out = mcp.call(fn["name"], args)
                        except Exception as e:
                            out = "ERROR: " + str(e)
                        # how long the tool took (a write waits for the dev-mode reload: CAMEL-25661)
                        ms = round((time.time() - t_call) * 1000)
                        if fn["name"] in ("camel_write_file", "camel_edit_file") and ('"invalid"' in out
                                or '"not-found"' in out or '"ambiguous"' in out or out.startswith("ERROR")):
                            refused += 1
                        elif fn["name"] in ("camel_write_file", "camel_edit_file"):
                            before["last_write"] = error_snapshot(mcp, name)
                            before["last_write_sent"] = t_call
                            # when the app's current version began (ok_lastwrite: an exchange that began before it ran on
                            # the version before). Only a write that the app reloaded starts a version, and at the
                            # reload, not when the write was sent: the old routes run until then (r28l-6
                            # connect-http-client s1: 3 errors of the old route, 0.48 s before the reload, counted
                            # against the new one). The answer of the write does not say when, but the snapshot just
                            # read the log: the time the app logged the reload, compared with the times of its error
                            # records on the same clock, so with 0.1 s to spare (the new routes start just before the
                            # record). Not the time the write answered: that comes once the routes logged something or
                            # 3 s passed (CAMEL-25513), and a handled error of the new version in between would be
                            # hidden. Without the record, the time the write was sent, with 0.5 s
                            if reloaded(out):
                                at = reload_logged(before["last_write"][2], t_call, time.time())
                                before["last_write_at"], before["last_write_spare"] = (at, 0.1) if at else (t_call, 0.5)
                            elif reload_status(out) == "properties":
                                # a properties write starts a version too: the app reloads the properties and then
                                # restarts the routes, after the write answered, so the snapshot has no reload record.
                                # An exchange that began before the write was sent ran on the old properties (q4jn-9
                                # ai-ticket-classifier s1: 2 errors of ${ollama.base.url}, begun 1.5 s before the
                                # write that fixed it, failed after it and counted against the right version)
                                before["last_write_at"], before["last_write_spare"] = t_call, 0.5
                        chars = len(out)
                        out = out[:CATALOG_RESULT_CAP if fn["name"] == "camel_catalog_doc" else TOOL_RESULT_CAP]
                        trace.write(json.dumps({"tool": fn["name"], "ms": ms, "args": {k: (v if k != "content" else v[:1500]) for k, v in args.items()}, "result": out[:TRACE_RESULT_CHARS], "chars": chars, "shown": len(out)}) + "\n"); trace.flush()
                        messages.append({"role": "tool", "content": out, "tool_name": fn["name"]})
                    continue
                answer = msg.get("content") or ""
                break
            if cfg.get("restart_each_step") or step.get("restart"):
                # round 2: the README's "run after each step" where a reload is not enough: a new or changed Java
                # class is not compiled on a reload, so the step says restart and the harness restarts (the request
                # says so too, a model that restarts itself is fine)
                data, raw = jcall(mcp, "camel_control", {"name": name, "action": "restart"})
                print(f"step{sid}: camel_control restart -> {raw[:200]}", file=log, flush=True)
                if isinstance(data, dict) and data.get("name"):
                    name = data["name"]
                time.sleep(8)
            try:
                res, route_after, props_after = score(step, project, cfg, mcp, name, before, log)
            except Exception as e:
                # a check that cannot be read fails the step instead of ending the example (r21n-7 ended after step 1)
                print(f"step{sid}: scoring failed: {e!r}", file=log, flush=True)
                res = {"file_ok": False, "props_ok": False, "log_ok": False, "errors": 0, "changed_lines": 0, "ok": False,
                       "ok_final": False, "ok_lastwrite": False, "score_error": repr(e)}
                route_after = read(os.path.join(project, cfg["route_file"]))
                props_after = read(os.path.join(project, cfg.get("props_file", "application.properties")))
            res.update({"step": sid, "request": step["request"], "tool_calls": calls, "writes": writes, "refused_writes": refused,
                        "seconds": round(time.time() - t0, 1), "tokens": tokens, "answer": answer[:400]})
            # a step passes when the model's last version is right (ok_lastwrite): the errors of the attempts it fixed
            # in the step do not count, as a person steers a model to the right version (Claus, Dec 7 2026). ok stays the
            # strict score: no error on the way
            res["passed"] = bool(res.get("ok_lastwrite", res["ok"]))
            results.append(res)
            with open(os.path.join(OUT, f"step{sid}.after.yaml"), "w") as f:
                f.write(route_after)
            probes = "".join("P" if pr["ok"] else "F" for pr in res.get("probes") or [])
            print(f"step{sid}: ok={res['ok']} passed={res['passed']} file={res['file_ok']} props={res['props_ok']} log={res['log_ok']} errors={res['errors']} "
                  + (f"probes={probes} " if probes else "")
                  + f"changed_lines={res['changed_lines']} calls={calls} writes={writes} refused={refused} secs={res['seconds']} tokens={tokens}", file=log, flush=True)
            trace.close()
            if step.get("reference"):
                removed = False
                for fname in step["reference"]:
                    # a same-named file elsewhere (the model's copy of a Java class under src/main/java) would be a
                    # second class of the same name after the fix: remove it
                    for root, dirs, files in os.walk(project):
                        dirs[:] = [d for d in dirs if not d.startswith(".")]
                        other = os.path.join(root, os.path.basename(fname))
                        if os.path.basename(fname) in files and os.path.abspath(other) != os.path.abspath(os.path.join(project, fname)):
                            os.remove(other)
                            removed = True
                # the checkpoint of a restart step needs the restart too: a reload does not apply new camel.beans
                # properties (CAMEL-25767) and keeps a Java file the harness removed, so the next reload fails on it.
                # Without it the next step starts broken (r18: jms steps 2-4 without a connection factory,
                # rest-code-first step 3 failing on the deleted src/main/java Order.java)
                restart_after = bool(cfg.get("restart_each_step") or step.get("restart")) or removed
                # after a failed step, the data files of the seed that its route consumed come back too
                restored = not res["ok"] and restore_seeds(project, cfg)
                if restored:
                    print(f"step{sid}: checkpoint restored seed files", file=log, flush=True)
                if not res["ok"]:
                    # what a failed step wrote into an output folder of the example goes too: r21n-7 left a directory
                    # named tickets-out/shipping/T-1.json, and every later write of that file failed
                    for d in cfg.get("clear_dirs", []):
                        out = os.path.join(project, d)
                        if os.path.isdir(out) and os.listdir(out):
                            shutil.rmtree(out, ignore_errors=True)
                            os.makedirs(out, exist_ok=True)
                            print(f"step{sid}: checkpoint emptied {d}", file=log, flush=True)
                differs = removed or restored or any(read(os.path.join(project, f)) != c for f, c in step["reference"].items())
                # the seed files of the example's server come back as well, once the reference runs (a route of the
                # model's that deleted or moved the batches away is gone by then): after a failed step, and after a
                # passed one whose files the reference replaced, as the next step's reference needs them
                reset = not res["ok"] or differs
                restore_server = bool(cfg.get("infra_seed")) and reset
                if FAST:
                    # files that already equal the reference are not written again: no reload, nothing to wait for
                    if differs:
                        seen = error_snapshot(mcp, name)[2]
                        apply_reference(project, cfg, step["reference"], mcp, name)
                        if restart_after:
                            name = checkpoint_restart(mcp, name, sid, log)
                        else:
                            for _ in range(int(24 / FAST_POLL)):
                                time.sleep(FAST_POLL)
                                if any(reload_key(l) not in seen for l in log_lines(mcp, name, LOG_WINDOW) if isinstance(l, dict) and is_reload(l)):
                                    break
                    back = restore_infra_seeds(cfg) if restore_server else []
                    if back:
                        print(f"step{sid}: checkpoint restored server files {back}", file=log, flush=True)
                    sent = checkpoint_requests(cfg, sid, log) if reset else 0
                    if differs or back or sent:
                        res["settled"] = wait_quiet(mcp, name, FAST_QUIET, 6)
                else:
                    apply_reference(project, cfg, step["reference"], mcp, name)
                    if restart_after:
                        name = checkpoint_restart(mcp, name, sid, log)
                    else:
                        # the checkpoint write reloads the app too: wait for that reload and let its consumers settle,
                        # so the next step's error and log snapshot is taken in a quiet state
                        seen = error_snapshot(mcp, name)[2]
                        for _ in range(12):
                            time.sleep(2)
                            if any(reload_key(l) not in seen for l in log_lines(mcp, name, LOG_WINDOW) if isinstance(l, dict) and is_reload(l)):
                                break
                    back = restore_infra_seeds(cfg) if restore_server else []
                    if back:
                        print(f"step{sid}: checkpoint restored server files {back}", file=log, flush=True)
                    if reset:
                        checkpoint_requests(cfg, sid, log)
                    time.sleep(6)
                if not res["passed"]:
                    messages.append({"role": "user", "content": "I fixed that step myself; the files now contain the correct version. Continue with the next request."})
                elif differs:
                    # the model's own version passed, and the checkpoint put the reference in its place: without a word
                    # the model went on from memory with files that had changed (r21: run-nightly-report step 3 sent
                    # edits for its own version of the route, jms step 3 changed a Java class the restored route no
                    # longer used)
                    messages.append({"role": "user", "content": "Your version of that step passed. I replaced the files with my own version of that step, so read a file again before you change it. Continue with the next request."})
            json.dump(results, open(os.path.join(OUT, "results.json"), "w"), indent=1)
    finally:
        data, raw = jcall(mcp, "camel_control", {"name": name, "action": "stop"})
        print(f"camel_control stop -> {raw[:200]}", file=log, flush=True)
        if peer is not None:
            subprocess.run(["camel", "stop", cfg["peer"]["name"]], capture_output=True)
            try:
                peer.wait(timeout=20)
            except Exception:
                peer.kill()
        # the app may have been started again by a test_run step: the process to wait for is the last one
        proc = DEV_APP.get("proc", proc)
        if proc is not None:
            try:
                proc.wait(timeout=20)
            except Exception:
                proc.kill()
        # what else of the harness still runs (an app the model started with camel_run under another name, one a test
        # left behind), and only that: run-stepwise-ladder.sh stopped every Camel app after an example, also another
        # session's
        left = stop_harness_apps()
        if left:
            print(f"stopped the harness's apps still running: {left}", file=log, flush=True)
    print(f"DONE passed={sum(1 for r in results if r['ok'])}/{len(results)}", file=log, flush=True)
    log.close()


if __name__ == "__main__":
    main()
