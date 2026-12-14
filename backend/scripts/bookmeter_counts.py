"""
読書メーターの「登録数」(その本を本棚に登録した人の数) を、本 (ISBN) ごとに取って保存する (2日ごとのタスクで動かす)。

1回の実行で、次の2種類を順に取る:
  取り直し : 前に調べてから min-age-days 日以上たった本を、古い順に refresh 件まで (登録数は時間とともに増えるため)
  未取得   : まだ一度も調べていない発売済みの本を、発売日の新しい順に new 件まで
特装版 (attached_to_isbn あり) は本編と同じ本なので調べない。

読書メーターの ISBN 検索の結果ページ (約4KB) に本の番号と登録数がまとめて出るので、1冊1ページで済む。
規約は「サーバに著しく負荷をかける行為」を禁じているので、1ページずつ順に、間を空けて取る。
429 / 503 が返ったら、その場で止める。

保存する列 (migrations/043):
  bookmeter_id            : 読書メーターの本の番号 (見つからなければ NULL)
  bookmeter_registrations : 登録数 (見つからなければ NULL)
  bookmeter_checked_at    : 最後に調べた日時 (見つからなかったときも入れ、取り直しの対象としてまた調べる)

使い方:
  python -m scripts.bookmeter_counts                  # 取り直し 50件 + 未取得 150件 (約11分)
  python -m scripts.bookmeter_counts --dry-run        # 調べるが保存しない
  python -m scripts.bookmeter_counts --isbn 9784049522952 --dry-run   # 1冊だけ確かめる
"""
import sys
import os
import re
import time
import argparse
import datetime as dt
sys.path.append(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import httpx

from app.services.supabase_client import get_supabase

SEARCH_URL = "https://bookmeter.com/search"
USER_AGENT = "Mozilla/5.0 (compatible; ranobe-shoko-bot/1.0)"
# サイトが混んでいる合図。続けると負荷をかけるので、その回はやめる
STOP_STATUS = {429, 503}
MAX_CONSECUTIVE_FAILURES = 3
# 本は見つかるのに登録数が読めない状態が続くなら、ページの形が変わったとみなしてやめる
MAX_CONSECUTIVE_NO_COUNT = 5

_BOOK_ID_RE = re.compile(r'href="/books/(\d+)"')
_REGISTRATIONS_RE = re.compile(r'<dt class="options__title">登録</dt>\s*<dd class="options__item">([\d,]+)</dd>')


class StopRun(Exception):
    """この回の取得をやめる (サイトが混んでいる・失敗が続く・ページの形が変わった)"""


def parse_search(html: str) -> tuple[int | None, int | None, int]:
    """検索結果のページから (本の番号, 登録数, 見つかった冊数) を返す。複数あれば先頭の本を使う"""
    books = html.split('<li class="group__book">')[1:]
    if not books:
        return None, None, 0
    first = books[0]
    id_m = _BOOK_ID_RE.search(first)
    reg_m = _REGISTRATIONS_RE.search(first)
    book_id = int(id_m.group(1)) if id_m else None
    registrations = int(reg_m.group(1).replace(",", "")) if reg_m else None
    return book_id, registrations, len(books)


def fetch(client: httpx.Client, isbn: str) -> tuple[int | None, int | None, int]:
    r = client.get(SEARCH_URL, params={
        "author": "", "keyword": isbn, "partial": "true", "sort": "recommended", "type": "japanese_v2", "page": 1,
    })
    if r.status_code in STOP_STATUS:
        raise StopRun(f"読書メーターが {r.status_code} を返した (混んでいる)")
    r.raise_for_status()
    return parse_search(r.text)


def _targets(supabase, refresh: int, new: int, min_age_days: int) -> tuple[list[str], list[str]]:
    cutoff = (dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=min_age_days)).isoformat()
    today = dt.date.today().isoformat()
    stale = (supabase.table("openbd_test_books").select("isbn")
             .is_("attached_to_isbn", "null").not_.is_("bookmeter_checked_at", "null")
             .lt("bookmeter_checked_at", cutoff)
             .order("bookmeter_checked_at").limit(refresh).execute().data or []) if refresh else []
    unchecked = (supabase.table("openbd_test_books").select("isbn")
                 .is_("attached_to_isbn", "null").is_("bookmeter_checked_at", "null")
                 .lte("published_date", today)
                 .order("published_date", desc=True).limit(new).execute().data or []) if new else []
    return [b["isbn"] for b in stale], [b["isbn"] for b in unchecked]


