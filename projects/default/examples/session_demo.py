# Session mode demo: run one cell at a time with Shift+Enter; variables survive between cells (Output > Variables tab).
# %% load once
import qb

df = qb.data.synthetic(n=20_000, freq="1m", seed=1)  # NOT real data
print(df.shape)

# %% reuse `df` without reloading
h = qb.data.resample(df, "1h")
qb.show(h.tail(10), title="Last hourly bars", tab="Bars")

# %% break it on purpose: the traceback points at THIS line of the file
missing_name + 1
