# Trial: can a newcomer get the watchlist from the guide?

Date: 2026-12-30. Two parts: the guide's own commands run on empty machines, and an AI agent that played a bank analyst with little
Docker experience and read only the README and the guide. The agent is a stand-in, not feedback from a real user.

## What broke on an empty machine

| Problem | Why the author never saw it | Fix |
| --- | --- | --- |
| The guide never led to the watchlist. The command ended with `relation "ops.current_publications" does not exist` | The author's database already had published runs | `python -m ledgerflow.quickstart` runs load, build, test, reconcile, publish and score. The old error now names this command |
| One table needs bank and macro data. On an empty lake the first run of either pipeline would fail on it, so neither could ever go first. Found by reading the code | Both domains were loaded before Airflow was added | A shared table waits until the other domain has had a good run. The build and the publish step use the same rule |
| Superset stopped when the SEC tables were missing | SEC data was always there | The bank dashboard comes up alone; the company dashboard is added later |
| Airflow could not write its reports on Linux, so the run was marked failed after a correct publish | Docker Desktop on Windows ignores the folder owner | A one-time container opens the mounted folders to Airflow |
| All `core`, dashboard and Airflow ports accepted connections from the network, with the example passwords | Found because the agent asked whether step 4 opened ports at work | Every port is bound to 127.0.0.1 |
| Closing the ports made loading on Windows slow: 144 s instead of 7 s | Found by timing the pipeline again after the change. `localhost` tries IPv6 first, and each connection lost about 2 s | Every default uses `127.0.0.1`; loading is back to 7 s |

The guide also had a placeholder instead of the repository address, and loading showed no progress when its output was not a terminal.

## What the newcomer misread, and the change

- Would have copied the README's old commands, which never reach the list. The README now shows the same path as the guide.
- Did not know that Docker Desktop must be running, how to write `.wslconfig`, or why PowerShell refused `Activate.ps1`. The guide now has a
  numbered Windows preparation and the one-line fix.
- Did not know what to do after a reboot, or whether silence meant a hang. There is now a restart block, and the silent step is named.
- Read "keep them to yourself" as "not even my manager". The text now says whom to share it with and what not to do.
- Did not know which quarter the list covers, how much disk is needed, or the total time. All three are stated.

## Not tested

- The Windows commands ran from a fresh copy with empty storage, on a laptop that already had Docker, Python and the images. An empty Windows
  machine, with those installations, was not tried.
- The rewritten texts were not read again by a second newcomer.
- The SEC and streaming parts were not run on an empty machine.
