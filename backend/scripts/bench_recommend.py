"""
bench_recommend.py — 「あなたへのおすすめ」の計算 (035 の recommend_series) に何秒かかるかを測る。

recommend_for_me はログインユーザーの お気に入り (最大50) + 読了 (最大50) を元に recommend_series を呼ぶ。
ここでは元にする作品をランダムに選んで recommend_series を直接呼び、次の3つを測る:

  1. 元にする作品の数ごとの時間 (1〜100件。100 が recommend_for_me の上限)
  2. 同時に何人も開いたときの時間 (並列数ごと)
  3. 通信だけの往復時間 (RPC の時間からこれを引いたものが DB での計算時間の目安)

DB のキャッシュが冷えているときが一番遅い。冷えた状態は外から作れないので、しばらく DB を使っていない
ときに --once で1回だけ測る (2回目以降は温まってしまう)。

ログインユーザーの時間切れは 20秒 (authenticated ロールの statement_timeout。042 で既定の 8秒から伸ばした)。
ここでは service_role で呼ぶので 20秒を超えても打ち切られず、かかった時間をそのまま測れる。

使い方:
  ./venv/bin/python -m scripts.bench_recommend                 # 1〜3 をまとめて測る
  ./venv/bin/python -m scripts.bench_recommend --repeat 10     # 回数を増やす
  ./venv/bin/python -m scripts.bench_recommend --once          # 冷えた状態の1回だけ (しばらく使っていないときに)
                                                               # 結果は logs/bench_recommend.tsv に書き足す
"""
import argparse
import os
import random
import statistics
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime

import httpx

sys.path.append(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.config import settings

AUTH_TIMEOUT_SEC = 20.0
LOG_PATH = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "logs", "bench_recommend.tsv")
SIZES = [1, 5, 10, 25, 50, 100]
CONCURRENCY = [1, 2, 4, 8]


def make_client() -> httpx.Client:
    key = settings.supabase_service_key
    return httpx.Client(
        base_url=f"{settings.supabase_url}/rest/v1",
        headers={"apikey": key, "Authorization": f"Bearer {key}", "Content-Type": "application/json"},
        timeout=120,
    )


def all_series_ids(client: httpx.Client) -> list[str]:
    ids: list[str] = []
    step = 1000
    while True:
        r = client.get(
            "/series_vectors",
            params={"select": "series_id", "order": "series_id"},
            headers={"Range": f"{len(ids)}-{len(ids) + step - 1}"},
        )
        r.raise_for_status()
        rows = r.json()
        ids += [row["series_id"] for row in rows]
        if len(rows) < step:
            return ids


def call_recommend(client: httpx.Client, source_ids: list[str], limit: int) -> tuple[float, str | None]:
    """(秒, 失敗したときの理由)"""
    t = time.perf_counter()
    r = client.post("/rpc/recommend_series", json={"p_series_ids": source_ids, "p_limit": limit})
    sec = time.perf_counter() - t
    if r.status_code != 200:
        return sec, f"HTTP {r.status_code} {r.text[:120]}"
    return sec, None


def roundtrip(client: httpx.Client) -> float:
    t = time.perf_counter()
    client.get("/series_vectors", params={"select": "series_id", "limit": 1}).raise_for_status()
    return time.perf_counter() - t


def summarize(label: str, secs: list[float], errors: int = 0) -> None:
    secs = sorted(secs)
    p95 = secs[min(len(secs) - 1, round(0.95 * (len(secs) - 1)))]
    over = sum(s >= AUTH_TIMEOUT_SEC for s in secs)
    note = f"  ⚠ {AUTH_TIMEOUT_SEC:.0f}秒以上 {over}回" if over else ""
    note += f"  ✗ 失敗 {errors}回" if errors else ""
    print(
        f"  {label:<10} 回数 {len(secs):>3}  最小 {secs[0]:5.2f}s  中央 {statistics.median(secs):5.2f}s"
        f"  p95 {p95:5.2f}s  最大 {secs[-1]:5.2f}s{note}"
    )


