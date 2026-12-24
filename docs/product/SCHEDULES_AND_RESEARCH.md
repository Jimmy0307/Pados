# Schedules and research campaigns

Both pages are in the Control Center: **Schedules** (group Now) and **Research** (group Knowledge).

## Schedules

A schedule asks for the same work again. It belongs to one project and holds one frozen request: a kind of work and its
inputs. To change the work, make another schedule.

| Choice | Meaning |
| --- | --- |
| At a time | Once, every day, or every week on chosen days; a time and a time zone such as `Asia/Taipei` |
| New document version | When a newer version of one imported document is there; the request uses that version |
| Late | More than 10 minutes late (sleep, restart): ask once, or skip and note it |
| Limits | A last day, a largest number of requests, and how long a request waits (1 to 720 hours, normally 24) |

**What happens each time**

1. PADOS creates a request and its approval, as if you had asked for it. Nothing runs.
2. You approve it on the request page, under **Waiting for me**, or on the approvals page. Then it starts by itself. A
   project has one unfinished run at a time, so it may wait for that one.
3. Nobody answers: the request waits for the hours you chose, then it is withdrawn and stays closed. The schedule asks
   again at its next time, or you ask for the work yourself.
4. A schedule has at most one waiting request. A time that comes meanwhile is skipped and noted. A newer document version
   replaces the waiting request.

Local time stays the same when the clocks change. A time that does not exist that day moves forward by the change; a time
that comes twice is used once, the first time. Two servers on one database ask once. All of it is in the database, so a
restart loses nothing. When something that a request needs is away (a database, the local model), the schedule stays due
and asks when it is back. A draft from pictures also needs a local model that sees; each request names the picture files as they
are at that time, with their SHA-256.

Schedules work only while PADOS runs. `PADOS_SCHEDULES_ENABLED=false` switches them off (default `true`). A project can
have 50. A project export does not contain them. An archived project asks for nothing.

### No standing approval

An approval covers one request and one run: the run that uses it is written into the approval
(`control_approvals.consumed_by_loop_id`), and a second run cannot use it. The approval contract has no bounded repeated
use, so a schedule never runs without a person. "Approve the next N runs" would need a change of the sealed approval core:
a limit of uses, an end date, the digest of the frozen request, and a way to revoke it. That is a decision of the owner.

## Research campaigns

A campaign is a goal of the project. The question and the inclusion criteria are the goal, and you confirm them there. The
rest is its dossier: hypotheses with search terms, documents in exact versions, quotes with your judgement, a discussion,
the number of steps, a last day, and how many quotes for or against each hypothesis are enough. No new table was needed.

| Step | Work kind | What it does |
| --- | --- | --- |
| Find passages | `RESEARCH_FIND_PASSAGES` | Lists sentences that hold your search terms. It suggests no judgement |
| Check quotes | `RESEARCH_EVIDENCE_TABLE` | Looks for each quote word for word; records place, version and SHA-256 |
| Compare hypotheses | `RESEARCH_COMPARISON` | Quotes for and against side by side, and the gaps. It counts and gives no verdict |
| Draft a discussion | `SUMMARIZE` | A draft by the local model. You copy what you want and mark where it comes from |
| Write report | `RESEARCH_REPORT` | Question, evidence, comparison, gaps, your discussion and the sources |

Every step is a request with its own approval. A step that was rejected or expired is not counted and
stays closed; ask for the step again on the research page.

A step that found something for you to look at (a quote that is not there, a gap, a sentence left out) stops and waits. Its
files are ready. A project has one unfinished run, so
open that run, look at the files and choose **Seen: close the run, keep the files**. The next step, or a scheduled request that
you approved, can then start.

**Stop rules.** No step after the budget is used. The last step is kept for the report. After the last day only the report
is possible. When every hypothesis has enough judged quotes, finding more is refused until you raise the number.

**Citations.** In the discussion write `[E1]` or `[E1, E3]`. A sentence that cites a quote that was not found, or was not
judged, or that only looks like a citation, stays out of the report and is listed with the reason. The report is not made when one of its citations has no
source. Text of a model carries the label "draft".

PADOS does not say that a hypothesis is proven, that a result is new or that it is significant. A checked quote means that
the words are in that document version; what they mean is your judgement.

### Experiments are not run

"AI Scientist" also means running generated experiment code. PADOS does not do that. The development factory has a real
sandbox (`src/pados/dev_factory/sandbox`), but its public interface does not fit:

- It prepares its tools from an approved development plan of a code project, not from a pinned scientific environment.
- It returns the end of the output (256 KiB). It has no export of result files with digests, so a number in a report could
  not be traced.
- The code would be written after the approval. The person would not have approved the code that runs.
- It has no way to provide data read-only, no budget for more than one attempt, no GPU, and does not exist on macOS.

Needed first: an approval that contains the exact code, data and environment digests; a sandbox profile for experiments
with result files as artifacts; a budget of attempts that code counts. `src/pados/sandbox` only simulates and cannot be
used for this.

The contracts of draft PR #17 (an adapter for an external AI Scientist runtime) are not included: no such runtime is
installed, tested or licensed here, and a contract that nothing uses would only look like a feature.

## Check it yourself

`scripts/dogfood/research_schedule_e2e.py --pg-bin <PostgreSQL bin> --out <folder> --playwright` starts a private
PostgreSQL and real servers and does both parts with synthetic documents. It takes about 20 minutes, because it really
stops PADOS for more than 10 minutes.
