# Security

porchlight holds a sign-in to a home camera account, so reports matter.

**Report privately.** Use GitHub's "Report a vulnerability" button on the
Security tab of this repository. Please do not open a public issue for
anything that could expose someone's cameras, tokens or password.

Most useful to hear about:

- a request reaching Blink that is not on the list in
  `src/porchlight/wire.py`, or a way around that check;
- a password, PIN or token reaching a file, a log, the terminal or the
  MCP channel;
- state files readable by other users on the machine.

What porchlight does not protect is listed in the README under "What it
does not protect". This is a personal project with no promised response
time; the latest release is the only supported version.