def run_once(client: httpx.Client, ids: list[str], limit: int) -> None:
    # 一番重い条件 (元にする作品 100件) で1回だけ。冷えた状態を測るため、ほかの問い合わせより先に呼ぶ
    # ID の一覧を読んでも、ベクトル (表の外の TOAST に入っている) は読まないので冷えたまま
    rng = random.Random()
    sec, err = call_recommend(client, rng.sample(ids, min(100, len(ids))), limit)
    stamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    status = f"失敗: {err}" if err else "OK"
    print(f"[冷えた状態の1回] {stamp}  元100件  {sec:.2f}s  {status}  (全 {len(ids)} 作品)")
    # 何度か時間をおいて測った結果を並べて見られるよう、1行ずつ書き足す (logs/ は gitignore)
    os.makedirs(os.path.dirname(LOG_PATH), exist_ok=True)
    is_new = not os.path.exists(LOG_PATH)
    with open(LOG_PATH, "a", encoding="utf-8") as f:
        if is_new:
            f.write("日時\t秒\t状態\t作品数\n")
        f.write(f"{stamp}\t{sec:.2f}\t{status}\t{len(ids)}\n")
    print(f"[記録] {LOG_PATH}")


def main() -> None:
    parser = argparse.ArgumentParser(description="おすすめの計算時間を測る")
    parser.add_argument("--repeat", type=int, default=5, help="条件ごとの回数")
    parser.add_argument("--limit", type=int, default=8, help="おすすめの件数 (ホームは 8)")
    parser.add_argument("--once", action="store_true", help="冷えた状態の1回だけを測る")
    parser.add_argument("--seed", type=int, default=None, help="元にする作品の選び方を固定する")
    args = parser.parse_args()

    client = make_client()
    if args.once:
        # 通信の準備 (TLS) だけ済ませてから測る。series_vectors には触れない
        client.get("/tags", params={"select": "name", "limit": 1}).raise_for_status()
        ids = all_series_ids(client)
        run_once(client, ids, args.limit)
        return

    rng = random.Random(args.seed)
    ids = all_series_ids(client)
    print(f"[準備] 作品 {len(ids)} 件 / 条件ごと {args.repeat} 回 / おすすめ {args.limit} 件")

    rt = sorted(roundtrip(client) for _ in range(5))
    print(f"[通信だけの往復] 中央 {statistics.median(rt):.2f}s (RPC の時間からこれを引くと DB での計算時間)")

    # 最初の1回は、キャッシュが冷えていれば一番遅くなるので分けて出す
    first, err = call_recommend(client, rng.sample(ids, 10), args.limit)
    print(f"[最初の1回] 元10件 {first:.2f}s" + (f"  失敗: {err}" if err else ""))

    print("[元にする作品の数ごと] (1件ずつ順に呼ぶ)")
    worst = first
    for n in SIZES:
        secs, errors = [], 0
        for _ in range(args.repeat):
            sec, err = call_recommend(client, rng.sample(ids, n), args.limit)
            secs.append(sec)
            errors += err is not None
        worst = max(worst, *secs)
        summarize(f"元 {n}件", secs, errors)

    print("[同時に呼んだとき] (元 50件。並列数ぶんを同時に投げ、1回ごとの時間を集める)")
    with ThreadPoolExecutor(max_workers=max(CONCURRENCY)) as pool:
        for c in CONCURRENCY:
            secs, errors = [], 0
            for _ in range(args.repeat):
                batch = [rng.sample(ids, 50) for _ in range(c)]
                for sec, err in pool.map(lambda s: call_recommend(client, s, args.limit), batch):
                    secs.append(sec)
                    errors += err is not None
            worst = max(worst, *secs)
            summarize(f"並列 {c}", secs, errors)

    print(f"[結果] この回の最大 {worst:.2f}s (ログインユーザーの時間切れは {AUTH_TIMEOUT_SEC:.0f}秒)")
    print("       冷えた状態の時間は、しばらく DB を使っていないときに --once で測る")


if __name__ == "__main__":
    main()
