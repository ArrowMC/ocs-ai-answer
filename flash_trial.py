"""Run a separate local Flash server, inspect results and record verified grades."""
import argparse
import sqlite3
from pathlib import Path

from app import flash
from app.config import settings
from app.trial import SCHEMA

DB = Path(__file__).resolve().parent / "data" / "flash-trial.db"


def ratio(n, d):
    return f"{n}/{d} ({n/d:.1%})" if d else "暂无数据"


def report(args):
    with sqlite3.connect(DB) as db:
        db.execute(SCHEMA)
        for ids, value in [(args.right, 1), (args.wrong, 0)]:
            for row_id in ids:
                if not db.execute("UPDATE attempts SET correct=? WHERE id=? AND source!='error'",
                                  (value, row_id)).rowcount:
                    raise ValueError(f"Invalid answer id {row_id}")
        rows = db.execute("""SELECT source,hit,miss,output,correct,calls,measured
                             FROM attempts WHERE length(trim(title)) > 0""").fetchall()
        good = [r for r in rows if r[0] != "error"]
        hit, miss, output, calls, measured = [sum(r[i] for r in rows) for i in (1, 2, 3, 5, 6)]
        print("请求", len(rows), "失败", len(rows)-len(good), "本地命中", ratio(sum(r[0]=="cache" for r in rows), len(rows)))
        print("Flash 响应", calls, "有缓存统计", measured, "输入命中", ratio(hit, hit+miss),
              "未命中 token", miss, "输出 token", output)
        for name in ("all", "ai", "cache"):
            subset = [r for r in good if name == "all" or r[0] == name]
            grades = [r[4] for r in subset if r[4] is not None]
            print(name, "正确率", ratio(sum(grades), len(grades)), "未核对", len(subset)-len(grades))
        for row in db.execute("""SELECT id,source,effort,hit,miss,output,correct,substr(title,1,120),answer
                                 FROM attempts WHERE length(trim(title)) > 0 ORDER BY id DESC LIMIT ?""",
                              (args.last,)):
            print(*row)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=["serve", "report"])
    parser.add_argument("--effort", choices=["auto", "off", "low", "medium", "high", "max"], default="medium")
    parser.add_argument("--port", type=int, default=settings.server_port)
    parser.add_argument("--last", type=int, default=0)
    parser.add_argument("--right", type=int, nargs="+", default=[])
    parser.add_argument("--wrong", type=int, nargs="+", default=[])
    args = parser.parse_args()
    DB.parent.mkdir(exist_ok=True)
    if args.action == "report":
        return report(args)
    import uvicorn
    from app.main import app
    key = settings.deepseek_search_api_key.strip()
    if not key:
        raise SystemExit("Missing DEEPSEEK_SEARCH_API_KEY")
    settings.ai_base_url = "https://api.deepseek.com"
    settings.ai_api_key = key
    settings.ai_model = "deepseek-flash"
    settings.vision_base_url = settings.ai_base_url
    settings.vision_api_key = key
    settings.vision_model = settings.ai_model
    settings.database_path = str(DB)
    settings.debug = False
    flash.effort = args.effort
    print("Flash reasoning_effort =", flash.effort, flush=True)
    uvicorn.run(app, host="127.0.0.1", port=args.port, access_log=False)


if __name__ == "__main__":
    main()
