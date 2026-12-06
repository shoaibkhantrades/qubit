# Security

Qubit is a local, single-user app: the server listens on 127.0.0.1 only and every request needs a per-start token.
The full model (what is guarded, what is out of scope) is the "Security model" section of `docs/CLAUDE.md`.

**In scope**: ways another website or local process without the token could run code, read or write files outside `workspace/`,
or steal the token (CSRF, WebSocket hijacking, DNS rebinding, path traversal, XSS in the viewer); unsafe handling of downloaded
data or vendored libraries.
**Out of scope**: code you run yourself (Run, cells and the terminal execute as you), other users or malware on the same machine,
and a mirror you configured yourself.

**Report**: open a private advisory at https://github.com/shoaibkhantrades/qubit/security/advisories/new
(or, if that is unavailable, an issue titled "security" without exploit details). Please include the version (`qubit version`),
OS and steps to reproduce. This is a hobby project: expect a reply within a few days, not an SLA.

Supported: the latest release only.
