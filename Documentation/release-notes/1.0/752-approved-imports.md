# Moodle document imports

One approval now covers the full reviewed list. Imports continue in the background when a browser disconnects or a command returns early. The former one-minute limit is gone.

Check progress with `moodle folder status`. Stop between files with the Stop button or `moodle folder stop`. After a server restart, sign in and use `moodle folder finish` to continue the same list. Use `moodle folder retry` for eligible failures before upload. Each command takes the batch ID. In lamb-cli, prefix the command with `lamb` and supply `--session SESSION`.

Completed uploads stay in place. LAMB checks access before each file. An uncertain delivery needs inspection. Changed and newly added files need their own review.
