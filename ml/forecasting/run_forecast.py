"""RESTOCKER product-level demand forecasting (Phase 4D.1) - SYNTHETIC DATA ONLY.

Usage (repository root, backend virtualenv):
    backend/.venv/Scripts/python.exe -I ml/forecasting/run_forecast.py --etl-target <ETL 1.1.0 db>
        [--forecast-db restocker_synthetic_forecasts] [--eval-days 90] [--seed 20241101]

Steps: load the dataset through etl/reader.py (refused unless 1.1.0 and safe) ->
rolling-origin backtest over the latest eval-days -> fit on all labelled days ->
7-day forecast per eligible product -> persist run, evaluation and forecasts.
All metrics and forecasts are results on synthetic data.
"""

import argparse
import hashlib
import json
import sys
import traceback
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parents[1] / "etl"))

import pandas as pd  # noqa: E402
from pymongo import MongoClient  # noqa: E402

import dataset  # noqa: E402
import features as fx  # noqa: E402
import pipeline  # noqa: E402
from models import BASELINE_ID, BASELINE_VERSION, DEFAULT_SEED, MODEL_ID, MODEL_PARAMS, MODEL_VERSION  # noqa: E402
from settings import mongo_uri  # noqa: E402
from store import ForecastStore  # noqa: E402

FORECAST_DB_DEFAULT = "restocker_synthetic_forecasts"
TARGET = "latent_daily_demand_units"
DISCLAIMER = ("SYNTHETIC DATA RESULT: trained and evaluated on generated data (latent demand is only observable "
              "because the data is synthetic); not validated on real retail data.")


def run_id_for(prov, origin, config):
    key = json.dumps({"dataset_run_id": prov["dataset_run_id"], "dataset_hash": prov["dataset_hash"],
                      "model": MODEL_VERSION, "baseline": BASELINE_VERSION, "config": config,
                      "origin": origin.isoformat(), "features": fx.FEATURES}, sort_keys=True)
    return "fc_" + hashlib.sha256(key.encode()).hexdigest()[:20]


