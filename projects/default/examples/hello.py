"""Qubit hello: print, ANSI colour, import qb, and a long loop (use it to test the Stop button)."""
import sys
import time

LOOP_SECONDS = 100

print("Hello from Qubit")
print(f"Python {sys.version.split()[0]}")
print("\033[32mgreen\033[0m \033[31mred\033[0m \033[33myellow\033[0m \033[36mcyan\033[0m \033[1mbold\033[0m")
print("unicode: ✓ → λ Σ")

import qb  # noqa: E402

print("qb version:", qb.__version__)

print(f"Looping for {LOOP_SECONDS}s: press Stop to interrupt.")
for i in range(1, LOOP_SECONDS + 1):
    print(f"tick {i}/{LOOP_SECONDS}", flush=True)
    time.sleep(1)

# Traceback test: uncomment the next line to see an error in red.
# raise ValueError("intentional traceback")
print("done")
