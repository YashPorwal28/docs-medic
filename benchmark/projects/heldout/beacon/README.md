beacon
======

beacon asks each URL in a list whether it is alive and writes the answers as a
Markdown table, which we drop into our team wiki once a morning.

Getting started
---------------

You need Python 3.11 or later. There are only two dependencies, so installing
them for your user is fine:

```sh
pip install -r requirements.txt
```

beacon reads its list of targets from the file named in `BEACON_CONFIG`, falling
back to `beacon.toml`. The fallback is a placeholder for your own services. For a
first run, point it at the demo list instead:

```sh
export BEACON_CONFIG=config/demo.toml
```

The demo list expects the bundled demo server on port 8765. Start it and leave it
running:

```sh
python3 -m beacon.demo
```

Then, from a second terminal in the same directory, run a check:

```sh
python3 -m beacon check --out status.md
```

You should see:

```
| name   | state   |   code |
|--------|---------|--------|
| api    | up      |    200 |
| docs   | up      |    200 |
2/2 up
```

The same table is now in `status.md`. A target that does not answer within three
seconds is reported as down; beacon still exits 0, because a down target is a
result, not a crash.