def jsonable(obj):
    """Metrics/splits -> Mongo-safe values (string keys, python scalars, datetimes)."""
    if isinstance(obj, dict):
        return {str(k): jsonable(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [jsonable(v) for v in obj]
    if isinstance(obj, pd.Timestamp):
        return obj.to_pydatetime()
    if hasattr(obj, "item"):
        return obj.item()
    return obj


def run(etl_target, forecast_db=FORECAST_DB_DEFAULT, eval_days=90, seed=DEFAULT_SEED, client=None, log=print):
    own = client is None
    client = client or MongoClient(mongo_uri(), serverSelectionTimeoutMS=5000)
    try:
        store = ForecastStore(client, forecast_db)
        obs, truth, products, prov = dataset.load(client, etl_target)
        last = obs["date"].max()
        origin = last + pipeline.DAY
        config = {"eval_days": eval_days, "step_days": 7, "seed": seed, "params": MODEL_PARAMS,
                  "min_train_history": pipeline.MIN_TRAIN_HISTORY,
                  "min_forecast_history": pipeline.MIN_FORECAST_HISTORY, "horizons": list(fx.HORIZONS)}
        run_id = run_id_for(prov, origin, config)
        run_doc = store.begin(run_id, {"model_id": MODEL_ID, "model_version": MODEL_VERSION,
                                       "baseline_id": BASELINE_ID, "baseline_version": BASELINE_VERSION,
                                       "target": TARGET, "config": config, "dataset": prov,
                                       "origin_date": origin.to_pydatetime(), "disclaimer": DISCLAIMER})
        try:
            log(f"forecast run {run_id}: dataset {etl_target} run {prov['dataset_run_id']} (synthetic)")
            bt, splits, eval_start, eval_end = pipeline.backtest(obs, truth, products, eval_days, seed=seed)
            report = pipeline.evaluate(bt)
            fc, fc_origin, ineligible, fit_info = pipeline.final_forecast(obs, truth, products, seed=seed)
            assert fc_origin == origin
            gen_at = run_doc["generated_at"]
            records = []
            for model_id, version, col in ((MODEL_ID, MODEL_VERSION, "pred_model"),
                                           (BASELINE_ID, BASELINE_VERSION, "pred_baseline")):
                for r in fc.itertuples(index=False):
                    day = r.target_date.to_pydatetime()
                    records.append({
                        "_id": f"{run_id}:{int(r.product_id)}:{day.date().isoformat()}:{model_id}",
                        "forecast_run_id": run_id, "product_id": int(r.product_id), "forecast_date": day,
                        "origin_date": origin.to_pydatetime(), "horizon_days": int(r.horizon),
                        "predicted_demand": round(float(getattr(r, col)), 4), "target": TARGET,
                        "model_id": model_id, "model_version": version, "generated_at": gen_at,
                        "dataset": {k: prov[k] for k in ("etl_db", "dataset_run_id", "dataset_hash", "etl_version")},
                        "synthetic": True, "provenance": {"note": prov["note"], "source_mysql_db": prov["source_mysql_db"],
                                                          "generator": prov["generator"]}})
            evaluation = jsonable({"_id": run_id, "forecast_run_id": run_id, "synthetic": True, "disclaimer": DISCLAIMER,
                                   "target": TARGET, "eval_start": eval_start, "eval_end": eval_end,
                                   "splits": splits, **report})
            w_fc = store.write("demand_forecasts", records, compare=("predicted_demand", "forecast_date", "model_version"))
            w_ev = store.write("forecast_evaluations", [evaluation], compare=("overall", "by_product"))
            summary = {"products_forecast": int(fc["product_id"].nunique()), "ineligible_products": ineligible,
                       "forecast_records": len(records), "final_fit": jsonable(fit_info),
                       "overall": evaluation["overall"]}
            store.complete(run_id, summary)
        except Exception as error:
            store.fail(run_id, f"{type(error).__name__}: {error}")
            raise
        return {"run_id": run_id, "evaluation": evaluation, "summary": summary, "writes": {"forecasts": w_fc,
                "evaluation": w_ev}, "forecast": fc, "backtest": bt, "provenance": prov}
    finally:
        if own:
            client.close()


def main():
    p = argparse.ArgumentParser(description="RESTOCKER demand forecasting (synthetic data)")
    p.add_argument("--etl-target", required=True)
    p.add_argument("--forecast-db", default=FORECAST_DB_DEFAULT)
    p.add_argument("--eval-days", type=int, default=90)
    p.add_argument("--seed", type=int, default=DEFAULT_SEED)
    a = p.parse_args()
    try:
        res = run(a.etl_target, a.forecast_db, a.eval_days, a.seed)
    except Exception:
        traceback.print_exc()
        sys.exit(1)
    ev, s = res["evaluation"], res["summary"]
    print(DISCLAIMER)
    print(f"evaluation window: {ev['eval_start'].date()} .. {ev['eval_end'].date()} ({len(ev['splits'])} weekly origins)")
    for scope in ("overall", "non_stockout_target_days", "stockout_target_days"):
        if ev.get(scope):
            for m in ("model", "baseline"):
                x = ev[scope][m]
                print(f"  {scope:<26} {m:<9} n={x['n']:<5} MAE={x['mae']:.3f} RMSE={x['rmse']:.3f} "
                      f"WAPE={x['wape'] if x['wape'] is None else round(x['wape'], 4)}")
    print(f"forecast: {s['products_forecast']} products, {s['forecast_records']} records, "
          f"ineligible={s['ineligible_products']} writes={res['writes']}")
    print(f"forecast_run_id: {res['run_id']}\nSTATUS: COMPLETE")


if __name__ == "__main__":
    main()
