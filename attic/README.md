# attic — earlier, abandoned approach

Before the purpose-built panel (`k3panel.py`), the plan was to reuse the
open-source **K4-Companion** application and swap its transport for the RemoteRig
link. These files are that attempt, kept for reference:

- `rrc_k4companion.py` — launcher that imported the unmodified K4-Companion and
  subclassed its `Server` to carry CAT over RemoteRig via `rrclink.py`.
- `rrc_backend.py` — a standalone `Server`-like façade mimicking K4-Companion's
  interface.
- `rrc_backend_test.py` — a GUI-less round-trip test of that backend.

The approach was dropped because the K4 and K3 command sets differ deeply enough
that wrapping the K4 app fought the K3 at every turn. The clean solution was a
K3-native panel, which is what the top-level `k3panel.py` is.

These files are **not** maintained and are not needed to run the panel.
