# Module Dependency Map

Arrows mean "imports / depends on". The graph must stay acyclic; CI enforces the
layer rule with a test (`tests/unit/test_architecture.py`).

```
utils  ◄── everything
exceptions (core) ◄── everything

config ──► utils
core    ──► config, monitoring, utils
data    ──► config, core(exceptions), utils
synchronization ──► utils
indicators ──► utils
strategies ──► indicators, synchronization(types), utils
signals ──► strategies, data(types), synchronization, storage(repository interfaces), utils
storage ──► config, core(exceptions), utils
monitoring ──► utils
research ──► data, strategies, signals, indicators, storage, config, utils
gui     ──► core, config, storage, monitoring, signals(models), research(performance/read-only), utils
main    ──► gui, core, config, storage, utils
```

Rules enforced in `tests/unit/test_architecture.py`:
1. `gui` may not be imported by any non-GUI package.
2. `data` may not import `signals`, `strategies`, `gui`, `research`.
3. `strategies` may not import `storage`, `gui`, `data.mt5_connector`.
4. `indicators` may not import any other project package except `utils`.
5. `MetaTrader5` may only be imported inside `data/mt5_connector.py`, and only
   lazily (function scope).
6. No module may call trading functions (`order_send`, `order_check`) — a
   dedicated security test greps the AST.
