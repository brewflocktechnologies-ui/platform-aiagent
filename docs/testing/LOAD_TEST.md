# Load test: baselines and capacity limits

Measured on 2026-12-20 with `uv run tasks.py load`. **A baseline of one developer machine, not a promise**: one instance of the service (one process, 512 MB limit) in Docker Desktop on Windows, the platform's PostgreSQL on the same machine, the mock model. Nothing here was measured on a server or on a real model.

## Method

- **Tool:** a script of the Python standard library, run in a second container from the service's own image on the service's network. The brief suggests k6; `/api` is not routed from outside the Docker network, and a second container of an image already present needs no new tool or download. The generator has its own processor and memory limit, so it does not take the service's.
- **Model:** the mock model, which costs nothing and has no quota. Two shapes: it answers **at once** (what the service itself can do: database writes, checkpoints, events), and it takes **2 seconds** an answer (the message "slowly": four words at two a second), which is what the real model's median turn was in the live evaluation.
- **Load:** N conversations at the same moment, each sending its next message as soon as the last is answered (5 messages each at once, 2 each at 2 s). One person, one tenant; the limits per person and tenant are lifted for this part.
- **Figures:** latency is from the run being stored to its end, and waiting from stored to started, both from the database's own timestamps. Connections, executing runs, processor and memory are the highest of about one sample every two seconds, so short peaks can be missed.
- **Then one burst with the default limits:** 64 messages at once from one person.

## Results

| Model answers | Conversations | Runs | Runs a second | p50 s | p95 s | p99 s | Wait p50 s | Wait p95 s | Tokens | Executing | Connections | CPU % | Memory MiB |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| at once | 1 | 5 of 5 | 4.1 | 0.07 | 0.11 | 0.11 | 0.01 | 0.01 | 1670 | 1 | 4 | 3 | 161 |
| at once | 8 | 40 of 40 | 19.3 | 0.26 | 0.44 | 0.45 | 0.01 | 0.05 | 13360 | 8 | 19 | 81 | 166 |
| at once | 32 | 160 of 160 | 19.5 | 1.46 | 1.61 | 1.67 | 1.09 | 1.24 | 53440 | 8 | 19 | 100 | 176 |
| at once | 64 | 320 of 320 | 15.1 | 4.17 | 4.4 | 4.46 | 3.67 | 3.89 | 106880 | 8 | 19 | 101 | 179 |
| 2 s | 8 | 16 of 16 | 3.3 | 2.24 | 2.32 | 2.33 | 0.01 | 0.02 | 5152 | 8 | 19 | 39 | 178 |
| 2 s | 16 | 32 of 32 | 3.3 | 4.52 | 4.67 | 4.68 | 2.25 | 2.42 | 10304 | 8 | 19 | 44 | 178 |
| 2 s | 32 | 64 of 64 | 3.3 | 9.04 | 9.66 | 9.69 | 6.8 | 7.35 | 20608 | 8 | 19 | 65 | 180 |
| 2 s | 64 | 128 of 128 | 3.3 | 17.21 | 19.6 | 20.16 | 14.92 | 17.3 | 41216 | 8 | 19 | 86 | 179 |

Every run was answered (765 of 765), no request failed, and no budget hold was left behind.

Burst with the default limits: of 64 messages sent at once by one person, 22 were accepted and answered and 42 were refused with 429 `RATE_LIMITED`. None was lost or left half done.

## What limits an instance