def run(isbns: list[str], supabase, dry_run: bool, sleep: float, counts: dict) -> None:
    """止まったときも、それまでの件数が残るように counts は呼ぶ側が持つ"""
    failures = no_count = 0
    with httpx.Client(headers={"User-Agent": USER_AGENT}, timeout=20, follow_redirects=True) as client:
        for i, isbn in enumerate(isbns):
            if i:
                time.sleep(sleep)
            try:
                book_id, registrations, hits = fetch(client, isbn)
            except StopRun:
                raise
            except Exception as e:
                counts["失敗"] += 1
                failures += 1
                print(f"  ! {isbn}: 取得に失敗 {type(e).__name__}: {str(e)[:80]}")
                if failures >= MAX_CONSECUTIVE_FAILURES:
                    raise StopRun(f"取得の失敗が {failures} 回続いた")
                continue
            failures = 0

            if book_id is None:
                counts["見つからない"] += 1
            elif registrations is None:
                counts["登録数の表示なし"] += 1
                no_count += 1
                print(f"  ? {isbn}: /books/{book_id} は見つかったが登録数が読めない")
                if no_count >= MAX_CONSECUTIVE_NO_COUNT:
                    raise StopRun(f"登録数が {no_count} 冊続けて読めない (ページの形が変わった可能性)")
            else:
                counts["登録数あり"] += 1
                no_count = 0
            if hits > 1:
                print(f"  ? {isbn}: 検索で {hits} 冊見つかったので先頭 (/books/{book_id}) を使う")
            if dry_run:
                print(f"  {isbn}: 番号={book_id} 登録数={registrations}")
                continue
            supabase.table("openbd_test_books").update({
                "bookmeter_id": book_id,
                "bookmeter_registrations": registrations,
                "bookmeter_checked_at": dt.datetime.now(dt.timezone.utc).isoformat(),
            }).eq("isbn", isbn).execute()
            if (i + 1) % 50 == 0:
                print(f"  … {i + 1}/{len(isbns)} 冊")


def main():
    ap = argparse.ArgumentParser(description="読書メーターの登録数を本ごとに取って保存する")
    ap.add_argument("--refresh", type=int, default=50, help="取り直す冊数 (前に調べてから時間がたった本)")
    ap.add_argument("--new", type=int, default=150, help="まだ調べていない本を調べる冊数")
    ap.add_argument("--min-age-days", type=int, default=30, help="これより前に調べた本を取り直す")
    ap.add_argument("--sleep", type=float, default=3.0, help="ページとページの間に空ける秒数")
    ap.add_argument("--isbn", help="この1冊だけ調べる")
    ap.add_argument("--dry-run", action="store_true", help="調べるが保存しない")
    args = ap.parse_args()

    supabase = get_supabase()
    if args.isbn:
        stale, unchecked = [], [args.isbn]
    else:
        stale, unchecked = _targets(supabase, args.refresh, args.new, args.min_age_days)
    isbns = stale + unchecked
    minutes = len(isbns) * (args.sleep + 0.3) / 60
    print(f"[対象] 取り直し {len(stale)}冊 + 未取得 {len(unchecked)}冊 (約{minutes:.0f}分){' ※dry-run' if args.dry_run else ''}")

    counts = {"登録数あり": 0, "見つからない": 0, "登録数の表示なし": 0, "失敗": 0}
    stopped = None
    try:
        run(isbns, supabase, args.dry_run, args.sleep, counts)
    except StopRun as e:
        stopped = str(e)
    if isbns:
        print("[結果] " + " / ".join(f"{k} {v}" for k, v in counts.items()))
    if stopped:
        # 途中までの分は保存済み。残りは次の回に、同じ順で対象になる
        print(f"[停止] {stopped}。途中までの分は保存済み")


if __name__ == "__main__":
    main()
