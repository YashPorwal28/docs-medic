# rota

Generates an on-call schedule. Edit `team.yaml`, run one command, paste the result into chat.

## Setup

```console
$ python3 -m venv .venv
$ . .venv/bin/activate
$ pip install -r requirements.txt
$ cp team.example.yaml team.yaml
```

## Verify

```console
$ make test
$ make check
team.yaml: 3 people, 0 errors
```

## Make a schedule

```console
$ python3 rota.py schedule --start 2027-01-04 --weeks 3 --out rota.txt
wrote rota.txt (3 weeks)
$ cat rota.txt
Platform on-call
2027-01-04  Ana
2027-01-11  Bo
2027-01-18  Chidi
```

People rotate in the order they are listed. To skip someone, take them out of the file.