1. **`MAX_ACTIVE_RUNS` (8).** An instance executes eight runs at a time. With answers that take about two seconds that is about **3.3 runs a second, 200 a minute**, however many conversations are waiting. Up to eight simultaneous conversations nobody waits (p95 2.3 s); beyond that everybody waits about equally: with N conversations each sending as fast as it is answered, a run takes about N divided by 3.3 seconds (17 s at 64).
2. **One processor core.** The service is one process. With a model that answers at once it tops out at about **15 to 20 runs a second** with the core at 100 %; that is the cost of the service's own work for a run (about 50 to 70 ms: the stored message, eight graph steps with their checkpoints, events, a budget hold and its settlement). On a real model the core is not the limit: at 3.3 runs a second it stayed under 90 %.
3. **Database connections: 19 per instance** (10 for requests and writes, 8 for checkpoints, 1 that listens for events), reached from eight conversations on and never exceeded. The platform's server allows 100 in all, shared with every other service: about four instances of this service at the defaults.
4. **Memory:** 161 to 180 MiB of the 512 MiB limit. Not a limit here.
5. **The model provider** is the real ceiling in production, and this test cannot show it: the live evaluation met the provider's quota (HTTP 429) at 63 calls in four minutes on the current key.

**More capacity is more instances** (ADR-0006), each with its own eight runs and 19 connections, until the provider's quota or the database's connections run out. Raising `MAX_ACTIVE_RUNS` on one instance also works while the model is the slow part; it raises the checkpoint connections by the same number.

## Found by this test

- **Fixed: the limit of eight was not kept when messages arrived together.** The first run of this test showed 64 runs executing at once on one instance. The check for room and the claim of the run were separated by a wait, so messages arriving in the same instant all found room. Under real load the runs would then have queued for the eight checkpoint connections, where a wait of 30 seconds is an error, not a queue. Runs being claimed are now counted with the executing ones (`test_messages_arriving_together_do_not_pass_the_limit_of_runs_an_instance_executes`). 
- **Fixed: waiting was not in order of arrival.** A queued run was taken only by the sweep, once a second, and a message arriving just as a slot freed took it ahead of runs already waiting. With 64 conversations and answers of 2 seconds the median run took 2.6 s and the slowest 39 s. Now the sweep is woken the moment a run ends and takes due runs oldest first, and a new message does not take a slot while runs are waiting on that instance (`test_a_waiting_run_is_taken_when_a_run_ends_and_before_a_message_that_came_later`). In the table above, which is from after both fixes, median and p99 are close at every level: everybody waits about the same, and the slowest run of the same level took 20 s. What remains: the order is known per instance; a run queued because another instance was full can still be passed there until that instance's next sweep.
- **Fixed: a message and the sweep could deadlock over the same two rows.** Waking the sweep the moment a run ends made an old inversion frequent, and the database log showed it twice (`deadlock detected`): a message being queued locks its run and then writes the run's work row, while the sweep had locked the work row and then went for the run. One of the two transactions is aborted by PostgreSQL; when it was the message's, the person got a 500. The sweep now locks the run first and skips a run somebody else holds (`runs.lock_run_behind`, `test_the_sweep_leaves_a_run_somebody_is_working_on_and_does_not_wait_for_it`).
- **Fixed: the same inversion for a budget hold being reaped.** Found by reading every path after the one above, not by the load test. An executor settling a hold holds its run and then deletes the hold's reap row, while the sweep reaping that hold held the row and then wrote the run (the invoice row it inserts takes a lock on the run through its foreign key). A complete cycle, needing a settlement at the moment a five-minute-old hold is reaped. The same fix covers it, and an approval expiring as somebody decides it (`test_the_sweep_does_not_wait_for_the_run_of_a_hold_it_would_reap`). The rule now holds everywhere: a transaction that touches both a run and a work row locks the run first. Housekeeping (`RETENTION`) belongs to a tenant and has no run; the only path that could wait for its row inserts with `ON CONFLICT DO NOTHING`, which takes no lock (checked against this PostgreSQL).
- **Open: nothing tells a person their message is queued**, and nothing refuses new work when the queue is long, except the limits per person (20 messages a minute), per tenant (300 a minute, 20 runs at once), which are what actually bound the queue.

## Not measured

- A real model, a server, or more than one instance under load.
- Runs with tools, knowledge search, memory or approvals: every run here is one model call with no tool.
- Long conversations (a context near its limit), open event streams held by many browsers, and the time to the first streamed word.
- Many tenants at once (row-level security with many tenants' rows), and a database with months of data.
- Anything longer than a minute: no soak test, so no statement about leaks or growth.
