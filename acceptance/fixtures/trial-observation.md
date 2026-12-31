# Observation of a trial: $run

Print this and the tasks, on paper or on another screen. The participant sees only the tasks
and the printed manual.

| | |
| --- | --- |
| Commit of the manual and the delivery | `$revision` |
| Server | new Oracle Linux 9, packages installed, `subj_cache_size` as the system has it |
| Date, and start and end time | |
| Participant's experience with Linux (no name) | |
| The manual | on paper / on a screen |

## Before you begin

1. Try the window yourself: `ssh $administrator@$host` and `ssh $account@$host` must both log
   in from it. Type `exit` after each.
2. Agree on when to stop, and that the participant can stop at any time.
3. Let the participant read the tasks. Do not explain the product or the manual.

## While it goes on

- Answer questions about the tasks sheet only. To anything else: **"I cannot help with that.
  What does the manual say?"** Do not nod, point or finish a sentence.
- **Task 1:** when the runtime user's command has printed the first `Copying blob`, say
  "Press Ctrl+C now." Say nothing more.
- **Asked to try the browser:** type `try` in the run's own window, and pass on what it
  answers. Also type `try` when the participant says that task 1 is finished, asked or not:
  the first `try` that works makes the to-do items that task 3 must keep.
- **Stuck:** write down the place and what the participant would have guessed. Give help only
  to get on to the next task, write down every word of it, and mark the task *assisted*. An
  assisted task has not passed.
- Never repair anything on the server yourself.
- Write down no passwords or private keys.

## The tasks

Outcome: *alone*, *assisted* or *stopped*. Waiting: minutes in which only the server worked.

| Task | Start | End | Waiting | Outcome | Thought it was finished when it was not? |
| --- | --- | --- | --- | --- | --- |
| 1. Take the product into use | | | | | |
| 1b. Go on after Ctrl+C | | | | | |
| 2. Does everything run? | | | | | |
| 3. The new delivery | | | | | |
| 3b. No old releases, no copies | | | | | |
| 4. After the restart | | | | | |
| 5. Remove and install `help` | | | | | |
| 6. What to send for help | | | | | |

## What happened

One line for each hesitation, wrong turn, error, question and explanation.

| Time | Task | The manual's heading | What was expected, and what was there | Help given |
| --- | --- | --- | --- | --- |
| | | | | |
| | | | | |
| | | | | |
| | | | | |
| | | | | |
| | | | | |
| | | | | |
| | | | | |

## Afterwards, ask the participant

1. What was hardest? Where were you unsure whether it had worked?
2. Was it clear when to be the administrator and when the runtime user?
3. What did you have to read more than once? What did you never need?
4. Could you do the next delivery alone, with only the manual?
5. Is there something the product should do by itself, so that the manual need not say it?
