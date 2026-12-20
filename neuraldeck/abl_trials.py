"""Read a Heretic study: print its Pareto-optimal trials as one JSON line.

Run by abliterate.py in Heretic's own Python (it needs that environment's
optuna), never imported by the deck:

    python abl_trials.py <checkpoints/model.jsonl>
    python abl_trials.py <checkpoints/model.jsonl> --set '{"trial_index": 2}'

The second form changes settings kept inside the study. When Heretic
continues a study it takes its settings from there and not from
config.toml, so that is where "save trial 2 and ask nothing" has to go.

The order is Heretic's: the best trials sorted by their scores, objective
by objective. Heretic's ``trial_index`` setting counts in that order, so
the position of a row here is the number to give it.
"""

import json
import re
import sys


def load(path: str):
    import optuna
    from optuna.storages import JournalStorage
    from optuna.storages.journal import JournalFileBackend, JournalFileOpenLock
    optuna.logging.set_verbosity(optuna.logging.ERROR)
    storage = JournalStorage(JournalFileBackend(path, lock_obj=JournalFileOpenLock(path)))
    studies = storage.get_all_studies()
    if not studies:
        return None
    return optuna.load_study(study_name=studies[0].study_name, storage=storage)


def patch(path: str, changes: dict) -> dict:
    study = load(path)
    if study is None:
        raise RuntimeError("no study in the checkpoint")
    kept = json.loads(study.user_attrs.get("settings") or "{}")
    kept.update(changes)
    study.set_user_attr("settings", json.dumps(kept))
    return {"set": sorted(changes)}


def main(path: str) -> list:
    import optuna
    study = load(path)
    if study is None:
        return []
    done = [t for t in study.trials if t.state == optuna.trial.TrialState.COMPLETE]
    if not done:
        return []
    names = [s["name"] for s in (done[0].user_attrs.get("scores") or [])]

    def value(trial, name):
        return next((s["score"]["value"] for s in trial.user_attrs.get("scores") or []
                     if s["name"] == name), None)

    rows = []
    for t in sorted(study.best_trials, key=lambda t: tuple(value(t, n) for n in names)):
        scores = []
        for s in t.user_attrs.get("scores") or []:
            shown = re.sub(r"\[/?[^\]]*\]", "", str(s["score"].get("rich_display", s["score"].get("value"))))
            scores.append({"name": s["name"], "value": s["score"].get("value"), "shown": shown})
        rows.append({"index": t.user_attrs.get("index"), "scores": scores})
    return rows


if __name__ == "__main__":
    try:
        if len(sys.argv) > 3 and sys.argv[2] == "--set":
            print(json.dumps(patch(sys.argv[1], json.loads(sys.argv[3]))))
        else:
            print(json.dumps(main(sys.argv[1])))
    except Exception as e:                      # the deck shows no trials, and why is in its log
        print(f"{type(e).__name__}: {e}", file=sys.stderr)
        sys.exit(1)
